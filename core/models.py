import datetime
import os
import re
from decimal import Decimal

from django.apps import apps
from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.storage import FileSystemStorage
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import DatabaseError, IntegrityError, models, transaction
from django.db.models import ProtectedError
from django.db.models.functions import Coalesce
from django.core.signals import request_started
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver
from django.utils import timezone
from simple_history.models import HistoricalRecords
from simple_history.utils import bulk_create_with_history, bulk_update_with_history

APPROVER_GROUP = '품질팀장'


def is_approver(user):
    return user.is_superuser or user.groups.filter(name=APPROVER_GROUP).exists()


class Approvable(models.Model):
    """승인 서명(비밀번호 재확인)으로만 채워지는 승인 필드. core.rules.approve가 설정한다."""
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                                    related_name='+', verbose_name='승인자')
    approved_at = models.DateTimeField('승인 일시', null=True, blank=True)

    class Meta:
        abstract = True

    @property
    def is_approved(self):
        return self.approved_at is not None

    def save(self, *args, **kwargs):
        # 관리자가 승인한 수정 요청 1회분만 잠금을 건너뛴다 (core.admin.BaseAdmin.save_model)
        locked = self.pk and type(self).objects.filter(pk=self.pk, approved_at__isnull=False).exists()
        if locked and not getattr(self, '_edit_unlocked', False):
            raise ValidationError('승인된 기록은 수정할 수 없습니다. 새 개정을 만드세요.')
        super().save(*args, **kwargs)


class Item(models.Model):
    RAW, SEMI, FINISHED = 'RAW', 'SEMI', 'FIN'
    TYPES = [(RAW, '원자재'), (SEMI, '반제품'), (FINISHED, '완제품')]

    code = models.CharField('품번', max_length=50, unique=True)
    name = models.CharField('품명', max_length=200)
    item_type = models.CharField('구분', max_length=4, choices=TYPES)
    # 고객사 프로젝트(차종·프로그램). 공정·검사기준서·관리계획서는 품목에 붙으므로 품목 → 프로젝트로 묶어 본다
    project = models.ForeignKey('Project', on_delete=models.PROTECT, null=True, blank=True, related_name='items',
                                verbose_name='프로젝트')
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '품목'

    def __str__(self):
        return f'{self.code} {self.name}'

    def revision_on(self, day):
        """그날 유효한 품목 개정: 승인된 설계변경(ECO) 중 시행일이 그날 이전인 가장 늦은 것. 없으면 빈칸."""
        ecos = [e for e in self.ecos.filter(approved_at__isnull=False) if e.effective <= day]
        return max(ecos, key=lambda e: (e.effective, e.approved_at)).revision if ecos else ''

    @property
    def current_revision(self):
        return self.revision_on(timezone.localdate())


class CodeGroup(models.Model):
    """채번 코드 묶음. 화면에서 만들고 규칙 틀에 {이름}으로 쓴다. 코드값이 생기면 모양(자릿수·종류·상위)은 잠근다."""
    DIGIT, UPPER, ALNUM = 'digit', 'upper', 'alnum'
    KINDS = [(DIGIT, '숫자'), (UPPER, '영문 대문자'), (ALNUM, '영문 대문자·숫자')]
    CHARS = {DIGIT: '[0-9]', UPPER: '[A-Z]', ALNUM: '[A-Z0-9]'}
    RESERVED = ('날짜', '품번', '문서', '양식')  # 틀 문법이 쓰는 이름(core/numbering.py)

    key = models.CharField('묶음 키', max_length=10, unique=True, editable=False)
    name = models.CharField('묶음 이름', max_length=30, unique=True, help_text='규칙 틀에 {이름}으로 씁니다.')
    width = models.PositiveSmallIntegerField('자릿수', default=1,
                                             validators=[MinValueValidator(1), MaxValueValidator(3)])
    kind = models.CharField('글자 종류', max_length=5, choices=KINDS, default=DIGIT)
    parent = models.ForeignKey('self', to_field='key', null=True, blank=True, on_delete=models.PROTECT,
                               related_name='children', verbose_name='상위 묶음',
                               help_text='고르면 이 묶음 코드는 상위 묶음 코드 아래에 둡니다(대·중·소분류).')
    item_type = models.BooleanField('품목 구분 연결', default=False,
                                    help_text='코드값마다 품목 구분(원자재·반제품·완제품)을 적어 자동 선택에 씁니다.')
    sort = models.PositiveIntegerField('정렬', default=0)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '채번 코드 묶음'
        ordering = ['sort', 'id']

    def __str__(self):
        return self.name

    @property
    def pattern(self):
        return f'{self.CHARS[self.kind]}{{{self.width}}}'

    def describe(self):
        return f'{self.get_kind_display()} {self.width}자리'

    def clean(self):
        name = (self.name or '').strip()
        if name in self.RESERVED or re.fullmatch(r'일련[0-9]*', name) or re.search(r'[{}:,]', name):
            raise ValidationError({'name': '틀 문법에 쓰는 이름(날짜·품번·문서·양식·일련N)이나 { } : , 는 쓸 수 없습니다.'})
        old = CodeGroup.objects.filter(pk=self.pk).first() if self.pk else None
        if old and CodeValue.objects.filter(group=old.key).exists():
            locked = {f: '코드값이 있는 묶음의 이름·자릿수·글자 종류·상위 묶음은 바꿀 수 없습니다.'
                      for f in ('name', 'width', 'kind', 'parent_id') if getattr(old, f) != getattr(self, f)}
            if locked:
                raise ValidationError({k.removesuffix('_id'): v for k, v in locked.items()})
        if old and old.name != self.name and NumberRule.objects.filter(pattern__contains='{' + old.name).exists():
            raise ValidationError({'name': '규칙 틀이 쓰고 있는 묶음 이름은 바꿀 수 없습니다.'})
        if self.parent_id and (self.parent_id == self.key or (self.parent and self.parent.parent_id == self.key)):
            raise ValidationError({'parent': '자기 자신을 상위 묶음으로 둘 수 없습니다.'})

    def save(self, *args, **kwargs):
        if not self.key:
            n = CodeGroup.objects.count() + 1
            while CodeGroup.objects.filter(key=f'g{n}').exists():
                n += 1
            self.key = f'g{n}'
        super().save(*args, **kwargs)


_code_groups = None


def code_groups():
    """키 -> 코드 묶음(정렬 순). 묶음이 바뀌면 신호로 비운다."""
    global _code_groups
    if _code_groups is None:
        _code_groups = {g.key: g for g in CodeGroup.objects.order_by('sort', 'pk')}
    return _code_groups


def clear_code_groups(**kwargs):
    global _code_groups
    _code_groups = None


def code_group_choices():
    try:
        return [(k, g.name) for k, g in code_groups().items()]
    except DatabaseError:  # 마이그레이션 전(표 없음) 시스템 검사
        return []


class CodeValue(models.Model):
    """번호 부여에 쓰는 코드표. 묶음(CodeGroup)마다 자릿수·형식이 다르고, 자재 분류는 대·중·소 계층이다."""
    CATEGORY, INDUSTRY, CUSTOMER, MATERIAL = 'category', 'industry', 'customer', 'material'
    MAT_L, MAT_M, MAT_S = 'mat_l', 'mat_m', 'mat_s'
    DOC_KIND, DEPT, DESIGN = 'doc_kind', 'dept', 'design'

    group = models.CharField('묶음', max_length=10, choices=code_group_choices)
    code = models.CharField('코드', max_length=3)
    name = models.CharField('이름', max_length=100)
    parent = models.ForeignKey('self', null=True, blank=True, on_delete=models.PROTECT,
                               related_name='children', verbose_name='상위 코드')
    item_type = models.CharField('품목 구분', max_length=4, choices=Item.TYPES, blank=True)
    active = models.BooleanField('사용', default=True)
    sort = models.PositiveIntegerField('정렬', default=0)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '채번 코드값'
        ordering = ['group', 'parent_id', 'sort', 'code']
        constraints = [
            models.UniqueConstraint(fields=['group', 'code'], condition=models.Q(parent__isnull=True),
                                    name='uniq_codevalue_root'),
            models.UniqueConstraint(fields=['parent', 'code'], condition=models.Q(parent__isnull=False),
                                    name='uniq_codevalue_child'),
        ]

    def __str__(self):
        return f'{self.code} {self.name}'

    def clean(self):
        errors = {}
        g = code_groups().get(self.group)
        if g is None:
            raise ValidationError({'group': '없는 코드 묶음입니다.'})
        if not re.fullmatch(g.pattern, self.code or ''):
            errors['code'] = f'이 묶음의 코드는 {g.describe()}여야 합니다.'
        if g.parent_id and (self.parent is None or self.parent.group != g.parent_id):
            errors['parent'] = f'상위 코드는 {g.parent.name} 묶음의 코드여야 합니다.'
        elif not g.parent_id and self.parent_id:
            errors['parent'] = '이 묶음은 상위 코드를 둘 수 없습니다.'
        if self.group == self.CATEGORY and not self.item_type:
            errors['item_type'] = '품목분류는 품목 구분이 필요합니다.'
        elif not g.item_type and self.item_type:
            errors['item_type'] = '이 묶음은 품목 구분을 둘 수 없습니다.'
        if errors:
            raise ValidationError(errors)


post_save.connect(clear_code_groups, sender=CodeGroup)
post_delete.connect(clear_code_groups, sender=CodeGroup)
request_started.connect(clear_code_groups)


class NumberRule(models.Model):
    """번호 틀. 문법·검사는 core/numbering.py. 저장 뒤 이름·대상·틀은 바꿀 수 없다(옛 번호 풀이·참조 보존)."""
    ITEM, DOC, FORM, LOT = 'ITEM', 'DOC', 'FORM', 'LOT'
    TARGETS = [(ITEM, '품번'), (DOC, '문서'), (FORM, '양식'), (LOT, 'LOT')]

    name = models.CharField('규칙 이름', max_length=50, unique=True)
    target = models.CharField('대상', max_length=4, choices=TARGETS)
    pattern = models.CharField('틀', max_length=200)
    item_type = models.CharField('품목 구분', max_length=4, choices=Item.TYPES, blank=True,
                                 help_text='LOT 규칙만: 이 품목 구분의 LOT에 쓴다. 비우면 모든 품목')
    active = models.BooleanField('사용', default=True)
    sort = models.PositiveIntegerField('정렬', default=0)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '채번 규칙'
        ordering = ['sort', 'id']

    def __str__(self):
        return self.name

    def clean(self):
        from .numbering import NumberingError, check_rule  # numbering이 이 모듈을 가져오므로 늦게 가져온다
        if self.item_type and self.target != self.LOT:
            raise ValidationError({'item_type': '품목 구분은 LOT 규칙에만 정할 수 있습니다.'})
        old = NumberRule.objects.filter(pk=self.pk).first() if self.pk else None
        if old:
            locked = {f: '저장된 규칙의 이름·대상·틀은 바꿀 수 없습니다. 새 규칙을 만드세요.'
                      for f in ('name', 'target', 'pattern') if getattr(old, f) != getattr(self, f)}
            if locked:
                raise ValidationError(locked)
            return  # 틀이 그대로면 다시 검사하지 않는다(참조 규칙이 지워져도 사용 중지는 되게)
        try:
            check_rule(self.name, self.target, self.pattern)
        except NumberingError as e:
            raise ValidationError({'pattern': str(e)})


class Process(models.Model):
    code = models.CharField('공정 코드', max_length=50, unique=True)
    name = models.CharField('공정명', max_length=200)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='+',
                              verbose_name='공정 담당자',
                              help_text='정하면 이 공정 실적은 담당자의 인계 결재(비밀번호)가 있어야 다음 공정으로 넘어간다')
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '공정'

    def __str__(self):
        return f'{self.code} {self.name}'


class Equipment(models.Model):
    """설비 대장 (IATF 8.5.1.5 TPM). 예방보전 주기가 있으면 다음 예방보전일을 계산해 내 할 일에 띄운다(생산을 막지는 않는다)."""
    KINDS = [('PRODUCTION', '생산 설비'), ('MOLD', '금형'), ('JIG', '지그'), ('TOOL', '공구'), ('UTILITY', '유틸리티')]
    RUN, STOP, REPAIR, SCRAPPED = 'RUN', 'STOP', 'REPAIR', 'SCRAPPED'
    STATUSES = [(RUN, '가동'), (STOP, '정지'), (REPAIR, '수리 중'), (SCRAPPED, '폐기')]

    code = models.CharField('설비 코드', max_length=50, unique=True)
    name = models.CharField('설비명', max_length=200)
    kind = models.CharField('구분', max_length=20, choices=KINDS, default='PRODUCTION')
    process = models.ForeignKey(Process, on_delete=models.PROTECT, null=True, blank=True, related_name='+', verbose_name='공정')
    location = models.CharField('설치 위치', max_length=100, blank=True)
    maker = models.CharField('제조사', max_length=100, blank=True)
    model_no = models.CharField('모델', max_length=100, blank=True)
    serial_no = models.CharField('시리얼 번호', max_length=100, blank=True)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                              verbose_name='담당자')
    status = models.CharField('상태', max_length=10, choices=STATUSES, default=RUN)
    pm_interval_days = models.PositiveIntegerField('예방보전 주기(일)', null=True, blank=True, help_text='비우면 기한을 따지지 않는다')
    last_pm_on = models.DateField('최근 예방보전일', null=True, blank=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '설비'

    def __str__(self):
        return f'{self.code} {self.name}'

    @property
    def next_pm(self):
        if self.pm_interval_days and self.last_pm_on:
            return self.last_pm_on + datetime.timedelta(days=self.pm_interval_days)
        return None

    def clean(self):
        if self.pm_interval_days and not self.last_pm_on:
            raise ValidationError({'last_pm_on': '예방보전 주기를 두면 최근 예방보전일(또는 설치일)도 넣어야 합니다.'})


class PmRecord(models.Model):
    """설비 보전 이력. 예방보전이면 설비의 최근 예방보전일을 앞으로 옮긴다."""
    PREVENTIVE, BREAKDOWN = 'PREVENTIVE', 'BREAKDOWN'
    KINDS = [(PREVENTIVE, '예방'), (BREAKDOWN, '사후'), ('PREDICTIVE', '예지'), ('IMPROVEMENT', '개선')]

    equipment = models.ForeignKey(Equipment, on_delete=models.PROTECT, related_name='pm_records', verbose_name='설비')
    kind = models.CharField('보전 구분', max_length=12, choices=KINDS, default=PREVENTIVE)
    done_on = models.DateField('실시일')
    done_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                verbose_name='실시자')
    content = models.TextField('보전 내용')
    parts = models.CharField('교체 부품', max_length=200, blank=True)
    downtime_min = models.PositiveIntegerField('정지 시간(분)', null=True, blank=True)
    cost = models.PositiveIntegerField('비용(원)', null=True, blank=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '설비 보전 이력'

    def __str__(self):
        return f'{self.equipment.code} {self.done_on} {self.get_kind_display()}'

    def clean(self):
        if self.done_on and self.done_on > timezone.localdate():
            raise ValidationError({'done_on': '실시일은 오늘 이후일 수 없습니다.'})

    def save(self, *args, **kwargs):
        with transaction.atomic():
            super().save(*args, **kwargs)
            if self.kind != self.PREVENTIVE:
                return
            eq = Equipment.objects.select_for_update().get(pk=self.equipment_id)
            if eq.last_pm_on is None or self.done_on > eq.last_pm_on:
                eq.last_pm_on = self.done_on
                eq.save()


class Downtime(models.Model):
    """설비 비가동(정지) 한 건. 종료를 비우면 진행 중이다. 생산을 막지는 않는다(기록·집계용)."""
    BREAKDOWN = 'BREAKDOWN'
    REASONS = [(BREAKDOWN, '고장'), ('SETUP', '준비·금형 교체'), ('MATERIAL', '자재 대기'), ('QUALITY', '품질 문제'),
               ('PLANNED', '계획 정지'), ('OTHER', '기타')]

    equipment = models.ForeignKey(Equipment, on_delete=models.PROTECT, related_name='downtimes', verbose_name='설비')
    reason = models.CharField('사유', max_length=10, choices=REASONS)
    started_at = models.DateTimeField('정지 시작', default=timezone.now)
    ended_at = models.DateTimeField('정지 종료', null=True, blank=True, help_text='비우면 진행 중')
    work_order = models.ForeignKey('core.WorkOrder', on_delete=models.PROTECT, null=True, blank=True, related_name='downtimes',
                                   verbose_name='작업지시')
    note = models.TextField('내용', blank=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '비가동'

    def __str__(self):
        return f'{self.equipment.code} {timezone.localtime(self.started_at):%Y-%m-%d %H:%M} {self.get_reason_display()}'

    @property
    def duration_min(self):
        if self.ended_at and self.started_at:
            return int((self.ended_at - self.started_at).total_seconds() // 60)
        return None

    def clean(self):
        if self.started_at and self.started_at > timezone.now() + datetime.timedelta(minutes=5):
            raise ValidationError({'started_at': '정지 시작은 지금 이후일 수 없습니다.'})
        if self.started_at and self.ended_at and self.ended_at < self.started_at:
            raise ValidationError({'ended_at': '정지 종료가 시작보다 빠릅니다.'})


class BomLine(models.Model):
    parent = models.ForeignKey(Item, on_delete=models.CASCADE, related_name='bom_lines', verbose_name='모품번')
    component = models.ForeignKey(Item, on_delete=models.PROTECT, related_name='+', verbose_name='자품번')
    qty = models.DecimalField('소요량', max_digits=12, decimal_places=4, default=1)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = 'BOM'
        constraints = [models.UniqueConstraint(fields=['parent', 'component'], name='uniq_bom_line')]

    def __str__(self):
        return f'{self.parent.code} ← {self.component.code}'


class EngineeringChange(Approvable):
    """설계변경(ECO): 도면·BOM·사양 변경을 승인 서명으로 확정해 품목 개정을 올린다.
    승인 때 그 시점 BOM을 남긴다. 시행 후 초품(FAI) 합격 검사가 없으면 경고만 한다(출하를 막지 않는다)."""
    number = models.CharField('ECO 번호', max_length=50, unique=True)
    item = models.ForeignKey(Item, on_delete=models.PROTECT, related_name='ecos', verbose_name='품목')
    revision = models.CharField('새 개정', max_length=20, blank=True,
                                help_text='비우면 이 품목의 ECO 개정 숫자 다음 번호를 넣는다')
    reason = models.TextField('변경 사유')
    description = models.TextField('변경 내용', help_text='도면·BOM·사양에서 바뀌는 것')
    drawing_no = models.CharField('도면 번호', max_length=100, blank=True)
    effective_on = models.DateField('시행일', null=True, blank=True, help_text='비우면 승인일부터 시행')
    bom_snapshot = models.TextField('승인 시점 BOM', blank=True, editable=False)
    created_at = models.DateTimeField('작성', default=timezone.now)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '설계변경(ECO)'
        constraints = [models.UniqueConstraint(fields=['item', 'revision'], name='uniq_eco_revision')]

    def __str__(self):
        return f'{self.number} {self.item.code} Rev.{self.revision}'

    def clean(self):
        others = EngineeringChange.objects.filter(item=self.item_id).exclude(pk=self.pk)
        if not self.revision.strip():
            from .numbering import next_revision
            self.revision = next_revision(others.values_list('revision', flat=True))
        if others.filter(revision=self.revision).exists():
            raise ValidationError({'revision': f'이 품목에 개정 {self.revision} ECO가 이미 있습니다.'})
        if self.approved_at and self.effective_on and self.effective_on < timezone.localdate(self.approved_at):
            raise ValidationError({'effective_on': '시행일은 승인일보다 앞설 수 없습니다.'})

    def save(self, *args, **kwargs):
        self.clean()
        if self.approved_at and not self.bom_snapshot:
            self.bom_snapshot = '\n'.join(
                f'{b.component.code} {b.component.name} × {format(Decimal(b.qty).normalize(), "f")}'
                for b in self.item.bom_lines.select_related('component').order_by('component__code')) or '(BOM 없음)'
        super().save(*args, **kwargs)

    @property
    def effective(self):
        """시행일. 비었으면 승인일. 미승인이면 None."""
        if not self.approved_at:
            return None
        return self.effective_on or timezone.localdate(self.approved_at)

    @property
    def first_article(self):
        """시행일 이후 이 품목의 첫 합격 검사(초품)."""
        if not self.effective:
            return None
        start = timezone.make_aware(datetime.datetime.combine(self.effective, datetime.time.min))
        return (apps.get_model('qms', 'Inspection').objects
                .filter(lot__item=self.item_id, result='PASS', inspected_at__gte=start).order_by('inspected_at').first())

    @property
    def first_article_state(self):
        return self.first_article or ('미확인' if self.approved_at else '')


class WorkOrder(models.Model):
    PLANNED, RUNNING, DONE = 'PLANNED', 'RUNNING', 'DONE'
    STATUSES = [(PLANNED, '계획'), (RUNNING, '진행'), (DONE, '완료')]

    number = models.CharField('작업지시 번호', max_length=50, unique=True)
    item = models.ForeignKey(Item, on_delete=models.PROTECT, verbose_name='품목')
    process = models.ForeignKey(Process, on_delete=models.PROTECT, null=True, blank=True, verbose_name='공정')
    planned_qty = models.DecimalField('계획 수량', max_digits=12, decimal_places=3)
    due_date = models.DateField('납기', null=True, blank=True)
    status = models.CharField('상태', max_length=8, choices=STATUSES, default=PLANNED)
    so_line = models.ForeignKey('core.SalesOrderLine', on_delete=models.PROTECT, null=True, blank=True,
                                related_name='work_orders', verbose_name='수주 품목', help_text='납기를 비우면 수주 납기를 쓴다')
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '작업지시'

    def __str__(self):
        return self.number

    @property
    def progress(self):
        """진도율(%) = 마지막 공정 양품 합 ÷ 계획 수량."""
        last = self.item.routing.order_by('-seq').first()
        if not last or not self.planned_qty:
            return None
        good = self.results.filter(step=last).aggregate(s=models.Sum('good_qty'))['s'] or 0
        return float(good) / float(self.planned_qty) * 100

    def clean(self):
        if self.so_line_id and self.item_id and self.so_line.item_id != self.item_id:
            raise ValidationError({'so_line': '수주 품목과 작업지시 품목이 다릅니다.'})

    def save(self, *args, **kwargs):
        self.clean()
        if self.so_line_id and not self.due_date:
            self.due_date = self.so_line.due
        super().save(*args, **kwargs)


class RoutingStep(models.Model):
    """품번별 공정 순서. 작업 실적은 이 순서를 건너뛸 수 없다."""
    item = models.ForeignKey(Item, on_delete=models.CASCADE, related_name='routing', verbose_name='품목')
    seq = models.PositiveSmallIntegerField('순서', help_text='10, 20, 30처럼 띄워 두면 중간에 공정을 넣기 쉽다')
    process = models.ForeignKey(Process, on_delete=models.PROTECT, verbose_name='공정')
    equipment = models.ForeignKey(Equipment, on_delete=models.SET_NULL, null=True, blank=True, related_name='+', verbose_name='설비')
    std_minutes = models.DecimalField('표준시간(분)', max_digits=8, decimal_places=2, null=True, blank=True,
                                      help_text='한 개(또는 한 번) 작업에 드는 표준 시간')
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '공정 라우팅'
        ordering = ['item', 'seq']
        constraints = [models.UniqueConstraint(fields=['item', 'seq'], name='uniq_routing_seq')]

    def __str__(self):
        return f'{self.item.code} {self.seq} {self.process.name}'


class RoutingTemplate(models.Model):
    """공정 템플릿: 「코팅 라인」처럼 자주 쓰는 공정 순서. 품목 라우팅 화면에서 불러와 고친 뒤 저장한다."""
    name = models.CharField('이름', max_length=100, unique=True)
    note = models.CharField('메모', max_length=200, blank=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '공정 템플릿'
        ordering = ['name']

    def __str__(self):
        return self.name


class RoutingTemplateStep(models.Model):
    template = models.ForeignKey(RoutingTemplate, on_delete=models.CASCADE, related_name='steps', verbose_name='공정 템플릿')
    seq = models.PositiveSmallIntegerField('순서')
    process = models.ForeignKey(Process, on_delete=models.PROTECT, verbose_name='공정')
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '공정 템플릿 단계'
        ordering = ['template', 'seq']
        constraints = [models.UniqueConstraint(fields=['template', 'seq'], name='uniq_routing_template_seq')]

    def __str__(self):
        return f'{self.template.name} {self.seq} {self.process.name}'


class WorkResult(models.Model):
    """작업 실적: 작업지시의 한 공정에서 투입·양품·불량 수량."""
    work_order = models.ForeignKey(WorkOrder, on_delete=models.PROTECT, related_name='results', verbose_name='작업지시')
    step = models.ForeignKey(RoutingStep, on_delete=models.PROTECT, related_name='results', verbose_name='공정')
    lot = models.ForeignKey('Lot', on_delete=models.PROTECT, null=True, blank=True, related_name='work_results',
                            verbose_name='생산 LOT')
    input_qty = models.DecimalField('투입 수량', max_digits=12, decimal_places=3)
    good_qty = models.DecimalField('양품 수량', max_digits=12, decimal_places=3)
    defect_qty = models.DecimalField('불량 수량', max_digits=12, decimal_places=3, default=0)
    operator = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                                 verbose_name='작업자')
    started_at = models.DateTimeField('시작', default=timezone.now)
    ended_at = models.DateTimeField('종료', null=True, blank=True)
    DAY, EVENING, NIGHT = 'DAY', 'EVENING', 'NIGHT'
    SHIFT_CHOICES = [(DAY, '주간'), (EVENING, '오후'), (NIGHT, '야간')]
    equipment = models.ForeignKey('Equipment', on_delete=models.PROTECT, null=True, blank=True,
                                  related_name='work_results', verbose_name='설비')
    shift = models.CharField('근무조', max_length=10, choices=SHIFT_CHOICES, blank=True)
    setup_min = models.PositiveIntegerField('준비 시간(분)', null=True, blank=True)
    rework_qty = models.DecimalField('재작업 수량', max_digits=12, decimal_places=3, default=0,
                                     help_text='양품 가운데 재작업해서 양품이 된 수량')
    handover_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                                    related_name='+', verbose_name='인계 결재자')
    handover_at = models.DateTimeField('인계 결재 일시', null=True, blank=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '생산실적'

    def __str__(self):
        return f'{self.work_order} {self.step}'

    @property
    def is_approved(self):
        # 인계 결재 후 잠금: 승인 잠금과 같은 수정 요청 흐름(core/records.py is_locked)을 쓴다
        return self.handover_at is not None

    def clean(self):
        if not (self.work_order_id and self.step_id):
            return
        wo = self.work_order
        if self.step.item_id != wo.item_id:
            raise ValidationError(f'{self.step}은(는) 작업지시 품번 {wo.item.code}의 라우팅이 아닙니다.')
        if (self.good_qty or 0) + (self.defect_qty or 0) > (self.input_qty or 0):
            raise ValidationError('양품+불량 수량이 투입 수량보다 많습니다.')
        if (self.rework_qty or 0) > (self.good_qty or 0):
            raise ValidationError('재작업 수량이 양품 수량보다 많습니다.')
        if self.pk and (self.defect_qty or 0) < self.defect_sum():
            raise ValidationError(f'불량 유형별 수량 합계({self.defect_sum().normalize():f})보다 불량 수량을 적게 할 수 없습니다.')
        prev = RoutingStep.objects.filter(item=wo.item_id, seq__lt=self.step.seq).order_by('-seq').first()
        if prev and not wo.results.filter(step=prev, good_qty__gt=0).exclude(pk=self.pk).exists():
            raise ValidationError(f'이전 공정 {prev.seq} {prev.process.name}의 양품 실적이 없어 이 공정을 등록할 수 없습니다.')
        if prev and prev.process.owner_id and not wo.results.filter(
                step=prev, good_qty__gt=0, handover_at__isnull=False).exclude(pk=self.pk).exists():
            raise ValidationError(f'이전 공정 {prev.seq} {prev.process.name}의 공정 담당자 인계 결재가 없어 이 공정을 등록할 수 없습니다.')
        if self.lot_id:
            if self.lot.item_id != wo.item_id:
                raise ValidationError('LOT의 품번이 작업지시 품번과 다릅니다.')
            if lot_changed(self, 'lot_id'):
                self.lot.assert_usable('실적 등록')

    @transaction.atomic
    def save(self, *args, **kwargs):
        if (self.pk and not getattr(self, '_edit_unlocked', False)
                and type(self).objects.filter(pk=self.pk, handover_at__isnull=False).exists()):
            raise ValidationError('인계 결재된 실적은 수정할 수 없습니다. 수정 요청 후 승인받으세요.')
        self.clean()
        super().save(*args, **kwargs)
        WorkOrder.objects.filter(pk=self.work_order_id, status=WorkOrder.PLANNED).update(status=WorkOrder.RUNNING)

    def defect_sum(self, exclude=None):
        qs = self.defects.exclude(pk=exclude) if exclude else self.defects.all()
        return qs.aggregate(s=models.Sum('qty'))['s'] or Decimal(0)


class DefectEntry(models.Model):
    """생산실적의 불량 유형별 수량. 합계는 실적의 불량 수량을 넘을 수 없다(모자라면 기록 화면에 경고만)."""
    work_result = models.ForeignKey(WorkResult, on_delete=models.CASCADE, related_name='defects', verbose_name='생산실적')
    defect_type = models.CharField('불량 유형', max_length=100,
                                   help_text='예: 치수, 이물, 외관 (부적합 유형과 같은 이름을 쓰면 함께 보기 쉽다)')
    qty = models.DecimalField('수량', max_digits=12, decimal_places=3)
    note = models.CharField('내용', max_length=200, blank=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '불량 유형별 수량'

    def __str__(self):
        return f'{self.work_result} {self.defect_type} {Decimal(self.qty).normalize():f}'

    def clean(self):
        if self.qty is not None and self.qty <= 0:
            raise ValidationError({'qty': '수량은 0보다 커야 합니다.'})
        if self.work_result_id and self.qty:
            r = self.work_result
            if r.defect_sum(exclude=self.pk) + self.qty > (r.defect_qty or 0):
                raise ValidationError(f'불량 유형별 수량 합계가 실적의 불량 수량({Decimal(r.defect_qty).normalize():f})보다 많습니다.')

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)


def import_targets():
    """들여오기 대상 선택지(core/importer.py targets). 호출형이라 대상이 늘어도 마이그레이션이 필요 없다."""
    from .importer import target_choices
    return target_choices()


class ImportProfile(models.Model):
    """회사별 엑셀/CSV 양식의 열 매핑. 코드를 고치지 않고 새 회사 양식을 받기 위한 설정."""
    name = models.CharField('이름', max_length=100, unique=True)
    target = models.CharField('대상', max_length=50, choices=import_targets)
    header_row = models.PositiveSmallIntegerField('제목 행 번호', default=1)
    mapping = models.JSONField('열 매핑', help_text='예: {"number": "지시번호", "item": "품번", "planned_qty": "수량", "due_date": "납기"}')
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '엑셀 가져오기 설정'

    def __str__(self):
        return self.name

    def clean(self):
        from .importer import target_of
        target = target_of(self)
        if target is None or not isinstance(self.mapping, dict):
            return  # 대상 선택지·JSON 형식은 칸 검사가 막는다
        bad = [k for k in self.mapping if k not in target.columns]
        if bad:
            raise ValidationError({'mapping': f'이 대상에 없는 칸입니다: {", ".join(bad)}. '
                                              f'쓸 수 있는 칸: {", ".join(target.columns)}'})


class Lot(models.Model):
    number = models.CharField('LOT/시리얼 번호', max_length=80, unique=True)
    item = models.ForeignKey(Item, on_delete=models.PROTECT, verbose_name='품목')
    work_order = models.ForeignKey(WorkOrder, on_delete=models.PROTECT, null=True, blank=True,
                                   related_name='lots', verbose_name='작업지시')
    is_serial = models.BooleanField('시리얼', default=False)
    qty = models.DecimalField('수량', max_digits=12, decimal_places=3, default=1)
    supplier = models.CharField('공급자', max_length=100, blank=True, help_text='구매 자재 LOT이면 입력 (공급자 성적표에 사용)')
    supplier_lot = models.CharField('공급자 LOT', max_length=80, blank=True,
                                    help_text='공급자가 붙인 LOT 번호(라벨). LOT 번호는 늘 우리가 매기고 이 번호로도 찾는다')
    partner = models.ForeignKey('core.Partner', on_delete=models.PROTECT, null=True, blank=True, related_name='lots',
                                limit_choices_to={'is_supplier': True}, verbose_name='거래처')
    po_line = models.ForeignKey('core.PurchaseOrderLine', on_delete=models.PROTECT, null=True, blank=True,
                                related_name='lots', verbose_name='발주 품목', help_text='구매 자재 입고면 발주 품목을 고른다')
    created_at = models.DateTimeField('생성', default=timezone.now)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = 'LOT'

    def __str__(self):
        return self.number

    @classmethod
    def find(cls, text):
        """스캔·입력한 글자로 LOT 하나: 우리 번호(대소문자 무시) → 공급자 LOT이 한 건뿐일 때. 없으면 None."""
        text = (text or '').strip()
        if not text:
            return None
        lot = cls.objects.filter(number=text).first() or cls.objects.filter(number__iexact=text).first()
        if lot:
            return lot
        found = list(cls.objects.filter(supplier_lot__iexact=text)[:2])
        return found[0] if len(found) == 1 else None

    @property
    def item_revision(self):
        """LOT 생성일에 유효했던 품목 개정(승인된 ECO 기준)."""
        return self.item.revision_on(timezone.localdate(self.created_at))

    def clean(self):
        if self.po_line_id:
            if self.item_id and self.po_line.item_id != self.item_id:
                raise ValidationError({'po_line': '발주 품목과 LOT 품목이 다릅니다.'})
            if self.po_line.order.cancelled_on and lot_changed(self, 'po_line_id'):
                raise ValidationError({'po_line': '취소된 발주로 입고할 수 없습니다.'})
            self.partner = self.partner or self.po_line.order.supplier
            self.supplier = self.supplier or self.partner.name[:100]

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)

    @property
    def incoming_result(self):
        """발주 품목의 입고 LOT 열: 최근 수입검사 판정(없으면 빈칸)."""
        insp = self.latest_inspection('INCOMING')
        return result_text(insp) if insp else ''

    @property
    def on_hold(self):
        return self.holds.filter(released_at__isnull=True).exists()

    def supplier_watch(self):
        """강화 검사 대상 공급자면 안내 문구(아니면 ''). 거래처 연결이 먼저, 없으면 공급자 이름이 같은 거래처."""
        partner = self.partner or (Partner.objects.filter(name=self.supplier, is_supplier=True).first() if self.supplier else None)
        return partner.watch_message() if partner else ''

    @property
    def lineage_gap(self):
        """원자재가 아닌데 투입 LOT이 없으면 계보 미등록 구간이다."""
        return self.item.item_type != Item.RAW and not self.parent_links.exists()

    def _walk(self, attr, next_attr):
        seen, stack = {}, [self]
        while stack:
            for link in getattr(stack.pop(), attr).select_related(f'{next_attr}__item'):  # 계보 표의 품번 표시용
                nxt = getattr(link, next_attr)
                if nxt.pk not in seen and nxt.pk != self.pk:
                    seen[nxt.pk] = nxt
                    stack.append(nxt)
        return list(seen.values())

    def descendants(self):
        """이 LOT이 투입되어 만들어진 모든 하위 LOT."""
        return self._walk('child_links', 'child')

    def ancestors(self):
        return self._walk('parent_links', 'parent')

    def latest_inspection(self, itype):
        """이 LOT의 가장 최근 검사(itype: INCOMING·PROCESS·OUTGOING). 없으면 None."""
        return self.inspections.filter(spec__inspection_type=itype).select_related('spec', 'inspector').order_by('-inspected_at', '-pk').first()

    @property
    def on_hand(self):
        """재고 잔량 = 수량 − 투입(계보) − 출하 + 재고 조정. 투입·출하가 넘쳐도 막지 않고 음수로 보인다(재고 현황 경고)."""
        total = lambda qs: qs.aggregate(s=models.Sum('qty'))['s'] or 0
        return self.qty - total(self.child_links) - total(self.shipments) + total(self.adjustments)

    def assert_usable(self, action):
        causes = sorted({h.nonconformance.number for h in self.holds.filter(released_at__isnull=True).select_related('nonconformance')})
        if causes:
            raise ValidationError(f"[부적합] {', '.join(causes)}: {self.number}은(는) 보류 중이라 {action}할 수 없습니다.")


def result_text(insp):
    """검사 판정 글자: 없음·판정 전·합격·불합격."""
    if insp is None:
        return '없음'
    return insp.get_result_display() or '판정 전'


def lot_changed(obj, field):
    """새 기록이거나 저장된 LOT과 다르면 True. 수정으로 보류·4M 인터록을 건너뛰지 못하게 한다.
    같은 LOT의 지난 기록(수량·메모) 정정은 LOT이 보류여도 막지 않는다."""
    if obj._state.adding:
        return True
    return type(obj).objects.filter(pk=obj.pk).values_list(field, flat=True).first() != getattr(obj, field)


class LotLink(models.Model):
    """투입 계보: parent LOT이 child LOT에 투입됨 (분할·병합 = N:M)."""
    parent = models.ForeignKey(Lot, on_delete=models.PROTECT, related_name='child_links', verbose_name='투입 LOT')
    child = models.ForeignKey(Lot, on_delete=models.PROTECT, related_name='parent_links', verbose_name='생산 LOT')
    qty = models.DecimalField('투입 수량', max_digits=12, decimal_places=3, default=1)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = 'LOT 계보'
        constraints = [models.UniqueConstraint(fields=['parent', 'child'], name='uniq_lot_link')]

    def __str__(self):
        return f'{self.parent} → {self.child}'

    def clean(self):
        if self.parent_id == self.child_id:
            raise ValidationError('같은 LOT을 자기 자신에 투입할 수 없습니다.')
        if self.parent_id and self.child_id and self.child in self.parent.ancestors():
            raise ValidationError('계보가 순환됩니다.')
        if self.parent_id and lot_changed(self, 'parent_id'):
            self.parent.assert_usable('투입')

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)


def save_numbered(obj, make, auto_pattern, save, tries=5):
    """새 기록 저장. 자동 번호(auto_pattern 모양)가 동시 등록으로 겹치면(PostgreSQL) 다음 번호로 다시 저장한다.
    모양이 다른 직접 입력 번호는 다시 매기지 않고 중복 오류를 그대로 낸다."""
    for i in range(tries):
        try:
            with transaction.atomic():  # 실패해도 바깥 트랜잭션을 살리는 저장점
                return save()
        except IntegrityError:
            if (i == tries - 1 or not re.fullmatch(auto_pattern, obj.number)
                    or not type(obj).objects.filter(number=obj.number).exists()):
                raise
            obj.number = make()


# shortcut: 하루 999건을 넘으면 순번 정렬이 깨진다, 그 전에 자릿수를 늘린다
def _nc_number():
    """NC-YYMMDD-001: 날짜별 순번. 중간 번호가 지워져도 겹치지 않게 그날 마지막 번호 다음으로 매긴다."""
    prefix = timezone.localtime().strftime('NC-%y%m%d-')
    last = Nonconformance.objects.filter(number__startswith=prefix).order_by('-number').values_list('number', flat=True).first()
    return f'{prefix}{int(last[-3:]) + 1 if last else 1:03d}'


class Nonconformance(models.Model):
    # 부적합(NCR)은 공급업체·사내 공정 둘만 새로 등록한다. 나머지는 옛 기록을 보여 주기 위해 남긴 값이다:
    # OUTGOING(출하검사)은 사내 공정으로 합쳤고, CLAIM·RETURN은 고객 불만(VoC)이 LOT 보류용으로 자동 만든 연동 부적합이다.
    ORIGINS = [('INCOMING', '공급업체 부적합'), ('PROCESS', '사내 공정 부적합'), ('OUTGOING', '사내 공정 부적합(출하검사)'),
               ('CLAIM', 'VoC(고객 불만)'), ('RETURN', 'VoC(고객 반품)')]
    NCR_ORIGINS = ORIGINS[:2]
    VOC_ORIGINS = ('CLAIM', 'RETURN')
    AFTER_APPROVAL = {'cost', 'customer_notified_on', 'capa_required', 'mailed_at'}  # 승인 뒤에도 기록하는 칸
    INTERLOCK = ['lot', 'detected_at', 'disposition', 'customer_approval_ref']  # 종결 뒤 바뀌면 보류 계산이 어긋나는 칸
    REWORK, REPAIR, SCRAP, RETURN, CONCESSION = 'REWORK', 'REPAIR', 'SCRAP', 'RETURN', 'CONCESSION'
    DISPOSITIONS = [(REWORK, '재작업'), (REPAIR, '수리'), (SCRAP, '폐기'), (RETURN, '반품'), (CONCESSION, '특채')]
    RELEASING = {REWORK, REPAIR, CONCESSION}  # 폐기·반품은 보류를 풀지 않는다

    number = models.CharField('부적합 번호', max_length=50, unique=True, default=_nc_number)
    origin = models.CharField('발생 유형', max_length=10, choices=ORIGINS, default='PROCESS')
    process = models.ForeignKey(Process, on_delete=models.PROTECT, null=True, blank=True, verbose_name='발견 공정')
    detected_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                                    related_name='+', verbose_name='발견자')
    lot = models.ForeignKey(Lot, on_delete=models.PROTECT, related_name='nonconformances', verbose_name='LOT')
    inspected_qty = models.DecimalField('검사·로트 수량', max_digits=12, decimal_places=3, null=True, blank=True)
    description = models.TextField('부적합 내용', help_text='5W1H: 언제·어디서·누가·무엇을·어떻게·왜')
    measured_value = models.CharField('규격 대비 측정값', max_length=200, blank=True, help_text='예: 두께 10.8mm (규격 9.5~10.5)')
    special_char = models.CharField('특별특성', max_length=2, choices=[('CC', 'CC(핵심·안전)'), ('SC', 'SC(중요)')], blank=True)
    contained_qty = models.DecimalField('격리 수량', max_digits=12, decimal_places=3, null=True, blank=True)
    sorting_result = models.TextField('재고·재공·출하분 선별 결과', blank=True)
    customer_notify = models.BooleanField('고객 통보 필요', default=False)
    customer_notified_on = models.DateField('고객 통보일', null=True, blank=True)
    capa_required = models.BooleanField('시정조치 필요', null=True, blank=True)
    detected_at = models.DateTimeField('발견 일시', default=timezone.now)
    defect_type = models.CharField('부적합 유형', max_length=100, blank=True, help_text='예: 치수, 이물, 외관, 용량 (파레토 집계 단위)')
    defect_qty = models.DecimalField('부적합 수량', max_digits=12, decimal_places=3, default=0)
    cost = models.DecimalField('실패비용(원)', max_digits=14, decimal_places=0, default=0,
                               help_text='폐기·재작업·선별·운송 등 이 부적합으로 든 비용')
    disposition = models.CharField('처분', max_length=10, choices=DISPOSITIONS, blank=True)
    customer_approval_ref = models.CharField('고객 특채 승인 문서번호', max_length=100, blank=True)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                                    verbose_name='MRB 승인자')
    approved_at = models.DateTimeField('승인 일시', null=True, blank=True)
    closed_at = models.DateTimeField('종결', null=True, blank=True)
    mailed_at = models.DateTimeField('메일 발송 일시', null=True, blank=True)
    history = HistoricalRecords()


    class Meta:
        verbose_name = verbose_name_plural = '부적합'

    def __str__(self):
        return f'{self.number} {self.lot}'

    @property
    def is_approved(self):
        return self.approved_at is not None

    def missing_fields(self):
        names = ['defect_type', 'sorting_result', 'contained_qty'] + (['process'] if self.origin in ('PROCESS', 'OUTGOING') else [])
        return [str(self._meta.get_field(n).verbose_name) for n in names if getattr(self, n) in (None, '')]

    def print_table(self):
        """양식지(부적합 보고서)의 ①~⑦ 구역표. 사진은 문서 API가 붙인다(core/api/records.py document_of)."""
        def d(v, empty='-'):
            return empty if v in (None, '') else v

        def when(t):
            return timezone.localtime(t).strftime('%Y-%m-%d %H:%M') if t else '-'

        notify = '불필요'
        if self.customer_notify:
            notify = f'필요 (통보일 {self.customer_notified_on})' if self.customer_notified_on else '필요 (미통보)'
        rows = [
            ['① 구분', '발생 유형', self.get_origin_display()], ['', '발견 공정', d(self.process)],
            ['', '발견자', d(self.detected_by)], ['', '발견 일시', when(self.detected_at)],
            ['② 대상', 'LOT', self.lot], ['', '품번', self.lot.item], ['', '공급자', d(self.lot.supplier)],
            ['', '부적합 수량', self.defect_qty], ['', '검사·로트 수량', d(self.inspected_qty)],
            ['③ 현상', '부적합 유형', d(self.defect_type)], ['', '상세 내용', self.description],
            ['', '규격 대비 측정값', d(self.measured_value)], ['', '특별특성', d(self.special_char, '해당 없음')],
            ['④ 긴급 조치', '격리 수량', d(self.contained_qty)], ['', '선별 결과', d(self.sorting_result)], ['', '고객 통보', notify],
            ['⑤ 처분', '처분', d(self.get_disposition_display())], ['', '특채 고객 승인번호', d(self.customer_approval_ref)],
            ['', '실패비용(원)', self.cost],
            ['⑥ 후속', '시정조치 필요', {True: '필요', False: '불필요'}.get(self.capa_required, '-')],
            ['⑦ 승인', 'MRB 승인자', d(self.approved_by)], ['', '승인 일시', when(self.approved_at)], ['', '종결', when(self.closed_at)],
        ]
        return '부적합 보고서', ['구역', '항목', '내용'], rows

    def clean(self):
        if not self.disposition:
            return
        if self._state.adding:
            raise ValidationError('처분은 부적합 등록(보류) 후에 입력합니다.')
        if not self.approved_by_id or not is_approver(self.approved_by):
            raise ValidationError('처분에는 품질팀장(MRB 승인자)이 필요합니다.')
        if self.disposition in (self.REWORK, self.REPAIR) and not self.lot.inspections.filter(
                result='PASS', inspected_at__gt=self.detected_at).exists():
            raise ValidationError('재작업·수리는 부적합 발견 이후 재검사 합격 기록이 있어야 보류를 해제합니다.')
        if self.disposition == self.CONCESSION and not self.customer_approval_ref:
            raise ValidationError('특채는 고객 승인 문서번호가 필요합니다.')

    def _check_closed_lock(self):
        """종결 뒤 잠금. admin은 core.rules.nc_locked_fields로 같은 칸을 읽기 전용으로 보인다."""
        old = type(self).objects.filter(pk=self.pk, closed_at__isnull=False).first() if self.pk else None
        if old is None:
            return
        changed = {f.name for f in self._meta.concrete_fields if getattr(old, f.attname) != getattr(self, f.attname)}
        if changed & set(self.INTERLOCK):  # 관리자·수정 승인으로도 못 바꾼다 (새 MRB 서명 없이 보류가 풀리거나 남는다)
            raise ValidationError('종결된 부적합의 보류 인터록 칸(LOT·발견 일시·처분·특채 승인번호)은 바꿀 수 없습니다.')
        if changed - self.AFTER_APPROVAL and not getattr(self, '_edit_unlocked', False):  # core.rules.begin_edit
            raise ValidationError('종결된 부적합은 수정할 수 없습니다. 수정 요청 후 승인받아야 합니다.')

    @transaction.atomic
    def save(self, *args, **kwargs):
        self._check_closed_lock()
        self.clean()
        is_new = self._state.adding
        if self.disposition and not self.closed_at:
            self.closed_at = timezone.now()
        if is_new:
            save_numbered(self, _nc_number, r'NC-\d{6}-\d{3}', lambda: super(Nonconformance, self).save(*args, **kwargs))
        else:
            super().save(*args, **kwargs)
        if is_new:
            # 인터록: 해당 LOT과 하위 계보 전체를 자동 보류
            bulk_create_with_history([Hold(lot=lot, nonconformance=self) for lot in [self.lot, *self.lot.descendants()]], Hold)
        elif self.disposition in self.RELEASING:
            holds = list(self.holds.filter(released_at__isnull=True))
            for h in holds:
                h.released_at = self.closed_at
            bulk_update_with_history(holds, Hold, ['released_at'])  # 보류 생성·해제도 변경 이력에 남긴다


PHOTO_EXTS = {'jpg', 'jpeg', 'png', 'heic', 'heif', 'webp'}
PHOTO_MAX_MB = 10


def validate_photo(f):
    if getattr(f, '_committed', False):  # 이미 저장된 사진은 다시 검사하지 않는다 (디스크에서 사라졌어도 행 저장은 된다)
        return
    ext = os.path.splitext(f.name)[1].lower().lstrip('.')
    if ext not in PHOTO_EXTS:
        raise ValidationError(f'사진 파일만 올릴 수 있습니다 ({", ".join(sorted(PHOTO_EXTS))}): {f.name}')
    if f.size > PHOTO_MAX_MB * 1024 * 1024:
        raise ValidationError(f'사진 한 장은 {PHOTO_MAX_MB}MB 이하여야 합니다: {f.name}')


class NonconformancePhoto(models.Model):
    nonconformance = models.ForeignKey(Nonconformance, on_delete=models.CASCADE, related_name='photos', verbose_name='부적합')
    file = models.FileField('사진', upload_to='nc/%Y/', validators=[validate_photo])
    caption = models.CharField('설명', max_length=200, blank=True)
    uploaded_at = models.DateTimeField('올린 일시', default=timezone.now)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '부적합 사진'

    def __str__(self):
        return self.caption or os.path.basename(self.file.name)


@receiver(post_delete, sender=NonconformancePhoto)
def _delete_photo_file(sender, instance, **kwargs):
    # 삭제가 롤백되면 파일도 남아야 하므로 커밋 뒤에 지운다 (관리 화면 사진 삭제·부적합 삭제 모두)
    transaction.on_commit(lambda: instance.file.delete(save=False))


class Hold(models.Model):
    lot = models.ForeignKey(Lot, on_delete=models.PROTECT, related_name='holds')
    nonconformance = models.ForeignKey(Nonconformance, on_delete=models.PROTECT, related_name='holds')
    created_at = models.DateTimeField(default=timezone.now)
    released_at = models.DateTimeField(null=True, blank=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '보류'

    def __str__(self):
        return f'{self.lot} 보류 ({self.nonconformance.number})'  # 부적합 글자에 LOT이 또 들어 있어 번호만


class Shipment(models.Model):
    lot = models.ForeignKey(Lot, on_delete=models.PROTECT, related_name='shipments', verbose_name='LOT')
    customer = models.CharField('고객사', max_length=100, blank=True, help_text='비우면 거래처·수주 고객 이름')
    so_line = models.ForeignKey('core.SalesOrderLine', on_delete=models.PROTECT, null=True, blank=True,
                                related_name='shipments', verbose_name='수주 품목')
    partner = models.ForeignKey('core.Partner', on_delete=models.PROTECT, null=True, blank=True, related_name='shipments',
                                limit_choices_to={'is_customer': True}, verbose_name='거래처')
    qty = models.DecimalField('수량', max_digits=12, decimal_places=3)
    shipped_at = models.DateTimeField('출하 일시', default=timezone.now)
    due_date = models.DateField('약속 납기', null=True, blank=True, help_text='비우면 수주 납기, 그다음 LOT 작업지시 납기로 납기 준수율(OTD)을 잰다')
    premium_freight = models.BooleanField('특별 운송', default=False, help_text='납기를 맞추려고 쓴 긴급·항공 운송(IATF 9.1.2.1)')
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '출하'

    def __str__(self):
        return f'{self.lot} → {self.customer}'

    @property
    def due(self):
        """납기: 약속 납기, 없으면 수주 납기, 없으면 LOT 작업지시 납기."""
        if self.due_date or self.so_line_id:
            return self.due_date or self.so_line.due
        wo = self.lot.work_order if self.lot_id else None
        return wo.due_date if wo else None

    @property
    def on_time(self):
        """납기 준수(출하일 ≤ 납기). 납기를 모르면 None(OTD 집계에서 뺀다)."""
        due = self.due
        return None if due is None else timezone.localtime(self.shipped_at).date() <= due

    COA_HEADER = ['검사항목', '특별특성', 'LSL', 'USL', '단위', '측정값', '판정']

    def print_table(self):
        """인쇄 화면(core.views.print_view)에 붙는 표 = 출하성적서."""
        return '출하성적서', self.COA_HEADER, self.coa_rows()

    @property
    def outgoing_result(self):
        """출하 목록 열: 이 LOT의 최근 출하검사 판정(없으면 빈칸)."""
        insp = self.lot.latest_inspection('OUTGOING')
        return result_text(insp) if insp else ''

    def coa_inspection(self):
        """성적서 근거: 이 LOT의 최신 합격 출하검사, 없으면 최신 합격 공정검사."""
        for itype in ('OUTGOING', 'PROCESS'):
            insp = (self.lot.inspections.filter(result='PASS', spec__inspection_type=itype)
                    .select_related('spec', 'inspector').order_by('-inspected_at').first())
            if insp:
                return insp
        return None

    def print_head(self):
        """양식지(출하성적서) 머리: 고객·품목·LOT·수량·출하일·검사 근거."""
        item, insp = self.lot.item, self.coa_inspection()
        who = (insp.inspector.get_full_name() or insp.inspector.username) if insp and insp.inspector else ''
        basis = (f'{insp.spec.get_inspection_type_display()} {timezone.localtime(insp.inspected_at):%Y-%m-%d} 합격'
                 + (f' ({who})' if who else '')) if insp else '합격 검사 없음'
        return [['고객사', self.customer], ['품목', f'{item.code} {item.name}'], ['LOT', self.lot.number],
                ['수량', format(self.qty.normalize(), 'f')], ['출하 일시', f'{timezone.localtime(self.shipped_at):%Y-%m-%d %H:%M}'],
                ['검사 근거', basis]]

    def print_more(self):
        """출하성적서 뒤 표: 투입 LOT(계보 전체)과 그 수입검사 판정."""
        rows = []
        for a in sorted(self.lot.ancestors(), key=lambda lot: lot.number):
            supplier = a.supplier or (a.partner.name if a.partner_id else '')
            rows.append([a.number, f'{a.item.code} {a.item.name}', supplier, result_text(a.latest_inspection('INCOMING'))])
        return [{'title': '투입 LOT', 'columns': ['LOT', '품목', '공급자', '수입검사'], 'rows': rows}] if rows else []

    def coa_rows(self):
        """출하성적서 표: 이 LOT의 최신 합격 출하검사(없으면 공정검사) 항목별 결과. 엑셀 매핑 예: {"A10": "coa_rows"}"""
        insp = self.coa_inspection()
        if not insp:
            return []
        rows = []
        for m in insp.measurements.select_related('characteristic').order_by('characteristic_id', 'pk'):
            c = m.characteristic
            value = m.value if c.is_variable else ('OK' if m.ok else 'NG')
            rows.append([c.name, c.special or None, c.lsl, c.usl, c.unit or None, value, '합격' if m.passed else '불합격'])
        return rows
    coa_rows.report_safe = True  # 엑셀 양식(ExcelTemplate.fill)이 호출해도 되는 읽기 전용 메서드

    def clean(self):
        if self.lot_id and lot_changed(self, 'lot_id'):
            self.lot.assert_usable('출하')
            # 4M 변경 후 초품 합격 전에는 출하 금지 (qms 앱이 정의, core는 qms를 import하지 않는다)
            waiting = apps.get_model('qms', 'ChangeRequest').awaiting_first_article(self.lot.item)
            if waiting:
                raise ValidationError(f'[4M 변경] {", ".join(c.number for c in waiting)}: 초품 검사 합격 전이라 출하할 수 없습니다.')
        if self.so_line_id:
            if self.lot_id and self.lot.item_id != self.so_line.item_id:
                raise ValidationError({'so_line': '수주 품목과 LOT 품목이 다릅니다.'})
            if self.so_line.order.cancelled_on and lot_changed(self, 'so_line_id'):
                raise ValidationError({'so_line': '취소된 수주로 출하할 수 없습니다.'})
            self.partner = self.partner or self.so_line.order.customer
        if not self.customer and self.partner_id:
            self.customer = self.partner.name
        if not self.customer:
            raise ValidationError({'customer': '고객사를 넣거나 거래처·수주 품목을 고르세요.'})

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)


class StockAdjustment(models.Model):
    """재고 조정(ERP I3): 실사 차이·폐기·반품 등으로 LOT 잔량을 더하거나 뺀다. 보류 LOT도 폐기·반품은 된다."""
    REASONS = [('COUNT', '실사 차이'), ('SCRAP', '폐기'), ('RETURN', '반품'), ('OTHER', '기타')]
    lot = models.ForeignKey(Lot, on_delete=models.PROTECT, related_name='adjustments', verbose_name='LOT')
    qty = models.DecimalField('조정 수량', max_digits=12, decimal_places=3, help_text='늘리면 +, 줄이면 − (예: 폐기 −5)')
    reason = models.CharField('사유', max_length=10, choices=REASONS)
    note = models.CharField('비고', max_length=200, blank=True)
    adjusted_at = models.DateTimeField('조정 일시', default=timezone.now)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '재고 조정'
        ordering = ['-adjusted_at', '-pk']

    def __str__(self):
        return f'{self.lot} {self.get_reason_display()} {self.qty:+}'

    def clean(self):
        if self.qty == 0:
            raise ValidationError({'qty': '조정 수량은 0이 아니어야 합니다.'})
        if self.lot_id and self.qty is not None:
            left = self.lot.on_hand - (StockAdjustment.objects.get(pk=self.pk).qty if self.pk else 0)
            if left + self.qty < 0:
                raise ValidationError({'qty': f'조정하면 {self.lot} 잔량이 0보다 작아집니다(지금 잔량 {left:g}).'})

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)


class EditRequest(models.Model):
    """삭제·수정 요청. 관리자(슈퍼유저)가 승인해야 삭제되거나 승인된 기록의 잠금이 1회 풀린다."""
    DELETE, EDIT = 'DELETE', 'EDIT'
    KINDS = [(DELETE, '삭제'), (EDIT, '수정')]
    PENDING, APPROVED, REJECTED, USED = 'PENDING', 'APPROVED', 'REJECTED', 'USED'
    STATUSES = [(PENDING, '대기'), (APPROVED, '승인'), (REJECTED, '거절'), (USED, '수정 완료')]

    kind = models.CharField('요청 종류', max_length=6, choices=KINDS)
    content_type = models.ForeignKey(ContentType, on_delete=models.PROTECT, verbose_name='기록 종류')
    object_id = models.PositiveBigIntegerField('기록 번호')
    target = GenericForeignKey('content_type', 'object_id')
    object_repr = models.CharField('대상 기록', max_length=200)
    reason = models.TextField('사유')
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+',
                                     verbose_name='요청자')
    requested_at = models.DateTimeField('요청 일시', default=timezone.now)
    status = models.CharField('상태', max_length=8, choices=STATUSES, default=PENDING)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                                   related_name='+', verbose_name='처리자')
    decided_at = models.DateTimeField('처리 일시', null=True, blank=True)
    reject_reason = models.TextField('거절 사유', blank=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '삭제·수정 요청'
        ordering = ['-requested_at']

    def __str__(self):
        return f'{self.get_kind_display()} 요청: {self.object_repr}'

    @transaction.atomic
    def decide(self, user, approve, reject_reason=''):
        from .records import delete_record
        if not user.is_superuser:
            raise PermissionDenied('시스템 관리자만 처리할 수 있습니다.')
        if self.status != self.PENDING:
            raise ValidationError('이미 처리된 요청입니다.')
        if approve and self.kind == self.DELETE:
            if self.target is None:
                raise ValidationError('대상 기록이 이미 없습니다.')
            try:
                delete_record(self.target)
            except ProtectedError as e:
                raise ValidationError('먼저 지워야 할 기록: ' + ', '.join(map(str, e.protected_objects)))
            self._meta.get_field('target').delete_cached_value(self)  # 지워진 객체를 들고 있으면 save()가 거부한다
        self.status = self.APPROVED if approve else self.REJECTED
        self.decided_by, self.decided_at, self.reject_reason = user, timezone.now(), reject_reason
        self.save()


class RevisionLog(models.Model):
    """사용자가 신청하고 승인자가 확정하는 개정 이력. 확정되면 수정·삭제할 수 없다."""
    PENDING, CONFIRMED = 'PENDING', 'CONFIRMED'
    STATUSES = [(PENDING, '대기'), (CONFIRMED, '확정')]
    LOCKED_MSG = '확정된 개정 이력은 수정할 수 없습니다.'

    content_type = models.ForeignKey(ContentType, on_delete=models.PROTECT, verbose_name='기록 종류')
    object_id = models.PositiveBigIntegerField('기록 번호')
    target = GenericForeignKey('content_type', 'object_id')
    object_repr = models.CharField('대상 기록', max_length=200)
    label = models.CharField('개정', max_length=20)
    changes = models.TextField('변경 내용')
    reason = models.TextField('사유')
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+',
                                     verbose_name='신청자')
    requested_at = models.DateTimeField('신청 일시', auto_now_add=True)
    status = models.CharField('상태', max_length=9, choices=STATUSES, default=PENDING)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                                    related_name='+', verbose_name='승인자')
    approved_at = models.DateTimeField('승인 일시', null=True, blank=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '개정 이력'
        ordering = ['requested_at', 'pk']

    def __str__(self):
        return f'{self.object_repr} {self.label}'

    def save(self, *args, **kwargs):
        if self.pk and RevisionLog.objects.filter(pk=self.pk, status=self.CONFIRMED).exists():
            raise ValidationError(self.LOCKED_MSG)
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.status == self.CONFIRMED or (self.pk and RevisionLog.objects.filter(pk=self.pk, status=self.CONFIRMED).exists()):
            raise ValidationError(self.LOCKED_MSG)
        return super().delete(*args, **kwargs)


class MasterModel(models.Model):
    """기준정보 공통 칸. 행은 지우지 않고 '사용'을 끈다. 사용자 정의 칸 값은 extra에 둔다."""
    created_at = models.DateTimeField('등록 일시', auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   editable=False, related_name='+', verbose_name='등록자')
    updated_at = models.DateTimeField('수정 일시', auto_now=True)
    active = models.BooleanField('사용', default=True)
    note = models.TextField('비고', blank=True)
    extra = models.JSONField('사용자 정의 필드', default=dict, blank=True)
    history = HistoricalRecords(inherit=True)

    class Meta:
        abstract = True

    def clean(self):
        validate_extra(self)


def validate_extra(obj):
    """사용자 정의 칸(FieldDef) 값 검사. 정의에 없는 키(사용 중지된 칸 포함)는 그대로 둔다."""
    import datetime
    from decimal import Decimal, InvalidOperation
    extra, errors = obj.extra if isinstance(obj.extra, dict) else {}, []
    for d in FieldDef.objects.filter(target=ContentType.objects.get_for_model(type(obj)), active=True):
        v = extra.get(d.key)
        if v in (None, ''):
            if d.required:
                errors.append(f'{d.label}: 값을 입력하세요.')
            continue
        if d.kind == FieldDef.NUMBER:
            try:
                num = Decimal(str(v))
                if isinstance(v, bool) or not num.is_finite():
                    raise InvalidOperation
                extra[d.key] = int(num) if num == num.to_integral_value() else float(num)
            except InvalidOperation:
                errors.append(f'{d.label}: 숫자가 아닙니다.')
        elif d.kind == FieldDef.DATE:
            try:
                datetime.date.fromisoformat(v) if isinstance(v, str) and len(v) == 10 else int('x')
            except ValueError:
                errors.append(f'{d.label}: 날짜 형식(YYYY-MM-DD)이 아닙니다.')
        elif d.kind == FieldDef.BOOL:
            extra[d.key] = bool(v)
        elif d.kind == FieldDef.CHOICE and v not in d.choices:
            errors.append(f'{d.label}: 선택지에 없는 값입니다.')
        elif d.kind in (FieldDef.PARTNER, FieldDef.USER):
            from django.contrib.auth import get_user_model
            model, msg = (Partner, '없는 거래처입니다.') if d.kind == FieldDef.PARTNER else (get_user_model(), '없는 사용자입니다.')
            if not (isinstance(v, int) and not isinstance(v, bool) and model.objects.filter(pk=v).exists()):
                errors.append(f'{d.label}: {msg}')
    obj.extra = extra
    if errors:
        raise ValidationError({'extra': errors})


class Department(MasterModel):
    CYCLE_MSG = '상위 부서가 자기 자신이나 하위 부서일 수 없습니다.'

    code = models.CharField('부서 코드', max_length=10, unique=True)
    name = models.CharField('부서 이름', max_length=60)
    parent = models.ForeignKey('self', on_delete=models.PROTECT, null=True, blank=True, related_name='children',
                               verbose_name='상위 부서')
    manager = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='+', verbose_name='부서장')
    sort = models.PositiveIntegerField('정렬', default=0)

    class Meta:
        verbose_name = verbose_name_plural = '부서'
        ordering = ['sort', 'code']

    def __str__(self):
        return self.name

    def clean(self):
        super().clean()
        seen, p = set(), self.parent
        while p is not None and p.pk not in seen:
            if p is self or (self.pk and p.pk == self.pk):
                raise ValidationError({'parent': self.CYCLE_MSG})
            seen.add(p.pk)
            p = p.parent


class Member(models.Model):
    """사용자 인사 정보(조직도). 계정·역할은 auth.User·그룹에 두고, 화면은 core/api/users.py가 시스템 관리자에게만 연다."""
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='member', verbose_name='사용자')
    department = models.ForeignKey(Department, on_delete=models.PROTECT, null=True, blank=True, related_name='members',
                                   verbose_name='부서')
    employee_no = models.CharField('사번', max_length=20, blank=True)
    position = models.CharField('직위', max_length=20, blank=True, help_text='예: 사원, 대리, 과장')
    title = models.CharField('직책', max_length=20, blank=True, help_text='예: 팀장, 파트장')
    phone = models.CharField('연락처', max_length=30, blank=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '인사 정보'

    def __str__(self):
        return str(self.user)


class Partner(MasterModel):
    """공급자·고객사·외주처·교정기관 (한 회사가 여러 구분을 가질 수 있다)."""
    ROLE_MSG = '공급자·고객사·외주처·교정기관 중 하나 이상을 고르세요.'
    NEW, APPROVED, CONDITIONAL, SUSPENDED = 'new', 'approved', 'conditional', 'suspended'
    STATUS_CHOICES = [(NEW, '신규 평가'), (APPROVED, '승인'), (CONDITIONAL, '조건부 승인'), (SUSPENDED, '거래 중지')]
    GRADE_CHOICES = [(g, g) for g in 'ABCD']

    CODE_PREFIX = 'P'
    CONTACT_KEYS = ('role', 'name', 'phone', 'email')  # 담당자 한 줄: 업무·이름·전화·이메일

    code = models.CharField('거래처 코드', max_length=20, unique=True, blank=True,
                            help_text='비우면 P0001처럼 다음 번호를 매긴다.')
    name = models.CharField('거래처 이름', max_length=100)
    is_supplier = models.BooleanField('공급자(자재·부품)', default=False,
                                      help_text='외부 공급자(ISO 9001 8.4)에는 외주처·교정기관도 들어간다.')
    is_customer = models.BooleanField('고객사', default=False)
    is_outsource = models.BooleanField('외주처', default=False)
    is_calibrator = models.BooleanField('교정기관', default=False)
    contacts = models.JSONField('담당자', default=list, blank=True)
    # 옛 품질 담당 칸: 0017에서 contacts로 옮겼다. 열 삭제는 사용자 승인 뒤
    qc_name = models.CharField('품질 담당자', max_length=30, blank=True)
    qc_phone = models.CharField('품질 담당 전화', max_length=30, blank=True)
    qc_email = models.EmailField('품질 담당 이메일', blank=True)
    status = models.CharField('거래 상태', max_length=12, choices=STATUS_CHOICES, default=NEW)
    grade = models.CharField('평가 등급', max_length=1, choices=GRADE_CHOICES, blank=True)
    evaluated_on = models.DateField('평가일', null=True, blank=True)

    class Meta:
        verbose_name = verbose_name_plural = '거래처'
        ordering = ['code']

    def __str__(self):
        return self.name

    WATCH_GRADES = ('C', 'D')
    WATCH_STATUS = (CONDITIONAL, SUSPENDED)

    def watch_message(self):
        """평가 등급 C·D 또는 조건부 승인·거래 중지면 강화 검사 안내 (경고만 — 입고·검사를 막지 않는다)."""
        why = ([f'평가 등급 {self.grade}'] if self.grade in self.WATCH_GRADES else []) + \
              ([f'거래 상태 「{self.get_status_display()}」'] if self.status in self.WATCH_STATUS else [])
        if not why:
            return ''
        return f'강화 검사 대상 공급자입니다({self.name}: {", ".join(why)}). 검사기준의 샘플링보다 시료를 늘려 검사하세요.'

    def clean(self):
        super().clean()
        if not (self.is_supplier or self.is_customer or self.is_outsource or self.is_calibrator):
            raise ValidationError(self.ROLE_MSG)
        self.contacts = self.clean_contacts(self.contacts)
        if not self.code:
            self.code = self.next_code()

    def save(self, *args, **kwargs):
        if not self.code:  # full_clean 없이 저장하는 길(셸·관리 명령)도 번호를 매긴다
            self.code = self.next_code()
        super().save(*args, **kwargs)

    @classmethod
    def next_code(cls):
        # shortcut: 동시에 두 명이 새 거래처를 저장하면 같은 번호가 나와 unique 오류가 난다 — 혼자 쓰는 동안은 둔다
        nums = [int(c[len(cls.CODE_PREFIX):]) for c in
                cls.objects.filter(code__regex=rf'^{cls.CODE_PREFIX}[0-9]+$').values_list('code', flat=True)]
        return f'{cls.CODE_PREFIX}{max(nums, default=0) + 1:04d}'

    @classmethod
    def clean_contacts(cls, rows):
        """담당자 줄 목록을 검사한다. 빈 줄은 버리고, 이름은 꼭, 이메일은 형식을 본다."""
        from django.core.validators import validate_email
        if rows in (None, ''):
            return []
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise ValidationError({'contacts': '담당자 형식이 올바르지 않습니다.'})
        out = []
        for i, r in enumerate(rows, 1):
            row = {k: str(r.get(k) or '').strip()[:100] for k in cls.CONTACT_KEYS}
            if not any(row.values()):
                continue
            if not row['name']:
                raise ValidationError({'contacts': f'{i}번째 담당자의 이름을 입력하세요.'})
            if row['email']:
                try:
                    validate_email(row['email'])
                except ValidationError:
                    raise ValidationError({'contacts': f'{i}번째 담당자의 이메일 형식이 올바르지 않습니다.'})
            out.append(row)
        return out


class PartnerCertificate(models.Model):
    STANDARD_CHOICES = [(s, s) for s in ('ISO 9001', 'IATF 16949', 'AS9100', 'ISO 17025', 'ISO 14001', 'NADCAP')] + [('etc', '기타')]

    partner = models.ForeignKey(Partner, on_delete=models.CASCADE, related_name='certificates', verbose_name='거래처')
    standard = models.CharField('인증 규격', max_length=20, choices=STANDARD_CHOICES)
    cert_no = models.CharField('인증 번호', max_length=60, blank=True)
    valid_until = models.DateField('유효 기한')
    file = models.FileField('인증서 파일', upload_to='partner_cert/%Y/', blank=True)  # 기밀 아님 → MEDIA
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '거래처 인증'
        ordering = ['valid_until']

    def __str__(self):
        return f'{self.partner} {self.get_standard_display()}'


class Project(MasterModel):
    """고객사 아래 개발·양산 프로젝트(차종·프로그램). 품목이 프로젝트를 가리킨다."""
    PLAN, DEV, MASS, CLOSED = 'plan', 'dev', 'mass', 'closed'
    STATUS_CHOICES = [(PLAN, '계획'), (DEV, '개발'), (MASS, '양산'), (CLOSED, '종료')]
    CODE_PREFIX = 'PJ'

    code = models.CharField('프로젝트 코드', max_length=20, unique=True, blank=True,
                            help_text='비우면 PJ0001처럼 다음 번호를 매긴다.')
    name = models.CharField('프로젝트 이름', max_length=100)
    customer = models.ForeignKey(Partner, on_delete=models.PROTECT, related_name='projects', verbose_name='고객사',
                                 limit_choices_to={'is_customer': True})
    program = models.CharField('차종·프로그램', max_length=60, blank=True)
    start_date = models.DateField('시작일', null=True, blank=True)
    end_date = models.DateField('종료일', null=True, blank=True)
    status = models.CharField('진행 상태', max_length=8, choices=STATUS_CHOICES, default=PLAN)
    routing_template = models.ForeignKey(RoutingTemplate, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                         verbose_name='기본 공정 템플릿',
                                         help_text='이 프로젝트로 새 품목을 만들면 이 공정 순서가 라우팅에 들어간다.')

    class Meta:
        verbose_name = verbose_name_plural = '프로젝트'
        ordering = ['code']

    def __str__(self):
        return self.name

    def clean(self):
        super().clean()
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValidationError({'end_date': '종료일이 시작일보다 빠를 수 없습니다.'})
        if not self.code:
            self.code = self.next_code()

    def save(self, *args, **kwargs):
        if not self.code:
            self.code = self.next_code()
        super().save(*args, **kwargs)

    next_code = classmethod(Partner.next_code.__func__)  # 같은 방식, 머리글자만 PJ


def _daily_number(model, prefix):
    """PREFIX-YYMMDD-001: 날짜별 순번(_nc_number와 같은 방식)."""
    head = timezone.localtime().strftime(f'{prefix}-%y%m%d-')
    last = model.objects.filter(number__startswith=head).order_by('-number').values_list('number', flat=True).first()
    return f'{head}{int(last[-3:]) + 1 if last else 1:03d}'


class SalesOrder(models.Model):
    """수주(ISO 9001 8.2 고객 요구사항): 고객 주문 머리. 품목·수량·납기는 줄(SalesOrderLine)에 둔다. 상태는 계산한다."""
    number = models.CharField('수주 번호', max_length=30, unique=True, blank=True, help_text='비우면 SO-YYMMDD-001로 매긴다')
    customer = models.ForeignKey(Partner, on_delete=models.PROTECT, related_name='sales_orders',
                                 limit_choices_to={'is_customer': True}, verbose_name='고객사')
    customer_po_no = models.CharField('고객 발주 번호', max_length=60, blank=True)
    ordered_on = models.DateField('수주일', default=timezone.localdate)
    sales_rep = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                  related_name='+', verbose_name='영업 담당')
    cancelled_on = models.DateField('취소일', null=True, blank=True, help_text='넣으면 이 수주로 더 출하할 수 없다')
    note = models.TextField('비고', blank=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '수주'
        ordering = ['-ordered_on', '-pk']

    def __str__(self):
        return f'{self.number} {self.customer}' if self.customer_id else self.number

    @property
    def status(self):
        """취소 > 완료(모든 줄 출하 ≥ 수주) > 일부 출하 > 생산 중(작업지시 있음) > 접수."""
        if self.cancelled_on:
            return '취소'
        lines = list(self.lines.all())
        shipped = [ln.shipped_qty for ln in lines]
        if lines and all(s >= ln.qty for s, ln in zip(shipped, lines)):
            return '완료'
        if any(shipped):
            return '일부 출하'
        if any(ln.work_orders.exists() for ln in lines):
            return '생산 중'
        return '접수'

    @property
    def total_qty(self):
        return sum((ln.qty for ln in self.lines.all()), Decimal(0))

    @property
    def due(self):
        """가장 이른 줄 납기(약속 납기가 있으면 그것)."""
        return min((ln.due for ln in self.lines.all()), default=None)

    def clean(self):
        # 새 수주만 본다: 거래가 중지돼도 이미 받은 수주의 정정·출하 기록은 막지 않는다
        if self.customer_id and (self._state.adding or lot_changed(self, 'customer_id')):
            if not self.customer.is_customer:
                raise ValidationError({'customer': '고객으로 표시된 거래처만 수주할 수 있습니다.'})
            if self.customer.status == Partner.SUSPENDED:
                raise ValidationError({'customer': '거래 중지된 고객입니다.'})

    def save(self, *args, **kwargs):
        self.clean()
        if not self.number:
            self.number = _daily_number(SalesOrder, 'SO')
        super().save(*args, **kwargs)


class SalesOrderLine(models.Model):
    """수주 품목 줄: 품목·수량·납기. 작업지시·출하가 이 줄을 가리켜 납기와 출하 진도를 잰다."""
    order = models.ForeignKey(SalesOrder, on_delete=models.CASCADE, related_name='lines', verbose_name='수주')
    line_no = models.PositiveSmallIntegerField('줄 번호', blank=True, help_text='비우면 다음 번호')
    item = models.ForeignKey(Item, on_delete=models.PROTECT, related_name='sales_lines', verbose_name='품목')
    qty = models.DecimalField('수주 수량', max_digits=12, decimal_places=3, validators=[MinValueValidator(Decimal('0.001'))])
    unit_price = models.DecimalField('단가', max_digits=14, decimal_places=2, null=True, blank=True)
    requested_on = models.DateField('요청 납기')
    promised_on = models.DateField('약속 납기', null=True, blank=True, help_text='고객과 다시 약속한 납기. 있으면 요청 납기 대신 쓴다')
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '수주 품목'
        ordering = ['order', 'line_no']
        constraints = [models.UniqueConstraint(fields=['order', 'line_no'], name='uniq_so_line')]

    def __str__(self):
        return f'{self.order.number}-{self.line_no} {self.item.code}'

    @property
    def due(self):
        return self.promised_on or self.requested_on

    @classmethod
    def open_lines(cls):
        """출하를 다 못 한 줄(취소 수주 제외). due_on = 약속 납기, 없으면 요청 납기."""
        zero = models.Value(Decimal('0'), output_field=models.DecimalField(max_digits=12, decimal_places=3))
        return (cls.objects.filter(order__cancelled_on__isnull=True)
                .annotate(due_on=Coalesce('promised_on', 'requested_on'), shipped=Coalesce(models.Sum('shipments__qty'), zero))
                .filter(shipped__lt=models.F('qty')))

    @property
    def shipped_qty(self):
        return self.shipments.aggregate(s=models.Sum('qty'))['s'] or Decimal('0')

    @property
    def otd(self):
        """마지막 출하일이 납기 안이면 정시. 다 내보내지 않았으면 미출하."""
        if self.shipped_qty < self.qty:
            return '미출하'
        last = self.shipments.aggregate(m=models.Max('shipped_at'))['m']
        return '정시' if timezone.localtime(last).date() <= self.due else '지연'

    def save(self, *args, **kwargs):
        if not self.line_no:
            last = SalesOrderLine.objects.filter(order_id=self.order_id).aggregate(m=models.Max('line_no'))['m']
            self.line_no = (last or 0) + 1
        super().save(*args, **kwargs)


class PurchaseOrder(models.Model):
    """발주(ISO 9001 8.4 외부 제공 프로세스): 공급자 주문 머리. 품목·수량·납기는 줄에, 입고는 줄을 가리키는 LOT이다. 상태는 계산한다."""
    number = models.CharField('발주 번호', max_length=30, unique=True, blank=True, help_text='비우면 PO-YYMMDD-001로 매긴다')
    supplier = models.ForeignKey(Partner, on_delete=models.PROTECT, related_name='purchase_orders',
                                 limit_choices_to=models.Q(is_supplier=True) | models.Q(is_outsource=True), verbose_name='공급자')
    ordered_on = models.DateField('발주일', default=timezone.localdate)
    buyer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                              related_name='+', verbose_name='구매 담당')
    cancelled_on = models.DateField('취소일', null=True, blank=True, help_text='넣으면 이 발주로 더 입고할 수 없다')
    note = models.TextField('비고', blank=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '발주'
        ordering = ['-ordered_on', '-pk']

    def __str__(self):
        return f'{self.number} {self.supplier}' if self.supplier_id else self.number

    @property
    def status(self):
        """취소 > 완료(모든 줄 입고 ≥ 발주) > 일부 입고 > 발주."""
        if self.cancelled_on:
            return '취소'
        got = [(ln.received_qty, ln.qty) for ln in self.lines.all()]
        if got and all(r >= q for r, q in got):
            return '완료'
        return '일부 입고' if any(r for r, _ in got) else '발주'

    def clean(self):
        # 새 발주만 본다: 거래가 중지돼도 이미 낸 발주의 정정·입고 기록은 막지 않는다
        if self.supplier_id and (self._state.adding or lot_changed(self, 'supplier_id')):
            if not (self.supplier.is_supplier or self.supplier.is_outsource):
                raise ValidationError({'supplier': '공급자·외주처로 표시된 거래처에만 발주할 수 있습니다.'})
            if self.supplier.status == Partner.SUSPENDED:
                raise ValidationError({'supplier': '거래 중지된 공급자입니다.'})

    def save(self, *args, **kwargs):
        self.clean()
        if not self.number:
            self.number = _daily_number(PurchaseOrder, 'PO')
        super().save(*args, **kwargs)


class PurchaseOrderLine(models.Model):
    """발주 품목 줄: 품목·수량·납기. 입고 LOT이 이 줄을 가리켜 입고 진도와 납기를 잰다."""
    order = models.ForeignKey(PurchaseOrder, on_delete=models.CASCADE, related_name='lines', verbose_name='발주')
    line_no = models.PositiveSmallIntegerField('줄 번호', blank=True, help_text='비우면 다음 번호')
    item = models.ForeignKey(Item, on_delete=models.PROTECT, related_name='purchase_lines', verbose_name='품목')
    qty = models.DecimalField('발주 수량', max_digits=12, decimal_places=3, validators=[MinValueValidator(Decimal('0.001'))])
    unit_price = models.DecimalField('단가', max_digits=14, decimal_places=2, null=True, blank=True)
    due_on = models.DateField('입고 납기')
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '발주 품목'
        ordering = ['order', 'line_no']
        constraints = [models.UniqueConstraint(fields=['order', 'line_no'], name='uniq_po_line')]

    def __str__(self):
        return f'{self.order.number}-{self.line_no} {self.item.code}'

    @classmethod
    def open_lines(cls):
        """입고를 다 못 받은 줄(취소 발주 제외). received = 입고 LOT 수량 합."""
        zero = models.Value(Decimal('0'), output_field=models.DecimalField(max_digits=12, decimal_places=3))
        return (cls.objects.filter(order__cancelled_on__isnull=True)
                .annotate(received=Coalesce(models.Sum('lots__qty'), zero)).filter(received__lt=models.F('qty')))

    @property
    def received_qty(self):
        return self.lots.aggregate(s=models.Sum('qty'))['s'] or Decimal('0')

    def save(self, *args, **kwargs):
        if not self.line_no:
            last = PurchaseOrderLine.objects.filter(order_id=self.order_id).aggregate(m=models.Max('line_no'))['m']
            self.line_no = (last or 0) + 1
        super().save(*args, **kwargs)


def extra_targets():
    """사용자 정의 칸을 붙일 수 있는 모델(MasterModel 하위)의 ContentType 조건."""
    names = [m._meta.model_name for m in apps.get_app_config('core').get_models()
             if issubclass(m, MasterModel) and not m.__name__.startswith('Historical')]
    return models.Q(app_label='core', model__in=names)


class FieldDef(models.Model):
    """관리 화면에서 기준정보에 더하는 칸. 값은 그 기록의 extra(JSON)에 키로 저장된다."""
    LOCKED_MSG = '저장된 칸의 키·대상은 바꿀 수 없습니다.'
    TEXT, NUMBER, DATE, BOOL, CHOICE, PARTNER, USER = 'text', 'number', 'date', 'bool', 'choice', 'partner', 'user'
    KIND_CHOICES = [(TEXT, '글'), (NUMBER, '수'), (DATE, '날짜'), (BOOL, '예·아니오'), (CHOICE, '선택'),
                    (PARTNER, '거래처'), (USER, '사용자')]

    target = models.ForeignKey(ContentType, on_delete=models.PROTECT, limit_choices_to=extra_targets, verbose_name='대상')
    key = models.CharField('키', max_length=40, validators=[RegexValidator(r'^[a-z][a-z0-9_]*$', '키는 영문 소문자로 시작하고 영문 소문자·숫자·_만 씁니다.')])
    label = models.CharField('이름', max_length=60)
    kind = models.CharField('종류', max_length=10, choices=KIND_CHOICES, default=TEXT)
    choices = models.JSONField('선택지', default=list, blank=True, help_text='종류가 "선택"일 때 ["국민", "신한"]처럼 적습니다.')
    required = models.BooleanField('필수', default=False)
    sort = models.PositiveIntegerField('순서', default=0)
    active = models.BooleanField('사용', default=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '사용자 정의 필드'
        ordering = ['target', 'sort', 'key']
        constraints = [models.UniqueConstraint(fields=['target', 'key'], name='uniq_fielddef_key')]

    def __str__(self):
        return self.label

    def clean(self):
        if not isinstance(self.choices, (list, type(None))) or any(not isinstance(c, str) for c in self.choices or []):
            raise ValidationError({'choices': '선택지는 글 목록으로 적습니다.'})
        self.choices = list(dict.fromkeys(c.strip() for c in self.choices or [] if c.strip()))  # 빈 값·중복 버림
        if self.pk:
            old = FieldDef.objects.filter(pk=self.pk).values('key', 'target_id').first()
            if old and (old['key'] != self.key or old['target_id'] != self.target_id):
                raise ValidationError(self.LOCKED_MSG)
        if self.kind == self.CHOICE and not (isinstance(self.choices, list) and self.choices):
            raise ValidationError({'choices': '종류가 "선택"이면 선택지를 입력하세요.'})


class ImportStorage(FileSystemStorage):
    """확정한 들여오기 원본 보관 폴더. 쓸 때마다 settings.IMPORT_DIR(QMS_IMPORT_DIR)을 읽는다.
    MEDIA_ROOT 밖: /media/ 주소로 닿지 않고, 대상 열람 권한을 확인하는 들여오기 기록 API로만 받는다."""

    @property
    def base_location(self):
        return settings.IMPORT_DIR

    @property
    def location(self):
        return os.path.abspath(self.base_location)


def import_storage():
    return ImportStorage()


class ImportLog(models.Model):
    """확정한 들여오기 한 번: 원본 파일 그대로, 누가·언제·무엇을·몇 건. 영구 보관한다(지우는 화면·명령이 없다)."""
    target = models.CharField('대상', max_length=100, editable=False)  # 모델 라벨(core.lot): 열람 권한·모듈 판단
    label = models.CharField('종류', max_length=100, editable=False)
    file = models.FileField('원본 파일', upload_to='%Y/%m/', storage=import_storage, editable=False)
    file_name = models.CharField('파일 이름', max_length=255, editable=False)
    count = models.PositiveIntegerField('건수', editable=False)
    profile = models.CharField('가져오기 설정', max_length=100, blank=True, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, editable=False,
                             related_name='+', verbose_name='올린 사람')
    created_at = models.DateTimeField('들여온 일시', auto_now_add=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '들여오기 기록'
        ordering = ['-created_at', '-pk']

    def __str__(self):
        return f'{self.label} {self.file_name}'

    @classmethod
    def keep(cls, model, label, uploaded, user, count, profile=''):
        """들여오기를 확정한 같은 트랜잭션 안에서 부른다: 기록을 못 남기면 들여온 것도 되돌린다."""
        uploaded.seek(0)
        log = cls(target=model._meta.label_lower, label=label, file_name=os.path.basename(uploaded.name)[:255], count=count,
                  profile=profile, user=user if user.is_authenticated else None)
        log.file.save(log.file_name, uploaded, save=False)
        log.save()
        return log

    def can_view(self, user):
        """대상 기록 열람 권한자(시스템 관리자 포함)만. 꺼진 모듈의 기록은 감춘다."""
        from .modules import active, module_of_model
        app, model = self.target.split('.')
        return user.has_perm(f'{app}.view_{model}') and active(module_of_model(self.target))


def attachment_storage():
    # MEDIA_ROOT 밖: /media/ 주소로 닿지 않고, 대상 기록 열람 권한을 확인하는 core.views.attachment_download로만 연다
    from django.core.files.storage import FileSystemStorage
    return FileSystemStorage(location=settings.DATA_DIR / 'attachments')


class Attachment(models.Model):
    """어느 업무 기록에나 붙이는 파일(사진·사양서·도면 등). 개인 기록에는 붙이지 않는다."""
    PRIVATE_MSG = '개인 기록에는 첨부할 수 없습니다.'
    KIND_CHOICES = [('photo', '사진'), ('spec', '사양서'), ('drawing', '도면'), ('manual', '매뉴얼'), ('purchase', '구매서류'),
                    ('report', '성적서'), ('warranty', '보증서'), ('cert', '인증서'), ('etc', '기타')]

    content_type = models.ForeignKey(ContentType, on_delete=models.PROTECT, verbose_name='대상 종류')
    object_id = models.PositiveBigIntegerField('대상 번호')
    target = GenericForeignKey('content_type', 'object_id')
    kind = models.CharField('구분', max_length=10, choices=KIND_CHOICES, default='etc')
    file = models.FileField('파일', upload_to='%Y/%m/', storage=attachment_storage)
    title = models.CharField('제목', max_length=200, blank=True)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                    editable=False, related_name='+', verbose_name='올린 사람')
    uploaded_at = models.DateTimeField('올린 일시', auto_now_add=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '첨부파일'
        ordering = ['-uploaded_at']
        indexes = [models.Index(fields=['content_type', 'object_id'])]

    def __str__(self):
        return self.title

    def clean(self):
        from qms.models import PRIVATE_APPS
        if self.content_type_id and self.content_type.app_label in PRIVATE_APPS:
            raise ValidationError(self.PRIVATE_MSG)

    def save(self, *args, **kwargs):
        if not self.title and self.file:
            self.title = os.path.basename(self.file.name)[:200]
        super().save(*args, **kwargs)


@receiver(post_delete, sender=Attachment)
def _delete_attachment_file(sender, instance, **kwargs):
    transaction.on_commit(lambda: instance.file.delete(save=False))


def _module_choices():
    from core.modules import choices
    return choices()


class ModuleSwitch(models.Model):
    """모듈 켜기/끄기(core/modules.py). 행이 없으면 켜짐. 시스템 관리자만 바꾼다(core/admin.py). 기본 플랫폼은 대상이 아니다."""
    key = models.CharField('모듈', max_length=30, unique=True, choices=_module_choices)
    enabled = models.BooleanField('켜짐', default=True)
    changed_by = models.ForeignKey(settings.AUTH_USER_MODEL, models.PROTECT, null=True, blank=True, editable=False,
                                   related_name='+', verbose_name='변경자')
    changed_at = models.DateTimeField('변경 시각', auto_now=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '모듈 설정'
        ordering = ['key']

    def __str__(self):
        return f"{self.get_key_display()} — {'켜짐' if self.enabled else '꺼짐'}"

    def clean(self):
        from core.modules import MODULES, active_set, open_records
        if self.key not in MODULES:
            raise ValidationError({'key': '끌 수 있는 모듈이 아닙니다. 기본 플랫폼은 끌 수 없습니다.'})
        on = active_set() - {self.key} | ({self.key} if self.enabled else set())
        if self.enabled:
            missing = [MODULES[k].name for k in MODULES[self.key].requires if k not in on]
            if missing:
                raise ValidationError(f"먼저 켜야 하는 모듈: {', '.join(missing)}")
        else:
            users = [m.name for k, m in MODULES.items() if self.key in m.requires and k in on]
            if users:
                raise ValidationError(f"이 모듈을 쓰는 켜진 모듈이 있어 끌 수 없습니다: {', '.join(users)}")
            if self.key in active_set() and (rows := open_records(self.key)):
                shown = ', '.join(str(r) for r in rows[:20]) + (f' 외 {len(rows) - 20}건' if len(rows) > 20 else '')
                raise ValidationError(f'열린 기록을 먼저 닫아야 끌 수 있습니다: {shown}')

    def save(self, *args, **kwargs):
        self.full_clean()  # 관리 화면 밖(셸·관리 명령)에서도 requires를 지킨다
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        # 행을 지우면 켜진 것이 되므로 켜기 규칙을 그대로 검사한다
        self.enabled = True
        self.clean()
        return super().delete(*args, **kwargs)


class ListColumns(models.Model):
    """목록 열 설정: 사용자마다 기록 종류별로 보고 싶은 열과 순서. 업무 기록이 아니라 화면 설정이라 변경 이력은 두지 않는다."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='list_columns', verbose_name='사용자')
    label = models.CharField('기록 종류', max_length=60)
    columns = models.JSONField('열', default=list)

    class Meta:
        verbose_name = verbose_name_plural = '목록 열 설정'
        constraints = [models.UniqueConstraint(fields=['user', 'label'], name='uniq_list_columns')]
