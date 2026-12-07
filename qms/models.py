import calendar
import copy
import datetime
import re
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.contrib.auth.base_user import AbstractBaseUser
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils import timezone
from simple_history.models import HistoricalRecords

from core.numbering import next_revision
from core.models import Approvable, Item, Lot, Nonconformance, save_numbered, validate_photo

from . import msa


PRIVATE_APPS = ['personal', 'auth', 'admin', 'sessions', 'contenttypes']  # 증적·엑셀 양식으로 내보내지 않는 앱


# ---------- 검사 ----------

def _num_text(d):
    return '' if d is None else format(d.normalize(), 'f')


def _doc_tail(obj, logs):
    """승인 문서(검사기준서·관리계획서)의 개정 이력과 서명란."""
    def who(u):
        return (u.get_full_name() or u.username) if u else ''

    def day(dt):
        return timezone.localtime(dt).strftime('%Y-%m-%d') if dt else ''

    first = obj.history.order_by('history_date', 'history_id').first()
    logs = logs.select_related('requested_by', 'approved_by')
    return {
        'revisions': [{'label': g.label, 'changes': g.changes, 'reason': g.reason, 'requested_by': who(g.requested_by),
                       'approved_by': who(g.approved_by), 'approved_at': day(g.approved_at)} for g in logs],
        'signoff': {'written_by': who(first and first.history_user), 'written_at': day(first and first.history_date),
                    'approved_by': who(obj.approved_by), 'approved_at': day(obj.approved_at)},
    }


class InspectionSpec(Approvable):
    INCOMING, PROCESS, OUTGOING = 'INCOMING', 'PROCESS', 'OUTGOING'
    TYPES = [(INCOMING, '수입검사'), (PROCESS, '공정검사'), (OUTGOING, '출하검사')]
    # BOM 단계별 기본 검사: 사 오는 부품·원자재=수입, 만드는 반제품=공정, 완제품=출하. 다른 구분은 기준서를 따로 만들 때만 붙는다.
    BY_ITEM_TYPE = {Item.RAW: INCOMING, Item.SEMI: PROCESS, Item.FINISHED: OUTGOING}

    item = models.ForeignKey(Item, on_delete=models.PROTECT, verbose_name='품목')
    inspection_type = models.CharField('검사 구분', max_length=10, choices=TYPES)
    revision = models.PositiveIntegerField('개정번호', default=1)
    sampling = models.CharField('샘플링', max_length=200, blank=True, help_text='예: AQL 0.65 일반검사수준 II, n=5')
    note = models.TextField('비고', blank=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '검사기준서'
        constraints = [models.UniqueConstraint(fields=['item', 'inspection_type', 'revision'], name='uniq_spec_rev')]

    def __str__(self):
        return f'{self.item.code} {self.get_inspection_type_display()} Rev.{self.revision}'

    @classmethod
    def types_for(cls, item):
        """품목에 걸리는 검사 구분: 품목 구분의 기본 검사 + 그 품목에 기준서가 있는 구분."""
        return ({cls.BY_ITEM_TYPE[item.item_type]} if item.item_type in cls.BY_ITEM_TYPE else set()) | set(
            cls.objects.filter(item=item).values_list('inspection_type', flat=True))

    @classmethod
    def current(cls, item, inspection_type):
        """승인된 최신 개정. 검사는 이 기준에 고정된다."""
        return (cls.objects.filter(item=item, inspection_type=inspection_type, approved_at__isnull=False)
                .order_by('-revision').first())

    def document(self):
        """검사기준서 문서 구조. 값은 모두 JSON 글이다(React 인쇄·PDF와 엑셀이 함께 쓴다)."""
        from .rules import spec_logs  # rules가 models를 가져오므로 안에서 불러온다

        num = _num_text
        rows = [[c.name, num(c.lsl), num(c.usl), c.unit, c.special, c.gauge_kind, str(c.plan_line or '')]
                for c in self.characteristics.select_related('plan_line').order_by('pk')]
        return {
            'title': str(self), 'number': None, 'revision': f'Rev.{self.revision}', 'draft': self.approved_by_id is None,
            'head': [['품번', self.item.code], ['품명', self.item.name], ['검사 구분', self.get_inspection_type_display()],
                     ['개정', f'Rev.{self.revision}'], ['샘플링', self.sampling], ['비고', self.note]],
            'tables': [{'title': '검사항목', 'columns': ['항목명', '하한', '상한', '단위', '특별특성', '계측기 종류', '관리계획서 항목'], 'rows': rows}],
            **_doc_tail(self, spec_logs(self, confirmed_only=True)),
        }


SPECIAL = [('', '-'), ('CC', 'CC(핵심·안전)'), ('SC', 'SC(중요)')]


def check_limits(obj):
    """하한이 상한보다 크면 거부한다. 엑셀 붙여넣기로 열이 뒤바뀌는 실수를 막는다."""
    if obj.lsl is not None and obj.usl is not None and obj.lsl > obj.usl:
        raise ValidationError({'usl': '하한이 상한보다 클 수 없습니다.'})


class Characteristic(models.Model):
    spec = models.ForeignKey(InspectionSpec, on_delete=models.CASCADE, related_name='characteristics', verbose_name='검사기준')
    name = models.CharField('검사항목', max_length=100)
    lsl = models.DecimalField('하한(LSL)', max_digits=14, decimal_places=5, null=True, blank=True)
    usl = models.DecimalField('상한(USL)', max_digits=14, decimal_places=5, null=True, blank=True)
    unit = models.CharField('단위', max_length=20, blank=True)
    special = models.CharField('특별특성', max_length=2, choices=SPECIAL, blank=True,
                               help_text='CC·SC는 SPC 경보 시 부적합이 자동 등록된다')
    plan_line = models.ForeignKey('ControlPlanLine', on_delete=models.SET_NULL, null=True, blank=True,
                                  related_name='characteristics', verbose_name='관리계획서 항목')
    gauge_kind = models.CharField('계측기 종류', max_length=50, blank=True,
                                  help_text='검사 입력 때 종류·이름에 이 말이 들어간 교정 기한 안의 계측기를 자동으로 고른다. '
                                            '비우면 관리계획서 측정방법을 쓴다')
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '검사항목'

    def __str__(self):
        return f'{self.spec} / {self.name}'

    @property
    def is_variable(self):
        """규격이 있으면 계량형, 없으면 OK/NG 계수형."""
        return self.lsl is not None or self.usl is not None

    def spec_text(self):
        """규격 글: '9.9 ~ 10.1 mm', '- ~ 10.1 mm', 계수형은 'OK/NG'."""
        if not self.is_variable:
            return 'OK/NG'
        n = lambda d: '-' if d is None else format(d.normalize(), 'f')
        return f'{n(self.lsl)} ~ {n(self.usl)} {self.unit}'.strip()

    def clean(self):
        check_limits(self)

    def save(self, *args, **kwargs):
        if self.spec.is_approved and not getattr(self, '_edit_unlocked', False):  # 부모 수정 승인 1회분(BaseAdmin.save_formset)
            raise ValidationError('승인된 검사기준의 항목은 수정할 수 없습니다. 새 개정을 만드세요.')
        super().save(*args, **kwargs)

    def spc_series(self, limit=30):
        """판정된 측정값을 검사(부분군)별로 시간순으로 묶는다. 같은 품번·검사구분·항목명이면 기준 개정이 달라도 같은 특성."""
        ms = Measurement.objects.filter(
            characteristic__spec__item=self.spec.item_id, characteristic__spec__inspection_type=self.spec.inspection_type,
            characteristic__name=self.name, value__isnull=False, inspection__result__in=['PASS', 'FAIL'])
        # shortcut: 최근 limit개 부분군만 읽는다, 장기 추세가 필요하면 기간 선택을 추가
        ids = list(Inspection.objects.filter(pk__in=ms.values('inspection_id')).order_by('-inspected_at', '-pk')
                   .values_list('pk', flat=True)[:limit])
        groups = {}
        for m in ms.filter(inspection_id__in=ids).select_related('inspection__lot').order_by(
                '-inspection__inspected_at', '-inspection_id', 'pk'):
            groups.setdefault(m.inspection, []).append(m.value)
        groups = list(reversed(groups.items()))
        # 부분군 크기가 섞이면 관리도를 못 그려 경보가 꺼진다 → 최근 부분군과 같은 크기만 쓴다
        return [g for g in groups if len(g[1]) == len(groups[-1][1])] if groups else groups


class Inspection(models.Model):
    PASS, FAIL = 'PASS', 'FAIL'

    lot = models.ForeignKey(Lot, on_delete=models.PROTECT, related_name='inspections', verbose_name='LOT')
    spec = models.ForeignKey(InspectionSpec, on_delete=models.PROTECT, verbose_name='검사기준(당시 개정)')
    inspected_at = models.DateTimeField('검사 일시', default=timezone.now)
    inspector = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                                  verbose_name='검사자')
    result = models.CharField('판정', max_length=4, choices=[(PASS, '합격'), (FAIL, '불합격')], blank=True)
    nonconformance = models.OneToOneField(Nonconformance, on_delete=models.PROTECT, null=True, blank=True,
                                          related_name='inspection', verbose_name='부적합')
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '검사'

    def __str__(self):
        return f'{self.lot} {self.spec}'

    def document(self):
        """검사 성적서 문서 구조. 키는 InspectionSpec.document()와 같다. 검사 기록에는 개정 이력이 없어 revisions는 None이다."""
        lot, item = self.lot, self.lot.item
        rows = []
        for m in self.measurements.select_related('characteristic', 'gauge').order_by('pk'):
            c = m.characteristic
            got = (format(m.value.normalize(), 'f') if m.value is not None else '-') if c.is_variable else {True: 'OK', False: 'NG'}.get(m.ok, '-')
            rows.append([c.name, c.spec_text(), got, m.gauge.number if m.gauge else '', '합격' if m.passed else '불합격'])
        u = self.inspector
        who = (u.get_full_name() or u.username) if u else ''  # 검사기준서·목록 API와 같은 이름 표기
        return {
            'title': f'{self.spec.get_inspection_type_display()} 성적서', 'number': None, 'revision': f'Rev.{self.spec.revision}',
            'draft': self.result == '',
            'head': [['LOT', str(lot)], ['품번', item.code], ['품명', item.name], ['공급자', lot.supplier or '-'],
                     ['수량', format(lot.qty.normalize(), 'f')], ['검사기준', str(self.spec)], ['샘플링', self.spec.sampling],
                     ['검사자', who or '-'],
                     ['검사 일시', timezone.localtime(self.inspected_at).strftime('%Y-%m-%d %H:%M')],
                     ['판정', self.get_result_display() or '미판정'], ['부적합', self.nonconformance.number if self.nonconformance else '']],
            'tables': [{'title': '측정 결과', 'columns': ['검사항목', '규격', '측정값', '계측기', '판정'], 'rows': rows}],
            'revisions': None,
            'signoff': {'written_by': who, 'written_at': timezone.localtime(self.inspected_at).strftime('%Y-%m-%d'),
                        'approved_by': '', 'approved_at': ''},
        }

    def print_table(self):
        """옛 인쇄 화면 = 검사 성적서. document()에서 만든다: 머리 정보 다음에 항목별 규격·측정값·판정."""
        d = self.document()
        head = dict(d['head'])
        rows = [[k, v, ''] for k, v in d['head'] if k not in ('판정', '부적합')]
        rows += [[n, f'{spec} → {got}' + (f' ({gauge})' if gauge else ''), res] for n, spec, got, gauge, res in d['tables'][0]['rows']]
        rows.append(['판정', head['판정'], head['부적합']])
        return d['title'], ['항목', '내용', '비고·판정'], rows

    def clean(self):
        if self.spec_id and not self.spec.is_approved:
            raise ValidationError('승인되지 않은 검사기준으로는 검사할 수 없습니다.')
        if self.spec_id and self.lot_id and self.spec.item_id != self.lot.item_id:
            raise ValidationError('검사기준의 품번과 LOT의 품번이 다릅니다.')
        if self._state.adding and self.spec_id and self.lot_id:
            current = InspectionSpec.current(self.lot.item, self.spec.inspection_type)
            if current != self.spec:
                raise ValidationError(f'{self.spec}은(는) 최신 승인본이 아닙니다. 승인된 최신 개정({current})으로 검사하세요.')
            # 재검사는 처분 전 부적합(재작업·수리 대기)이 있을 때만. 처분은 재검사 합격 뒤에 입력한다 (Nonconformance.clean)
            # shortcut: 두 판정이 동시에 들어오면 둘 다 통과할 수 있다(확인 후 저장), 여러 단말 동시 판정이 생기면 잠금 추가
            done = Inspection.objects.filter(lot_id=self.lot_id, spec__inspection_type=self.spec.inspection_type).exclude(result='')
            if done.exists() and not self.lot.nonconformances.filter(closed_at__isnull=True).exists():
                raise ValidationError(f'{self.lot}은(는) 이미 {self.spec.get_inspection_type_display()}를 했습니다. '
                                      '재검사는 처분 전인 부적합이 있을 때(재작업·수리 후)만 할 수 있습니다.')

    def save(self, *args, **kwargs):
        if self.pk and Inspection.objects.filter(pk=self.pk).exclude(result='').exists() and not getattr(self, '_finalizing', False):
            raise ValidationError('판정된 검사는 수정할 수 없습니다.')
        self.clean()
        super().save(*args, **kwargs)

    @transaction.atomic
    def finalize(self):
        """측정값으로 판정한다. 불합격이면 부적합을 만들고, 그 부적합이 계보 전체를 보류한다."""
        if self.result:
            return
        quals = Qualification.objects.filter(inspection_type=self.spec.inspection_type)
        # 자격 기록이 하나라도 등록된 검사구분부터 강제한다 (새 회사에서 점진 도입)
        if quals.exists() and not quals.filter(user_id=self.inspector_id, valid_until__gte=timezone.localdate()).exists():
            raise ValidationError(f'{self.inspector or "검사자 미지정"}: {self.spec.get_inspection_type_display()} 판정 자격이 없습니다.')
        ms = list(self.measurements.select_related('characteristic'))
        missing = set(self.spec.characteristics.values_list('name', flat=True)) - {m.characteristic.name for m in ms}
        if missing:
            raise ValidationError(f'측정값이 없는 항목: {", ".join(sorted(missing))}')
        failed = sorted({m.characteristic.name for m in ms if not m.passed})
        self.result = self.FAIL if failed else self.PASS
        if failed:
            self.nonconformance = Nonconformance.objects.create(
                lot=self.lot, detected_at=self.inspected_at,
                origin='INCOMING' if self.spec.inspection_type == 'INCOMING' else 'PROCESS',  # 출하검사도 사내 공정
                description=f'{self.spec} 불합격: {", ".join(failed)}')
        self._finalizing = True
        self.save()
        if self.result == self.PASS:
            self._special_spc_check()

    def _special_spc_check(self):
        """합격이어도 특별특성(CC·SC)의 SPC 경보가 이 검사에서 났으면 부적합을 등록한다 (→ 계보 보류)."""
        from . import spc
        for c in self.spec.characteristics.exclude(special=''):
            if not c.is_variable:
                continue
            try:
                last = spc.control_chart(c.spc_series(), c.lsl, c.usl)['points'][-1]
            except ValueError:
                continue  # 점이 부족하면 아직 관리도를 그릴 수 없다
            if last['label'] == self and last['alarms']:
                self.nonconformance = Nonconformance.objects.create(
                    lot=self.lot, detected_at=self.inspected_at, defect_type='SPC 경보', origin='PROCESS',
                    description=f'특별특성 {c.name}({c.special}) SPC 경보: {", ".join(last["alarms"])} (검사 {self.pk})')
                self.save()
                return


class Measurement(models.Model):
    inspection = models.ForeignKey(Inspection, on_delete=models.CASCADE, related_name='measurements', verbose_name='검사')
    characteristic = models.ForeignKey(Characteristic, on_delete=models.PROTECT, related_name='measurements',
                                       verbose_name='검사항목')
    value = models.DecimalField('측정값', max_digits=14, decimal_places=5, null=True, blank=True)
    ok = models.BooleanField('OK(계수형)', null=True, blank=True)
    gauge = models.ForeignKey('Gauge', on_delete=models.PROTECT, null=True, blank=True, verbose_name='계측기')
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '측정값'

    def __str__(self):
        shown = f'{self.value.normalize():f}' if self.value is not None else {True: '합격', False: '불합격'}.get(self.ok, '')
        return f'{self.characteristic.name} = {shown}'

    @property
    def passed(self):
        c = self.characteristic
        if not c.is_variable:
            return self.ok is True
        return (self.value is not None and (c.lsl is None or self.value >= c.lsl)
                and (c.usl is None or self.value <= c.usl))

    def clean(self):
        if self.characteristic.spec_id != self.inspection.spec_id:
            raise ValidationError('검사기준에 없는 검사항목입니다.')
        if self.inspection.result:
            raise ValidationError('판정된 검사의 측정값은 수정할 수 없습니다.')
        g = self.gauge
        if g and not g.usable_on(timezone.localtime(self.inspection.inspected_at).date()):
            raise ValidationError(f'계측기 {g.number}은(는) 교정 기한({g.next_due})이 지났거나 사용 중지되어 측정에 쓸 수 없습니다.')
        if g and g.fits(self.characteristic) is False:  # 범위를 등록하지 않은 계측기는 막지 않는다(점진 도입)
            c = self.characteristic
            raise ValidationError(f'계측기 {g.number}({g.ranges_text()})로는 {c.name} 규격({c.spec_text()})을 잴 수 없습니다.')

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)


CAL_TYPES = [('EXTERNAL', '사외 교정'), ('INTERNAL', '사내 교정')]


def add_months(day, months):
    """달을 더한다. 없는 날(1/31 + 1개월)은 그 달 말일로."""
    y, m = divmod(day.month - 1 + months, 12)
    y, m = day.year + y, m + 1
    return day.replace(year=y, month=m, day=min(day.day, calendar.monthrange(y, m)[1]))


def days_to_months(days):
    """옛 교정 주기(일) → 개월 (qms 0016 마이그레이션). 365 → 12, 180 → 6, 30 → 1."""
    return max(1, round(days * 12 / 365))


# 계측기 측정 범위의 단위 드롭다운(계측기에서 많이 쓰는 것). 검사항목 단위와 기본 단위가 같으면 SI 접두어(μ·m·k·M 등)로 환산해 맞춰 본다.
GAUGE_UNITS = ['mm', 'cm', 'm', 'μm', 'inch', '°', 'g', 'kg', 'N', 'N·m', 'kgf·cm', 'kgf', 'V', 'mV', 'A', 'mA', 'Ω', 'kΩ', 'MΩ',
               'Hz', '℃', '%', 'bar', 'kPa', 'MPa', 'psi', 'rpm', 's', 'ms', 'HRC', 'HV', 'μm Ra']
GAUGE_RANGE_COLUMNS = (('param', '측정 항목'), ('min', '하한'), ('max', '상한'), ('unit', '단위', GAUGE_UNITS), ('resolution', '분해능'))
USE_PLACES = [('INCOMING', '수입검사'), ('PROCESS', '공정검사'), ('OUTGOING', '출하검사'), ('TESTRUN', '시운전'), ('LINE', '조립 라인'),
              ('LAB', '연구·시험')]


def unit_key(unit):
    """단위 비교용 글자: 공백·대소문자·µ/μ 차이를 없앤다."""
    return re.sub(r'\s', '', unit or '').lower().replace('µ', 'μ')


SI_PREFIX = {'n': Decimal('1e-9'), 'μ': Decimal('1e-6'), 'u': Decimal('1e-6'), 'm': Decimal('1e-3'), 'c': Decimal('1e-2'),
             'k': Decimal('1e3'), 'K': Decimal('1e3'), 'M': Decimal('1e6'), 'G': Decimal('1e9')}


def unit_factor(src, dst):
    """src 단위의 값에 곱하면 dst 단위가 되는 배수. 같은 단위면 1, 바꿀 수 없으면 None.
    접두어 뒤 기본 단위는 대소문자까지 같아야 환산한다(mΩ·MΩ 구분). 그 밖에는 unit_key가 같으면 같은 단위로 본다."""
    a, b = (re.sub(r'\s', '', u or '').replace('µ', 'μ') for u in (src, dst))
    if a == b:
        return Decimal(1)

    def split(u):
        return (u[1:], SI_PREFIX[u[0]]) if len(u) > 1 and u[0] in SI_PREFIX else (u, Decimal(1))
    (base_a, fa), (base_b, fb) = split(a), split(b)
    if base_a == base_b:
        return fa / fb
    return Decimal(1) if unit_key(a) == unit_key(b) else None


class Gauge(models.Model):
    """계측기 대장 (IATF 7.1.5). 측정값에 계측기를 적으면 교정 기한을 검사한다."""
    number = models.CharField('관리번호', max_length=50, unique=True)
    name = models.CharField('계측기명', max_length=100, help_text='예: 마이크로미터, 디지털 멀티미터 (측정 범위는 「측정 범위」 표에 적는다)')
    interval_months = models.PositiveIntegerField('교정 주기(개월)', default=12)
    # shortcut: 옛 교정 주기(일) 칸은 쓰지 않지만 지우지 않았다(칸 삭제는 사용자 승인 대상). 승인 후 RemoveField.
    interval_days = models.PositiveIntegerField('옛 교정 주기(일)', default=365, editable=False)
    last_calibrated = models.DateField('최근 교정일')
    certificate = models.FileField('교정 성적서', upload_to='gauges/%Y/', blank=True)
    active = models.BooleanField('사용', default=True)
    # 상세 정보 (모두 선택)
    kind = models.CharField('종류', max_length=50, blank=True, help_text='예: 외측 마이크로미터, 버니어캘리퍼스, 3차원 측정기')
    maker = models.CharField('제조사', max_length=100, blank=True)
    model_no = models.CharField('모델', max_length=100, blank=True)
    serial_no = models.CharField('시리얼 번호', max_length=100, blank=True)
    # shortcut: 옛 측정 범위 글·숫자 칸은 ranges로 합쳤지만 지우지 않았다(칸 삭제는 사용자 승인 대상). ranges가 비면 옛 값을 읽는다. 승인 후 RemoveField.
    measuring_range = models.CharField('측정 범위(요약)', max_length=200, blank=True, editable=False)  # ranges의 한 줄 요약: 목록·검색용
    resolution = models.CharField('분해능', max_length=50, blank=True, help_text='예: 0.001mm')
    range_min = models.DecimalField('옛 측정 범위 하한', max_digits=12, decimal_places=4, null=True, blank=True, editable=False)
    range_max = models.DecimalField('옛 측정 범위 상한', max_digits=12, decimal_places=4, null=True, blank=True, editable=False)
    ranges = models.JSONField('측정 범위', default=list, blank=True,
                              help_text='측정 항목마다 한 줄. 멀티미터는 DC 전압·AC 전압·저항·전류를 각각 한 줄로 적는다. 측정 입력에서 규격을 덮는 계측기만 고를 수 있다')
    registered_on = models.DateField('등록일', null=True, blank=True)
    use_place = models.CharField('사용 장소', max_length=10, choices=USE_PLACES, blank=True)
    asset_code = models.CharField('자산 코드', max_length=50, blank=True)
    note = models.TextField('비고', blank=True)
    department = models.ForeignKey('core.Department', on_delete=models.PROTECT, null=True, blank=True, related_name='+',
                                   verbose_name='관리 부서')
    location = models.CharField('보관 위치', max_length=100, blank=True)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                              verbose_name='담당자')
    cal_type = models.CharField('교정 구분', max_length=10, choices=CAL_TYPES, default='EXTERNAL')
    cal_agency = models.CharField('교정 기관', max_length=100, blank=True, help_text='사외 교정이면 기관 이름')
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '계측기'

    def __str__(self):
        return f'{self.number} {self.name}'

    @property
    def next_due(self):
        return add_months(self.last_calibrated, self.interval_months)

    def usable_on(self, day):
        return self.active and day <= self.next_due

    @classmethod
    def clean_ranges(cls, rows):
        """측정 범위 줄 목록을 검사해 고른 모양으로 돌려준다. 빈 줄은 버린다."""
        if rows in (None, ''):
            return []
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise ValidationError({'ranges': '측정 범위 형식이 올바르지 않습니다.'})
        out = []
        for i, r in enumerate(rows, 1):
            row = {k: str(r.get(k) or '').strip()[:50] for k, *_ in GAUGE_RANGE_COLUMNS}
            if not any(row.values()):
                continue
            try:
                lo, hi = Decimal(row['min']), Decimal(row['max'])
                if not (lo.is_finite() and hi.is_finite()):
                    raise InvalidOperation
            except InvalidOperation:
                raise ValidationError({'ranges': f'{i}번째 측정 범위의 하한·상한을 숫자로 입력하세요.'})
            if lo > hi:
                raise ValidationError({'ranges': f'{i}번째 측정 범위의 하한이 상한보다 큽니다.'})
            if row['unit'] not in GAUGE_UNITS:
                raise ValidationError({'ranges': f'{i}번째 측정 범위의 단위를 목록에서 고르세요.'})
            out.append({**row, 'min': f'{lo.normalize():f}', 'max': f'{hi.normalize():f}'})
        return out

    def clean(self):
        super().clean()
        self.ranges = self.clean_ranges(self.ranges)

    def save(self, *args, **kwargs):
        if self.ranges:  # full_clean 없이 저장하는 길(셸·관리 명령)도 같은 요약을 남긴다
            self.measuring_range = self.ranges_text()
        super().save(*args, **kwargs)

    def range_rows(self):
        """측정 범위 [(하한, 상한, 단위, 측정 항목)]. ranges가 비면 옛 숫자 칸·표기('0-25mm')를 읽는다. 모르면 빈 목록."""
        out = []
        for r in self.ranges or []:
            try:
                out.append((Decimal(str(r['min'])), Decimal(str(r['max'])), str(r.get('unit') or ''), str(r.get('param') or '')))
            except (KeyError, InvalidOperation):
                continue
        if out:
            return out
        m = re.match(r'\s*(\d+(?:\.\d+)?)\s*[-~]\s*(\d+(?:\.\d+)?)\s*(\S*)', self.measuring_range or '')
        if self.range_min is not None and self.range_max is not None:
            return [(self.range_min, self.range_max, m[3] if m else '', '')]
        return [(Decimal(m[1]), Decimal(m[2]), m[3], '')] if m else []

    def ranges_text(self):
        """'길이 0~25 mm / DC 전압 0~1000 V'처럼 한 줄로."""
        return ' / '.join(f'{p} {lo.normalize():f}~{hi.normalize():f} {u}'.replace('  ', ' ').strip() for lo, hi, u, p in self.range_rows())

    def covering(self, char):
        """검사항목 규격(LSL~USL)을 덮는 측정 범위들의 폭(검사항목 단위). 범위는 검사항목 단위로 환산해 보고, 환산할 수 없는 단위의 범위는 건너뛴다.
        범위를 모르거나 규격 한계가 없으면 None."""
        limits = [v for v in (char.lsl, char.usl) if v is not None]
        rows = self.range_rows()
        if not rows or not limits:
            return None
        out = []
        for lo, hi, unit, _ in rows:
            f = unit_factor(unit, char.unit) if unit and char.unit else Decimal(1)
            if f is not None and all(lo * f <= v <= hi * f for v in limits):
                out.append((hi - lo) * f)
        return out

    def fits(self, char):
        """이 계측기로 검사항목을 잴 수 있나. 잴 수 있으면 True, 범위가 못 덮으면 False, 범위를 등록하지 않았으면 None."""
        widths = self.covering(char)
        return None if widths is None else bool(widths)


class GaugeCalibration(models.Model):
    """교정 이력. 합격이면 계측기의 최근 교정일을 앞으로 옮기고, 불합격이면 계측기를 사용 중지한다(측정 거부)."""
    RESULTS = [('PASS', '합격'), ('FAIL', '불합격')]

    gauge = models.ForeignKey(Gauge, on_delete=models.PROTECT, related_name='calibrations', verbose_name='계측기')
    calibrated_on = models.DateField('교정일')
    cal_type = models.CharField('교정 구분', max_length=10, choices=CAL_TYPES, default='EXTERNAL')
    agency = models.CharField('교정 기관', max_length=100, blank=True)
    result = models.CharField('결과', max_length=4, choices=RESULTS, default='PASS')
    cert_no = models.CharField('성적서 번호', max_length=100, blank=True)
    certificate = models.FileField('교정 성적서', upload_to='gauges/%Y/', blank=True)
    note = models.TextField('비고', blank=True, help_text='불합격이면 지난 측정 결과 영향 검토 내용')
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '계측기 교정 이력'

    def __str__(self):
        return f'{self.gauge.number} {self.calibrated_on} {self.get_result_display()}'

    def clean(self):
        if self.calibrated_on and self.calibrated_on > timezone.localdate():
            raise ValidationError({'calibrated_on': '교정일은 오늘 이후일 수 없습니다.'})

    def save(self, *args, **kwargs):
        with transaction.atomic():
            super().save(*args, **kwargs)
            g = Gauge.objects.select_for_update().get(pk=self.gauge_id)
            if self.result == 'FAIL':
                g.active = False
            elif self.calibrated_on > g.last_calibrated:
                g.last_calibrated = self.calibrated_on
            else:
                return
            g.save()


class MsaStudy(models.Model):
    """측정시스템 분석 (IATF 7.1.5.1.1). GR&R은 원자료 파일을 올리면 평균·범위법으로 %GRR·ndc를 계산하고 판정은 숫자로 정한다."""
    GRR, BIAS, LINEARITY, STABILITY, ATTRIBUTE = 'GRR', 'BIAS', 'LINEARITY', 'STABILITY', 'ATTRIBUTE'
    KINDS = [(GRR, 'GR&R(반복성·재현성)'), (BIAS, '편의'), (LINEARITY, '선형성'), (STABILITY, '안정성'), (ATTRIBUTE, '계수형')]
    ACCEPT, CONDITIONAL, REJECT = 'ACCEPT', 'CONDITIONAL', 'REJECT'
    RESULTS = [(ACCEPT, '적합'), (CONDITIONAL, '조건부'), (REJECT, '부적합')]

    gauge = models.ForeignKey(Gauge, on_delete=models.PROTECT, related_name='msa_studies', verbose_name='계측기')
    characteristic = models.ForeignKey(Characteristic, on_delete=models.PROTECT, null=True, blank=True, related_name='+',
                                       verbose_name='검사 특성', help_text='공차(상·하한)가 있으면 공차 대비 %GRR도 계산한다')
    kind = models.CharField('분석 종류', max_length=10, choices=KINDS, default=GRR)
    performed_on = models.DateField('분석일')
    data = models.FileField('원자료', upload_to='msa/%Y/', blank=True, help_text=msa.GUIDE)
    grr_percent = models.DecimalField('%GRR', max_digits=6, decimal_places=2, null=True, blank=True,
                                      help_text='GR&R: 원자료를 올리면 계산한다. 다른 프로그램 결과면 직접 입력')
    ndc = models.PositiveIntegerField('구별 범주 수(ndc)', null=True, blank=True)
    result = models.CharField('판정', max_length=12, choices=RESULTS, blank=True,
                              help_text='GR&R은 %GRR 10 이하 적합, 30 이하 조건부, 그 밖·ndc 5 미만 부적합으로 자동 판정')
    summary = models.TextField('계산 내역', blank=True, editable=False)
    note = models.TextField('비고', blank=True, help_text='조건부·부적합이면 개선 조치')
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '측정시스템 분석(MSA)'

    def __str__(self):
        return f'{self.gauge.number} {self.get_kind_display()} {self.performed_on}'

    def clean(self):
        if self.performed_on and self.performed_on > timezone.localdate():
            raise ValidationError({'performed_on': '분석일은 오늘 이후일 수 없습니다.'})
        if self.kind != self.GRR:
            if not self.result:
                raise ValidationError({'result': '판정을 고르세요.'})
            return
        if self.data and not self.data._committed:  # 새로 올린 원자료만 계산(저장된 파일은 다시 계산하지 않는다)
            try:
                r = msa.from_file(self.data.file)
            except ValidationError as e:
                raise ValidationError({'data': e.messages})
            ch = self.characteristic
            tol = ch.usl - ch.lsl if ch and ch.usl is not None and ch.lsl is not None else None
            self.grr_percent, self.ndc, self.summary = Decimal(str(r['grr_percent'])), r['ndc'], msa.summary(r, tol)
        if self.grr_percent is None or self.ndc is None:
            raise ValidationError({'grr_percent': 'GR&R은 원자료 파일을 올리거나 %GRR·ndc를 입력하세요.'})
        self.result = msa.judge(self.grr_percent, self.ndc)


class Qualification(models.Model):
    """검사원 자격 (IATF 7.2). 검사구분에 자격 기록이 생기면 그때부터 자격자만 판정할 수 있다."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='qualifications',
                             verbose_name='검사원')
    inspection_type = models.CharField('검사 구분', max_length=10, choices=InspectionSpec.TYPES)
    valid_until = models.DateField('유효기한')
    basis = models.CharField('근거', max_length=200, help_text='예: 2026-10 수입검사 교육 이수, 실기 평가 합격')
    record = models.FileField('교육 기록', upload_to='training/%Y/', blank=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '검사원 자격'

    def __str__(self):
        return f'{self.user} {self.get_inspection_type_display()} ~{self.valid_until}'


# ---------- 관리계획서 · 4M 변경 ----------

class ControlPlan(Approvable):
    STAGES = [('PROTO', '시작품'), ('PRELAUNCH', '양산 전'), ('PRODUCTION', '양산')]

    item = models.ForeignKey(Item, on_delete=models.PROTECT, verbose_name='품목')
    stage = models.CharField('단계', max_length=10, choices=STAGES, default='PRODUCTION')
    revision = models.PositiveIntegerField('개정번호', default=1)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '관리계획서'
        constraints = [models.UniqueConstraint(fields=['item', 'stage', 'revision'], name='uniq_cp_rev')]

    def __str__(self):
        return f'{self.item.code} {self.get_stage_display()} 관리계획서 Rev.{self.revision}'

    def document(self):
        """관리계획서 문서 구조. 키는 InspectionSpec.document()와 같고 열이 많아 가로(landscape)로 찍는다."""
        from .rules import plan_logs

        num = _num_text

        def n(v):
            return '' if v is None else v

        rows = [[str(ln.process or ''), ln.characteristic, ln.special, num(ln.lsl), num(ln.usl), ln.unit, ln.method, ln.sampling,
                 ln.get_inspection_type_display(), ln.reaction, ln.failure_mode, n(ln.severity), n(ln.occurrence), n(ln.detection),
                 ln.action_priority] for ln in self.lines.select_related('process').order_by('pk')]
        return {
            'title': str(self), 'number': None, 'revision': f'Rev.{self.revision}', 'draft': self.approved_by_id is None,
            'landscape': True,
            'head': [['품번', self.item.code], ['품명', self.item.name], ['단계', self.get_stage_display()],
                     ['개정', f'Rev.{self.revision}']],
            'tables': [{'title': '관리 항목', 'columns': ['공정', '특성', '특별특성', '하한', '상한', '단위', '측정방법', '샘플링', '검사 구분',
                                                       '이상 시 조치', '잠재 고장모드', 'S', 'O', 'D', '조치 우선순위(AP)'], 'rows': rows}],
            **_doc_tail(self, plan_logs(self, confirmed_only=True)),
        }

    def pfmea_document(self):
        """PFMEA 문서. 관리계획서 줄 중 고장모드가 있는 줄만 AIAG-VDA 열 순서로 보인다. 검출 관리 = 측정방법."""
        from .rules import plan_logs

        def n(v):
            return '' if v is None else v

        rows = [[str(ln.process or ''), ln.characteristic, ln.failure_mode, ln.effect, n(ln.severity), ln.special, ln.cause,
                 ln.prevention, n(ln.occurrence), ln.method, n(ln.detection), ln.action_priority, ln.recommended_action]
                for ln in self.lines.select_related('process').exclude(failure_mode='').order_by('pk')]
        return {
            'title': f'{self.item.code} PFMEA Rev.{self.revision}', 'number': None, 'revision': f'Rev.{self.revision}',
            'draft': self.approved_by_id is None, 'landscape': True,
            'head': [['품번', self.item.code], ['품명', self.item.name], ['단계', self.get_stage_display()],
                     ['관리계획서', str(self)]],
            'tables': [{'title': '고장모드', 'columns': ['공정', '특성', '잠재 고장모드', '고장 영향', 'S', '특별특성', '고장 원인',
                                                      '예방 관리', 'O', '검출 관리', 'D', 'AP', '권고 조치'], 'rows': rows}],
            **_doc_tail(self, plan_logs(self, confirmed_only=True)),
        }


class ControlPlanLine(models.Model):
    plan = models.ForeignKey(ControlPlan, on_delete=models.CASCADE, related_name='lines', verbose_name='관리계획서')
    process = models.ForeignKey('core.Process', on_delete=models.PROTECT, null=True, blank=True, verbose_name='공정')
    characteristic = models.CharField('특성', max_length=100)
    special = models.CharField('특별특성', max_length=2, choices=SPECIAL, blank=True)
    lsl = models.DecimalField('하한(LSL)', max_digits=14, decimal_places=5, null=True, blank=True)
    usl = models.DecimalField('상한(USL)', max_digits=14, decimal_places=5, null=True, blank=True)
    unit = models.CharField('단위', max_length=20, blank=True)
    method = models.CharField('측정방법', max_length=100, blank=True)
    sampling = models.CharField('샘플링', max_length=100, blank=True)
    inspection_type = models.CharField('검사 구분', max_length=10, choices=InspectionSpec.TYPES, blank=True,
                                       help_text='비우면 검사기준을 만들지 않는다 (예: 설비 조건으로 관리)')
    reaction = models.CharField('이상 시 조치', max_length=200, blank=True)
    failure_mode = models.CharField('잠재 고장모드', max_length=200, blank=True)
    severity = models.PositiveSmallIntegerField('심각도(S)', null=True, blank=True)
    occurrence = models.PositiveSmallIntegerField('발생도(O)', null=True, blank=True)
    detection = models.PositiveSmallIntegerField('검출도(D)', null=True, blank=True)
    # PFMEA 칸: 관리계획서 한 줄이 PFMEA 한 줄이다. 검출 관리는 측정방법(method)을 쓴다
    effect = models.CharField('고장 영향', max_length=200, blank=True)
    cause = models.CharField('고장 원인', max_length=200, blank=True)
    prevention = models.CharField('예방 관리', max_length=200, blank=True)
    recommended_action = models.CharField('권고 조치', max_length=200, blank=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '관리계획서 항목'

    def __str__(self):
        return f'{self.plan} / {self.characteristic}'

    def clean(self):
        check_limits(self)
        bad = {f: '1~10으로 적으세요.' for f in ('severity', 'occurrence', 'detection')
               if getattr(self, f) is not None and not 1 <= getattr(self, f) <= 10}
        if bad:
            raise ValidationError(bad)

    @property
    def action_priority(self):
        return action_priority(self.severity, self.occurrence, self.detection)

    def save(self, *args, **kwargs):
        if self.plan.is_approved and not getattr(self, '_edit_unlocked', False):
            raise ValidationError('승인된 관리계획서의 항목은 수정할 수 없습니다. 새 개정을 만드세요.')
        super().save(*args, **kwargs)


def action_priority(s, o, d):
    if None in (s, o, d):
        return ''
    # shortcut: AIAG-VDA AP 표를 단순화한 규칙, 고객이 표 그대로를 요구하면 표 전체로 교체
    if (s >= 9 and (o >= 4 or d >= 7)) or (s >= 7 and o >= 6) or (s >= 5 and o >= 8):
        return 'H'
    if s >= 9 or (s >= 7 and (o >= 4 or d >= 7)) or (s >= 4 and o >= 6):
        return 'M'
    return 'L'


class FmeaAction(models.Model):
    """PFMEA 조치 추적(AIAG-VDA 6단계 최적화). 관리계획서 항목의 고장 모드마다 조치·담당·기한을 두고,
    완료하려면 조치 뒤 재평가(S·O·D)를 적는다. 승인된 계획서에도 기록한다(항목 값은 다음 개정에서 바꾼다)."""
    line = models.ForeignKey(ControlPlanLine, on_delete=models.CASCADE, related_name='actions', verbose_name='관리계획서 항목')
    action = models.TextField('조치 내용')
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+', verbose_name='담당자')
    due_date = models.DateField('기한')
    done_on = models.DateField('완료일', null=True, blank=True)
    new_severity = models.PositiveSmallIntegerField('재평가 심각도(S)', null=True, blank=True)
    new_occurrence = models.PositiveSmallIntegerField('재평가 발생도(O)', null=True, blank=True)
    new_detection = models.PositiveSmallIntegerField('재평가 검출도(D)', null=True, blank=True)
    outcome = models.TextField('조치 결과·근거', blank=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = 'FMEA 조치'
        ordering = ['done_on', 'due_date', 'pk']

    def __str__(self):
        return f'{self.line.characteristic} · {self.action[:30]}'

    @property
    def before_ap(self):
        return self.line.action_priority

    @property
    def after_ap(self):
        return action_priority(self.new_severity, self.new_occurrence, self.new_detection)

    def clean(self):
        bad = {f: '1~10으로 적으세요.' for f in ('new_severity', 'new_occurrence', 'new_detection')
               if getattr(self, f) is not None and not 1 <= getattr(self, f) <= 10}
        if bad:
            raise ValidationError(bad)
        if self.done_on and None in (self.new_severity, self.new_occurrence, self.new_detection):
            raise ValidationError({'done_on': '완료하려면 조치 뒤 재평가(심각도·발생도·검출도)를 적어야 합니다.'})

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)


class ChangeRequest(Approvable):
    """4M 변경. 승인 후 적용 일시가 지나면, 그 품번의 합격 검사(초품)가 나오기 전까지 출하를 막는다."""
    CATEGORIES = [('MAN', '사람(Man)'), ('MACHINE', '설비(Machine)'), ('MATERIAL', '자재(Material)'), ('METHOD', '방법(Method)')]
    # 진행 단계(W6): 「승인 완료」는 승인 서명(save)이 넣는다. 화면 드롭다운에서는 뺀다(recordspec.SIGN_CHOICES)
    DRAFT, REVIEW, HOLD, REJECTED, APPROVED = 'DRAFT', 'REVIEW', 'HOLD', 'REJECTED', 'APPROVED'
    STAGES = [(DRAFT, '작성 중'), (REVIEW, '검토 중'), (HOLD, '보류'), (REJECTED, '반려'), (APPROVED, '승인 완료')]
    C_NA, C_PENDING, C_REQUESTED, C_APPROVED, C_REJECTED = 'NA', 'PENDING', 'REQUESTED', 'APPROVED', 'REJECTED'
    CUSTOMER_STATUSES = [(C_NA, '해당 없음'), (C_PENDING, '요청 전'), (C_REQUESTED, '승인 요청'), (C_APPROVED, '고객 승인'),
                         (C_REJECTED, '고객 반려')]

    number = models.CharField('변경 번호', max_length=50, unique=True)
    item = models.ForeignKey(Item, on_delete=models.PROTECT, related_name='changes', verbose_name='품목')
    category = models.CharField('4M 구분', max_length=10, choices=CATEGORIES)
    stage = models.CharField('진행 단계', max_length=10, choices=STAGES, default=DRAFT)
    description = models.TextField('변경 내용')
    customer_notice = models.BooleanField('고객 통보 필요', default=True)
    customer_status = models.CharField('고객 승인 상태', max_length=10, choices=CUSTOMER_STATUSES, default=C_PENDING)
    customer_approval_ref = models.CharField('고객 승인 문서번호', max_length=100, blank=True)
    effective_at = models.DateTimeField('적용 일시', default=timezone.now)
    reviewer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='+',
                                 limit_choices_to={'is_active': True}, verbose_name='검토자')
    reviewed_at = models.DateField('검토일', null=True, blank=True)
    review_comment = models.TextField('검토 의견', blank=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '변경점(4M)'

    def __str__(self):
        return f'{self.number} {self.item.code} {self.get_category_display()}'

    def clean(self):
        if not self.customer_notice:
            self.customer_status = self.C_NA
        elif self.customer_status == self.C_NA:
            self.customer_status = self.C_PENDING
        if self.customer_status == self.C_APPROVED and not self.customer_approval_ref:
            raise ValidationError({'customer_approval_ref': '고객 승인이면 고객 승인 문서번호를 넣으세요.'})
        if self.stage == self.APPROVED and not self.approved_at:
            raise ValidationError({'stage': '승인 완료는 승인 서명으로만 됩니다.'})
        if self.approved_at:
            if self.customer_notice and not self.customer_approval_ref:
                raise ValidationError('고객 통보 대상 변경은 고객 승인 문서번호가 있어야 승인할 수 있습니다.')
            if self.stage in (self.HOLD, self.REJECTED) or self.customer_status == self.C_REJECTED:
                raise ValidationError('보류·반려된 변경은 승인할 수 없습니다. 진행 단계·고객 승인 상태를 먼저 바꾸세요.')

    def save(self, *args, **kwargs):
        self.clean()
        if self.approved_at:
            self.stage = self.APPROVED
        super().save(*args, **kwargs)

    @property
    def first_article(self):
        """적용 일시 이후 이 품번의 첫 합격 검사."""
        return (Inspection.objects.filter(lot__item=self.item_id, result=Inspection.PASS, inspected_at__gte=self.effective_at)
                .order_by('inspected_at').first())

    @property
    def first_article_state(self):
        """기록 화면용: 초품 합격 검사, 승인됐는데 아직 없으면 출하 차단 안내."""
        return self.first_article or ('미확인 (출하 차단)' if self.approved_at else '')

    @classmethod
    def awaiting_first_article(cls, item):
        due = cls.objects.filter(item=item, approved_at__isnull=False, effective_at__lte=timezone.now())
        return [c for c in due if not c.first_article]


# ---------- 고객 클레임(8D) · 공급자(SCAR) ----------

class CustomerRule(models.Model):
    customer = models.CharField('고객사', max_length=100, unique=True)
    partner = models.ForeignKey('core.Partner', on_delete=models.PROTECT, null=True, blank=True, related_name='customer_rules',
                                limit_choices_to={'is_customer': True}, verbose_name='거래처')
    containment_hours = models.PositiveIntegerField('봉쇄(D3) 기한(시간)', default=24, help_text='D1~D3을 이 시간 안에')
    root_cause_days = models.PositiveIntegerField('원인(D4) 기한(일)', default=5)
    corrective_days = models.PositiveIntegerField('대책(D5) 기한(일)', default=10)
    closure_days = models.PositiveIntegerField('종결(D8) 기한(일)', default=60, help_text='D6~D8을 이 일수 안에')
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '고객사별 8D 기한'

    def __str__(self):
        return self.customer

    def clean(self):
        if self.containment_hours > self.root_cause_days * 24:
            raise ValidationError({'containment_hours': '봉쇄(D3) 기한은 원인(D4) 기한보다 길 수 없습니다.'})
        if self.root_cause_days > self.corrective_days:
            raise ValidationError({'root_cause_days': '원인(D4) 기한은 대책(D5) 기한보다 길 수 없습니다.'})
        if self.corrective_days > self.closure_days:
            raise ValidationError({'closure_days': '종결(D8) 기한은 대책(D5) 기한보다 짧을 수 없습니다.'})

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)


def _late(due, at):
    """at이 due를 넘긴 만큼 'N일'(하루 미만은 'N시간'), 안 넘겼으면 ''."""
    over = at - due
    if over <= datetime.timedelta(0):
        return ''
    return f'{over.days}일' if over.days else f'{max(1, over.seconds // 3600)}시간'


def _fmt(at):
    return timezone.localtime(at).strftime('%m-%d %H:%M')


class CustomerClaim(models.Model):
    STEPS = [('d1_team', 'D1 팀 구성'), ('d2_problem', 'D2 문제 기술'), ('d3_containment', 'D3 봉쇄 조치'),
             ('d4_root_cause', 'D4 근본 원인'), ('d5_corrective', 'D5 시정 조치'), ('d6_verification', 'D6 유효성 확인'),
             ('d7_prevention', 'D7 재발 방지'), ('d8_closure', 'D8 종결·팀 인정')]

    number = models.CharField('클레임 번호', max_length=50, unique=True)
    customer = models.CharField('고객사', max_length=100)
    partner = models.ForeignKey('core.Partner', on_delete=models.PROTECT, null=True, blank=True, related_name='claims',
                                limit_choices_to={'is_customer': True}, verbose_name='거래처')
    lot = models.ForeignKey(Lot, on_delete=models.PROTECT, related_name='claims', verbose_name='클레임 LOT')
    description = models.TextField('클레임 내용')
    defect_qty = models.DecimalField('불량 수량', max_digits=12, decimal_places=3, default=0, help_text='고객 PPM 계산에 사용')
    received_at = models.DateTimeField('접수 일시', default=timezone.now)
    nonconformance = models.OneToOneField(Nonconformance, on_delete=models.PROTECT, null=True, blank=True,
                                          related_name='claim', verbose_name='부적합')
    d1_team = models.TextField('D1 팀 구성', blank=True)
    d2_problem = models.TextField('D2 문제 기술', blank=True)
    d3_containment = models.TextField('D3 봉쇄 조치', blank=True, help_text='LOT 추적 화면의 영향 범위를 근거로 기록')
    d4_root_cause = models.TextField('D4 근본 원인', blank=True)
    d5_corrective = models.TextField('D5 시정 조치', blank=True)
    d6_verification = models.TextField('D6 유효성 확인', blank=True)
    d7_prevention = models.TextField('D7 재발 방지', blank=True)
    d8_closure = models.TextField('D8 종결·팀 인정', blank=True)
    closed_at = models.DateTimeField('종결 일시', null=True, blank=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = 'VoC(고객 불만)'

    def __str__(self):
        return f'{self.number} {self.customer}'

    def _rule(self):
        return CustomerRule.objects.filter(customer=self.customer).first() or CustomerRule(customer=self.customer)

    # 단계 → 따르는 기한(이름, 고객 규칙 칸, 단위). D1·D2는 D3까지, D6·D7은 D8까지 끝낸다
    MILESTONES = {'containment': ('봉쇄', 'containment_hours', 'hours'), 'root_cause': ('원인', 'root_cause_days', 'days'),
                  'corrective': ('대책', 'corrective_days', 'days'), 'closure': ('종결', 'closure_days', 'days')}
    STEP_MILESTONE = {'d1_team': 'containment', 'd2_problem': 'containment', 'd3_containment': 'containment',
                      'd4_root_cause': 'root_cause', 'd5_corrective': 'corrective', 'd6_verification': 'closure',
                      'd7_prevention': 'closure', 'd8_closure': 'closure'}

    def _due(self, milestone):
        _, field, unit = self.MILESTONES[milestone]
        return self.received_at + datetime.timedelta(**{unit: getattr(self._rule(), field)})

    @property
    def containment_due(self):
        return self._due('containment')

    @property
    def root_cause_due(self):
        return self._due('root_cause')

    @property
    def corrective_due(self):
        return self._due('corrective')

    @property
    def closure_due(self):
        return self._due('closure')

    def step_due(self, field):
        return self._due(self.STEP_MILESTONE[field])

    @property
    def current_step(self):
        return next((label for field, label in self.STEPS if not getattr(self, field)), '완료')

    @property
    def current_due(self):
        """지금 단계가 따르는 (기한 이름, 기한). 모두 채웠으면 None."""
        field = next((f for f, _ in self.STEPS if not getattr(self, f)), None)
        return field and (self.MILESTONES[self.STEP_MILESTONE[field]][0], self.step_due(field))

    @property
    def delay(self):
        """목록 「지연」: 지금 단계가 기한을 넘겼으면 '단계 N일 지연'."""
        field = next((f for f, _ in self.STEPS if not getattr(self, f)), None)
        late = field and not self.closed_at and _late(self.step_due(field), timezone.now())
        return f'{dict(self.STEPS)[field]} {late} 지연' if late else ''

    @property
    def step_status(self):
        """기록 화면 「단계별 기한」: 단계마다 기한·완료 일시(이력에서 처음 채운 때)·지연."""
        fields = [f for f, _ in self.STEPS]
        done = {}
        for row in self.history.order_by('history_date').values('history_date', *fields) if self.pk else ():
            for f in fields:
                if row[f] and f not in done:
                    done[f] = row['history_date']
        current = next((f for f in fields if not getattr(self, f)), None)
        now, lines = timezone.now(), []
        for field, label in self.STEPS:
            due = self.step_due(field)
            line = f'{label} · 기한 {_fmt(due)}'
            if getattr(self, field):
                at = done.get(field)
                late = at and _late(due, at)
                line += f' · {_fmt(at)} 완료' + (f'({late} 늦음)' if late else '') if at else ' · 완료'
            elif field == current and not self.closed_at and _late(due, now):
                line += f' · {_late(due, now)} 지연 중'
            lines.append(line)
        return '\n'.join(lines)

    def clean(self):
        if self.closed_at and self.current_step != '완료':
            raise ValidationError(f'{self.current_step}이(가) 비어 있어 종결할 수 없습니다.')

    @transaction.atomic
    def save(self, *args, **kwargs):
        self.clean()
        if self._state.adding and not self.nonconformance_id:
            # 클레임 접수 = 부적합 등록 → 클레임 LOT과 하위 계보 자동 보류
            self.nonconformance = Nonconformance.objects.create(
                lot=self.lot, detected_at=self.received_at, origin='CLAIM', description=f'고객 클레임 {self.number}: {self.description}')
        super().save(*args, **kwargs)


class Scar(models.Model):
    number = models.CharField('SCAR 번호', max_length=50, unique=True)
    supplier = models.CharField('공급자', max_length=100)
    lot = models.ForeignKey(Lot, on_delete=models.PROTECT, related_name='scars', verbose_name='자재 LOT')
    partner = models.ForeignKey('core.Partner', on_delete=models.PROTECT, null=True, blank=True, related_name='scars',
                                limit_choices_to={'is_supplier': True}, verbose_name='거래처')
    nonconformance = models.ForeignKey(Nonconformance, on_delete=models.PROTECT, null=True, blank=True,
                                       related_name='scars', verbose_name='부적합')
    request = models.TextField('요구 내용')
    issued_at = models.DateField('발행일', default=datetime.date.today)
    response_due = models.DateField('회신 기한')
    response = models.TextField('공급자 회신', blank=True)
    responded_at = models.DateField('회신일', null=True, blank=True)
    closed_at = models.DateField('종결일', null=True, blank=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '공급자 시정조치 요구(SCAR)'

    def __str__(self):
        return f'{self.number} {self.supplier}'

    def clean(self):
        if self.closed_at and not self.response:
            raise ValidationError('공급자 회신 없이 종결할 수 없습니다.')

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)


# ---------- 문서 · 심사 증적 ----------

class Document(models.Model):
    number = models.CharField('문서번호', max_length=50, unique=True)
    title = models.CharField('문서명', max_length=200)
    # 저장값 = 화면 이름. 종류(무엇에 관한 문서인가)는 등급(`level`: 어느 층의 문서인가)과 따로 고른다
    DOC_TYPES = [(t, t) for t in ('품질매뉴얼', '절차서', '작업표준서', '검사기준서', '관리계획서', 'FMEA', '작업지침서',
                                  '양식', '보고서', '외부 규격', '기타')]
    doc_type = models.CharField('종류', max_length=50, choices=DOC_TYPES, blank=True, help_text='문서가 다루는 내용의 종류')
    department = models.ForeignKey('core.Department', on_delete=models.PROTECT, null=True, blank=True,
                                   related_name='documents', verbose_name='주관 부서')
    # 문서 체계(로드맵 B, ISO 9001 7.5): 등급·상위 문서·정기 검토·외부 문서·폐기
    MANUAL, PROCEDURE, STANDARD, INSTRUCTION, FORM, EXTERNAL = 'MANUAL', 'PROC', 'STD', 'INST', 'FORM', 'EXT'
    LEVELS = [(MANUAL, '매뉴얼'), (PROCEDURE, '절차서'), (STANDARD, '기준서'), (INSTRUCTION, '지침서'), (FORM, '양식'),
              (EXTERNAL, '외부 문서')]
    level = models.CharField('문서 등급', max_length=10, choices=LEVELS, blank=True)
    parent = models.ForeignKey('self', on_delete=models.PROTECT, null=True, blank=True, related_name='subdocuments',
                               verbose_name='상위 문서')
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='+',
                              verbose_name='문서 담당자')
    review_months = models.PositiveSmallIntegerField('검토 주기(개월)', default=12,
                                                     help_text='시행일부터 이 기간마다 문서가 아직 맞는지 검토합니다.')
    retention_years = models.PositiveSmallIntegerField('기록 보존(년)', null=True, blank=True,
                                                       help_text='양식이면 채운 기록을 보존할 기간(필수).')
    issuer = models.CharField('발행처', max_length=100, blank=True, help_text='외부 문서(규격·고객 요구서)면 필수.')
    ext_version = models.CharField('판번', max_length=30, blank=True, help_text='외부 문서의 판·연도')
    obsoleted_on = models.DateField('폐기일', null=True, blank=True, help_text='채우면 폐기 문서가 되고 배포본 회수 대상이 됩니다.')
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '문서'

    def __str__(self):
        return f'{self.number} {self.title}'

    def clean(self):
        errors = {}
        if self.level == self.EXTERNAL and not self.issuer.strip():
            errors['issuer'] = '외부 문서는 발행처를 적어야 합니다.'
        if self.level == self.FORM and not self.retention_years:
            errors['retention_years'] = '양식은 기록 보존 기간(년)을 적어야 합니다.'
        if self.review_months is not None and self.review_months < 1:
            errors['review_months'] = '검토 주기는 1개월 이상이어야 합니다.'
        up, seen = self.parent, set()
        while up is not None and up.pk not in seen:
            if self.pk and up.pk == self.pk:
                errors['parent'] = '상위 문서가 돌고 돕니다. 자기 자신이나 하위 문서를 상위 문서로 둘 수 없습니다.'
                break
            seen.add(up.pk)
            up = up.parent
        if errors:
            raise ValidationError(errors)

    @property
    def current_revision(self):
        """최신 승인본 = 승인된 최신 개정."""
        return self.revisions.filter(approved_at__isnull=False).order_by('-approved_at').first()

    @property
    def latest_revision(self):
        """가장 최근에 등록한 개정(승인 전 초안 포함). 문서 화면의 내용은 이 개정을 보여 준다."""
        return self.revisions.order_by('-created_at', '-pk').first()

    @property
    def status(self):
        if self.obsoleted_on:
            return '폐기'
        if not self.current_revision:
            return '작성 중'
        return '개정 중' if self.revisions.filter(approved_at__isnull=True).exists() else '시행'

    @property
    def next_review_on(self):
        """다음 정기 검토일 = 최신본 시행일 + 검토 주기. 폐기했거나 시행본이 없으면 없음."""
        cur = None if self.obsoleted_on else self.current_revision
        return add_months(cur.effective, self.review_months) if cur and self.review_months else None


class DocumentForm(models.Model):
    """결재서(문서)에 딸린 입력·출력 양식(P6a). 연결 기록을 고르면 문서 체계에서 그 기록 화면·대장으로 바로 간다."""
    IN, OUT = 'IN', 'OUT'
    DIRECTIONS = [(IN, '입력'), (OUT, '출력')]
    # 값 → 화면 주소는 qms/api/documents.py target_url. 'ledger:<검사 구분>'은 검사 관리대장, 나머지는 기록 목록
    TARGETS = [('ledger:INCOMING', '수입검사 관리대장'), ('ledger:PROCESS', '공정검사 관리대장'),
               ('ledger:OUTGOING', '출하검사 관리대장'), ('qms.inspectionspec', '검사기준서'), ('qms.controlplan', '관리계획서'),
               ('core.workorder', '작업지시'), ('core.workresult', '생산실적'), ('core.shipment', '출하'),
               ('core.nonconformance', '부적합(NCR)'), ('qms.capa', '시정조치(CAPA)'), ('qms.changerequest', '변경점(4M)'),
               ('qms.customerclaim', 'VoC(고객 불만)'), ('qms.scar', '공급자 시정조치(SCAR)'),
               ('qms.ppapsubmission', 'PPAP'), ('qms.gaugecalibration', '교정 이력'), ('qms.msastudy', '측정시스템 분석(MSA)'),
               ('qms.qualification', '검사원 자격'), ('core.pmrecord', '보전 이력'), ('qms.internalaudit', '내부 심사'),
               ('qms.managementreview', '경영검토')]

    document = models.ForeignKey(Document, on_delete=models.PROTECT, related_name='forms', verbose_name='결재서')
    code = models.CharField('양식 번호', max_length=50, unique=True, help_text='예: CSE-PQ-07-01')
    name = models.CharField('양식명', max_length=200)
    direction = models.CharField('구분', max_length=3, choices=DIRECTIONS)
    revision = models.CharField('개정', max_length=20, blank=True)
    department = models.ForeignKey('core.Department', on_delete=models.PROTECT, null=True, blank=True,
                                   related_name='document_forms', verbose_name='작성 부서')
    target = models.CharField('연결 기록', max_length=40, choices=TARGETS, blank=True,
                              help_text='이 양식을 시스템의 어느 기록으로 쓰는지. 비우면 양식 기록만 둔다.')
    sort = models.PositiveIntegerField('정렬', default=0)
    # 연결 기록이 없는 양식의 입력 칸(P6b): [{'name', 'kind', 'required'?, 'choices'?, 'columns'?}] → 양식 기록(FormRecord) 대장
    fields = models.JSONField('입력 항목', default=list, blank=True)
    history = HistoricalRecords()

    KINDS = [('text', '글'), ('long', '긴 글'), ('number', '숫자'), ('date', '날짜'), ('choice', '선택'), ('table', '표')]

    class Meta:
        verbose_name = verbose_name_plural = '양식'
        ordering = ['document__number', 'direction', 'sort', 'code']

    def __str__(self):
        return f'{self.code} {self.name}'

    def clean(self):
        defs = self.fields
        if not isinstance(defs, list) or not all(isinstance(d, dict) for d in defs):
            raise ValidationError({'fields': '입력 항목 형식이 잘못되었습니다.'})
        names, kinds = set(), dict(self.KINDS)
        for i, d in enumerate(defs, 1):
            name = str(d.get('name', '')).strip()
            if not name:
                raise ValidationError({'fields': f'{i}번째 항목의 이름을 적으세요.'})
            if name in names:
                raise ValidationError({'fields': f'항목 이름 「{name}」이 겹칩니다.'})
            names.add(name)
            if d.get('kind') not in kinds:
                raise ValidationError({'fields': f'「{name}」의 종류를 고르세요.'})
            if d['kind'] == 'choice' and not d.get('choices'):
                raise ValidationError({'fields': f'「{name}」은 선택 항목이라 선택지가 필요합니다.'})
            cols = d.get('columns')
            if d['kind'] == 'table' and (not isinstance(cols, list) or not cols or len(set(map(str, cols))) != len(cols)
                                         or not all(str(c).strip() for c in cols)):
                raise ValidationError({'fields': f'「{name}」은 표 항목이라 겹치지 않는 열 이름이 필요합니다.'})


class FormRecord(Approvable):
    """양식 기록(P6b): 연결 기록이 없는 양식(교육 기록·회의록·점검표 등)을 양식의 입력 항목대로 쓴다.
    값은 {항목 이름: 글자}. 승인 서명 뒤 잠긴다(Approvable)."""
    form = models.ForeignKey(DocumentForm, on_delete=models.PROTECT, related_name='records', verbose_name='양식')
    written_on = models.DateField('작성일', default=timezone.localdate)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+', verbose_name='작성자')
    values = models.JSONField('내용', default=dict, blank=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '양식 기록'
        ordering = ['-written_on', '-pk']

    def __str__(self):
        return f'{self.form.code} {self.written_on}'

    def clean(self):
        if not isinstance(self.values, dict):
            raise ValidationError({'values': '내용 형식이 잘못되었습니다.'})
        errors = []
        for d in self.form.fields:
            if d['kind'] == 'table':  # 값은 [{열 이름: 글자}]
                rows = self.values.get(d['name']) or []
                if not isinstance(rows, list) or not all(isinstance(r, dict) and set(r) <= set(d['columns']) for r in rows):
                    errors.append(f'「{d["name"]}」 표의 형식이 잘못되었습니다.')
                elif d.get('required') and not rows:
                    errors.append(f'「{d["name"]}」 표에 한 줄 이상 적으세요.')
                continue
            name, v = d['name'], str(self.values.get(d['name'], '') or '').strip()
            if not v:
                if d.get('required'):
                    errors.append(f'「{name}」을(를) 적으세요.')
                continue
            if d['kind'] == 'number':
                try:
                    Decimal(v.replace(',', ''))
                except Exception:
                    errors.append(f'「{name}」은 숫자로 적으세요.')
            elif d['kind'] == 'date':
                try:
                    datetime.date.fromisoformat(v)
                except ValueError:
                    errors.append(f'「{name}」은 날짜(YYYY-MM-DD)로 적으세요.')
            elif d['kind'] == 'choice' and v not in d.get('choices', []):
                errors.append(f'「{name}」은 선택지 중에서 고르세요.')
        if errors:
            raise ValidationError({'values': errors})

    # 양식지(/app/r/qms/formrecord/<id>/print): 양식 이름이 제목, 항목은 「항목|내용」 표, 표 항목은 따로 표 하나씩
    def print_head(self):
        f = self.form
        return [['양식 번호', f.code], ['개정', f.revision], ['결재서', f'{f.document.number} {f.document.title}'],
                ['작성일', self.written_on.isoformat()], ['작성자', self.author.get_full_name() or self.author.username]]

    def print_table(self):
        return (self.form.name, ['항목', '내용'],
                [[d['name'], self.values.get(d['name'], '')] for d in self.form.fields if d['kind'] != 'table'])

    def print_more(self):
        return [{'title': d['name'], 'columns': d['columns'],
                 'rows': [[str(r.get(c, '')) for c in d['columns']] for r in self.values.get(d['name']) or []]}
                for d in self.form.fields if d['kind'] == 'table']


class DocumentRevision(Approvable):
    document = models.ForeignKey(Document, on_delete=models.PROTECT, related_name='revisions', verbose_name='문서')
    revision = models.CharField('개정', max_length=20, blank=True,
                                help_text='비워 두면 마지막 숫자 개정 + 1로 채웁니다.')
    file = models.FileField('원본 파일', upload_to='documents/%Y/', blank=True,
                            help_text='본문을 앱에서 쓰면 비워도 됩니다(파일이나 본문 중 하나는 필요).')
    change_note = models.TextField('개정 내용')
    body = models.TextField('본문', blank=True, help_text='비워 두고 파일도 없으면 직전 개정 본문을 복사합니다.')
    # 절 목록: [{title, text, columns: [열 이름], rows: [[칸, ...]]}] — 절차서의 「1. 적용범위」「Process Chart 표」처럼 글과 표를 쌓는다
    sections = models.JSONField('문서 내용', default=list, blank=True, help_text='절마다 제목·글·표. 파일이나 본문 대신 써도 됩니다.')
    effective_on = models.DateField('시행일', null=True, blank=True, help_text='비워 두면 승인일부터 시행합니다.')
    created_at = models.DateTimeField('등록 일시', default=timezone.now)
    history = HistoricalRecords()

    # 「기본 틀 넣기」: 절차서의 일반 구성(적용범위·목적·Process Chart·책임과 권한·업무 절차·경중 구분). 내용은 비워 두고 쓴다
    SECTION_TEMPLATE = [
        {'title': '1. 적용범위', 'text': '', 'columns': [], 'rows': []},
        {'title': '2. 목적', 'text': '', 'columns': [], 'rows': []},
        {'title': '3. Process Chart', 'text': '', 'rows': [],
         'columns': ['관련부서', '업무 수행 내용', 'Input', 'Output', '관리책임', 'KPI', '주기']},
        {'title': '4. 책임과 권한', 'text': '', 'columns': ['부서·직책', '책임과 권한'], 'rows': []},
        {'title': '5. 업무 절차', 'text': '', 'columns': [], 'rows': []},
        {'title': '6. 관련 문서·기록', 'text': '', 'columns': ['문서·양식 번호', '이름', '보존'], 'rows': []},
    ]

    class Meta:
        verbose_name = verbose_name_plural = '문서 개정'
        constraints = [models.UniqueConstraint(fields=['document', 'revision'], name='uniq_doc_rev')]

    def __str__(self):
        return f'{self.document.number} Rev.{self.revision}'

    def fill_revision(self):
        if not self.revision.strip() and self.document_id:
            others = self.document.revisions.exclude(pk=self.pk).values_list('revision', flat=True)
            self.revision = next_revision(others)

    @property
    def previous(self):
        """같은 문서의 직전 개정(등록 순)."""
        qs = self.document.revisions.order_by('-created_at', '-pk')
        return qs.filter(models.Q(created_at__lt=self.created_at) | models.Q(created_at=self.created_at, pk__lt=self.pk)).first()             if self.pk else qs.first()

    def revision_rows(self):
        """양식지 개정 이력(W7): 이 개정까지 등록 순. 요청자 = 처음 저장한 사람."""
        def who(u):
            return (u.get_full_name() or u.username) if u else ''
        prev, rows = self, []
        while prev:
            first = prev.history.order_by('history_date', 'history_id').first()
            rows.append({'label': f'Rev.{prev.revision}', 'changes': prev.change_note, 'reason': '',
                         'requested_by': who(first and first.history_user), 'approved_by': who(prev.approved_by),
                         'approved_at': timezone.localtime(prev.approved_at).strftime('%Y-%m-%d') if prev.approved_at else ''})
            prev = prev.previous
        return rows[::-1]

    def fill_body(self):
        """새 개정 = 직전 본문·문서 내용을 복사해 고친다(W7). 파일을 올렸거나 직접 쓴 개정은 복사하지 않는다."""
        if not self.pk and not self.body and not self.file and not self.sections and self.document_id and self.previous:
            self.body = self.previous.body
            self.sections = copy.deepcopy(self.previous.sections)

    @classmethod
    def clean_sections(cls, sections):
        """절 목록을 검사해 고른 모양({title, text, columns, rows})으로 돌려준다. 빈 표 줄은 버린다."""
        err = lambda msg: ValidationError({'sections': msg})  # noqa: E731
        if sections in (None, ''):
            return []
        if not isinstance(sections, list):
            raise err('문서 내용은 절 목록이어야 합니다.')
        if len(sections) > 100:
            raise err('절은 100개까지 만들 수 있습니다.')
        out = []
        for i, s in enumerate(sections, 1):
            if not isinstance(s, dict):
                raise err(f'{i}번째 절의 형식이 올바르지 않습니다.')
            title, text = s.get('title') or '', s.get('text') or ''
            if not isinstance(title, str) or not title.strip():
                raise err(f'{i}번째 절의 제목을 적어야 합니다.')
            if not isinstance(text, str):
                raise err(f'{i}번째 절의 글은 문자여야 합니다.')
            cols, rows = s.get('columns') or [], s.get('rows') or []
            if not isinstance(cols, list) or not all(isinstance(c, str) for c in cols) or len(cols) > 20:
                raise err(f'{i}번째 절의 열 이름은 글 20개 이하 목록이어야 합니다.')
            if not isinstance(rows, list) or len(rows) > 500 or not all(
                    isinstance(r, list) and all(isinstance(c, str) for c in r) for r in rows):
                raise err(f'{i}번째 절의 표 행은 글 목록 500줄 이하여야 합니다.')
            if any(len(r) > len(cols) for r in rows):
                raise err(f'{i}번째 절의 표에 열보다 칸이 많은 행이 있습니다.')
            out.append({'title': title.strip(), 'text': text, 'columns': [c.strip() for c in cols],
                        'rows': [r for r in rows if any(c.strip() for c in r)]})
        return out

    def clean(self):
        super().clean()
        self.sections = self.clean_sections(self.sections)
        self.fill_revision()  # 고유 검사(uniq_doc_rev)가 채운 값으로 돌도록 clean에서 먼저 채운다
        self.fill_body()
        if not self.file and not self.body.strip() and not self.sections:
            raise ValidationError({'body': '원본 파일이나 본문 중 하나는 있어야 합니다(문서 내용을 쓰면 본문은 비워도 됩니다).'})
        if self.effective_on and self.approved_at and self.effective_on < timezone.localdate(self.approved_at):
            raise ValidationError({'effective_on': '시행일은 승인일보다 앞설 수 없습니다.'})

    @property
    def effective(self):
        """시행일. 따로 정하지 않았으면 승인일."""
        return self.effective_on or (timezone.localdate(self.approved_at) if self.approved_at else None)

    def save(self, *args, **kwargs):
        self.sections = self.sections or []  # full_clean 없이 저장해도 null을 넣지 않는다
        self.fill_revision()
        self.fill_body()
        super().save(*args, **kwargs)


class DocumentRead(models.Model):
    """문서 열람 확인(4단계 #9): 승인된 개정을 읽었다는 본인 기록. 승인 전 초안은 받지 않는다."""
    revision = models.ForeignKey(DocumentRevision, on_delete=models.CASCADE, related_name='reads', verbose_name='문서 개정')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='document_reads',
                             verbose_name='열람자')
    read_at = models.DateTimeField('열람 확인 일시', default=timezone.now)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '문서 열람 확인'
        constraints = [models.UniqueConstraint(fields=['revision', 'user'], name='uniq_doc_read')]

    def __str__(self):
        return f'{self.revision} · {self.user}'

    def clean(self):
        if not self.revision.approved_at:
            raise ValidationError('승인 전 개정은 열람 확인할 수 없습니다.')

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)


class DocumentDistribution(models.Model):
    """관리본 배포 대장(로드맵 B). 새 개정이 승인되거나 문서를 폐기하면 회수하지 않은 배포본이 할 일에 뜬다."""
    revision = models.ForeignKey(DocumentRevision, on_delete=models.PROTECT, related_name='distributions',
                                 verbose_name='문서 개정')
    department = models.ForeignKey('core.Department', on_delete=models.PROTECT, null=True, blank=True, related_name='+',
                                   verbose_name='배포 부서')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='+',
                             verbose_name='배포 대상자')
    copy_no = models.CharField('관리본 번호', max_length=30, blank=True)
    distributed_on = models.DateField('배포일', default=timezone.localdate)
    withdrawn_on = models.DateField('회수일', null=True, blank=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '문서 배포'

    def __str__(self):
        return f'{self.revision} → {self.department or self.user}' + (f' ({self.copy_no})' if self.copy_no else '')

    def clean(self):
        if not self.department_id and not self.user_id:
            raise ValidationError('배포 부서나 사람 중 하나는 있어야 합니다.')
        if self.revision_id and not self.revision.approved_at:
            raise ValidationError('승인 전 개정은 배포할 수 없습니다.')
        if self.withdrawn_on and self.withdrawn_on < self.distributed_on:
            raise ValidationError({'withdrawn_on': '회수일은 배포일보다 앞설 수 없습니다.'})


def record_targets():
    """기록 보존 기간을 정할 대상 = core·qms 업무 기록 종류. 마이그레이션에 목록이 박히지 않게 함수로 둔다."""
    from django.apps import apps
    return sorted(((f'{m._meta.app_label}.{m._meta.model_name}', str(m._meta.verbose_name))
                   for m in apps.get_models() if m._meta.app_label in ('core', 'qms') and not m.__name__.startswith('Historical')),
                  key=lambda c: c[1])


class RetentionRule(models.Model):
    """기록 보존 기간(IATF 7.5.3.2.1). 기간이 지나도 자동으로 지우지 않는다 — 폐기는 사람이 검토해 처리한다."""
    KEEP, REVIEW = 'KEEP', 'REVIEW'
    DISPOSALS = [(KEEP, '보관 계속'), (REVIEW, '폐기 검토')]
    target = models.CharField('기록 종류', max_length=60, unique=True, choices=record_targets)
    years = models.PositiveSmallIntegerField('보존 기간(년)')
    basis = models.CharField('근거', max_length=200, blank=True, help_text='예: IATF 7.5.3.2.1, 고객 요구, 법규')
    form = models.ForeignKey(Document, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                             verbose_name='관련 양식')
    disposal = models.CharField('기간 경과 후', max_length=10, choices=DISPOSALS, default=KEEP)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '기록 보존 기간'

    def __str__(self):
        return f'{self.get_target_display()} · {self.years}년'

    def clean(self):
        if self.years is not None and self.years < 1:
            raise ValidationError({'years': '보존 기간은 1년 이상이어야 합니다.'})


# ---------- 심사 대응(C): 규격 조항 마스터 · 조항↔문서↔증적 매트릭스 ----------

class Standard(models.Model):
    """인증 규격·고객 특정 요구사항(CSR)·법규·내부 기준. 조항은 요약만 적는다(규격 원문은 저작권 때문에 넣지 않는다)."""
    CERT, CSR, LAW, INTERNAL = 'CERT', 'CSR', 'LAW', 'INTERNAL'
    KINDS = [(CERT, '인증 규격'), (CSR, '고객 특정 요구사항(CSR)'), (LAW, '법규'), (INTERNAL, '내부 기준')]

    code = models.CharField('규격 코드', max_length=40, unique=True, help_text='예: ISO9001:2015, IATF16949:2016, AS9100D')
    name = models.CharField('규격 이름', max_length=200)
    kind = models.CharField('구분', max_length=10, choices=KINDS, default=CERT)
    partner = models.ForeignKey('core.Partner', on_delete=models.PROTECT, null=True, blank=True, related_name='standards',
                                limit_choices_to={'is_customer': True}, verbose_name='고객사', help_text='CSR이면 필수')
    edition_date = models.DateField('발행일', null=True, blank=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '규격'
        ordering = ['code']

    def __str__(self):
        return self.code

    def clean(self):
        if self.kind == self.CSR and not self.partner_id:
            raise ValidationError({'partner': '고객 특정 요구사항(CSR)은 고객사를 지정해야 합니다.'})

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)


class Clause(models.Model):
    standard = models.ForeignKey(Standard, on_delete=models.PROTECT, related_name='clauses', verbose_name='규격')
    number = models.CharField('조항 번호', max_length=30, help_text='예: 8.5.1')
    title = models.CharField('조항 제목', max_length=200)
    summary = models.TextField('요약', blank=True, help_text='회사 말로 쓴 요구사항 요약(원문 복사 금지)')
    applicable = models.BooleanField('적용', default=True)
    exclusion_reason = models.CharField('적용 제외 사유', max_length=200, blank=True)
    owner_dept = models.ForeignKey('core.Department', on_delete=models.PROTECT, null=True, blank=True,
                                   related_name='clauses', verbose_name='주관 부서')
    sort = models.PositiveIntegerField('정렬', default=0)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '규격 조항'
        unique_together = [('standard', 'number')]  # 들여오기가 규격+조항 번호로 고칠 기록을 찾는다
        ordering = ['standard', 'sort', 'number']

    def __str__(self):
        return f'{self.standard.code} {self.number} {self.title}'

    def clean(self):
        if not self.applicable and not self.exclusion_reason.strip():
            raise ValidationError({'exclusion_reason': '적용 제외 조항은 사유를 적어야 합니다.'})

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)


class ClauseDocument(models.Model):
    """조항 ↔ 근거 문서(절차서·지침서). 한 문서가 여러 조항의 근거가 된다."""
    clause = models.ForeignKey(Clause, on_delete=models.CASCADE, related_name='documents', verbose_name='조항')
    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name='clause_links', verbose_name='문서')
    note = models.CharField('설명', max_length=200, blank=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '조항 근거 문서'
        unique_together = [('clause', 'document')]

    def __str__(self):
        return f'{self.clause} · {self.document}'


class Certificate(models.Model):
    """회사가 받은 인증서(ISO 9001·IATF 16949 등). 갱신하면 새 인증서를 등록하고 옛 것은 이력으로 남긴다."""
    standard = models.ForeignKey(Standard, on_delete=models.PROTECT, related_name='certificates', verbose_name='규격',
                                 limit_choices_to={'kind': Standard.CERT})
    certifier = models.CharField('인증기관', max_length=100)
    cert_no = models.CharField('인증서 번호', max_length=60)
    scope = models.CharField('인증 범위', max_length=300, blank=True)
    issued_on = models.DateField('발행일')
    valid_until = models.DateField('유효기한')
    file = models.FileField('인증서 파일', upload_to='certificates/%Y/', blank=True)
    note = models.CharField('비고', max_length=200, blank=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '회사 인증서'
        ordering = ['-valid_until', '-pk']

    def __str__(self):
        return f'{self.standard} {self.cert_no}'

    def clean(self):
        if self.standard_id and self.standard.kind != Standard.CERT:
            raise ValidationError({'standard': '인증서는 「인증 규격」 구분의 규격에만 등록합니다.'})
        if self.issued_on and self.valid_until and self.valid_until < self.issued_on:
            raise ValidationError({'valid_until': '유효기한이 발행일보다 앞설 수 없습니다.'})


class AuditChecklist(models.Model):
    name = models.CharField('체크리스트', max_length=200, help_text='예: 고객사 QSA 2026, IATF 16949 내부심사')
    standard = models.CharField('규격', max_length=100, blank=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '심사 체크리스트'

    def __str__(self):
        return self.name


class AuditItem(models.Model):
    checklist = models.ForeignKey(AuditChecklist, on_delete=models.CASCADE, related_name='items', verbose_name='체크리스트')
    clause = models.CharField('조항', max_length=50)
    requirement = models.TextField('요구사항')
    clause_ref = models.ForeignKey(Clause, on_delete=models.SET_NULL, null=True, blank=True, related_name='audit_items',
                                   verbose_name='규격 조항', help_text='조항 매트릭스에서 이 항목의 증적을 센다')
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '심사 항목'
        ordering = ['checklist', 'clause']

    def __str__(self):
        return f'{self.clause} {self.requirement[:40]}'


class Evidence(models.Model):
    item = models.ForeignKey(AuditItem, on_delete=models.CASCADE, related_name='evidences', verbose_name='심사 항목')
    document = models.ForeignKey(Document, on_delete=models.PROTECT, null=True, blank=True, verbose_name='문서')
    record_type = models.ForeignKey(ContentType, on_delete=models.PROTECT, null=True, blank=True, verbose_name='기록 종류',
                                    limit_choices_to=~models.Q(app_label__in=PRIVATE_APPS))
    record_id = models.PositiveIntegerField('기록 ID', null=True, blank=True)
    record = GenericForeignKey('record_type', 'record_id')
    note = models.CharField('설명', max_length=200, blank=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '증적'

    def __str__(self):
        return str(self.document or self.record or self.note)

    def clean(self):
        if not self.document_id and not (self.record_type_id and self.record_id):
            raise ValidationError('문서나 기록 중 하나는 연결해야 합니다.')


class LpaAudit(models.Model):
    """계층별 공정 감사(LPA, IATF 16949 9.2.2.3 제조 공정 심사 보강). 관리 계층마다 정한 주기로 같은 공정을 짧은
    체크리스트(심사 체크리스트 재사용)로 확인한다. 만들면 질문별 결과 줄이 생긴다. 주기가 지나면 내 할 일에 뜬다(경고만)."""
    LAYERS = [(1, '1층 현장 관리자(매일)'), (2, '2층 부서장(매주)'), (3, '3층 경영진(매월)')]
    FREQ_DAYS = {1: 1, 2: 7, 3: 30}

    layer = models.PositiveSmallIntegerField('계층', choices=LAYERS)
    process = models.ForeignKey('core.Process', on_delete=models.PROTECT, related_name='+', verbose_name='공정')
    checklist = models.ForeignKey(AuditChecklist, on_delete=models.PROTECT, related_name='lpa_audits', verbose_name='체크리스트')
    auditor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+', verbose_name='감사자')
    audited_on = models.DateField('감사일', default=timezone.localdate)
    note = models.TextField('메모', blank=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = 'LPA(계층 감사)'
        ordering = ['-audited_on', '-pk']

    def __str__(self):
        return f'{self.process} · {self.get_layer_display()} · {self.audited_on}'

    @property
    def next_due(self):
        return self.audited_on + datetime.timedelta(days=self.FREQ_DAYS[self.layer])

    @property
    def ng_count(self):
        return self.results.filter(ok=False).count()

    @property
    def unanswered(self):
        return self.results.filter(ok__isnull=True).count()

    def save(self, *args, **kwargs):
        adding = self._state.adding
        super().save(*args, **kwargs)
        if adding:
            for item in self.checklist.items.all():
                LpaResult.objects.create(audit=self, item=item)


class LpaResult(models.Model):
    audit = models.ForeignKey(LpaAudit, on_delete=models.CASCADE, related_name='results', verbose_name='LPA')
    item = models.ForeignKey(AuditItem, on_delete=models.PROTECT, related_name='+', verbose_name='질문')
    ok = models.BooleanField('결과', null=True, blank=True, help_text='비움 = 미확인, 예 = OK, 아니오 = NG')
    action = models.TextField('NG 내용·즉시 조치', blank=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = 'LPA 결과'
        ordering = ['audit', 'item__clause', 'pk']

    def __str__(self):
        return f'{self.audit} · {self.item.clause}'

    def clean(self):
        if self.ok is False and not self.action.strip():
            raise ValidationError({'action': 'NG이면 내용과 즉시 조치를 적어야 합니다.'})

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)


# ---------- CAPA · 내부심사 · PPAP ----------

def _capa_number():
    """CAPA-YYMMDD-001: 날짜별 순번. 중간 번호가 지워져도 겹치지 않게 그날 마지막 번호 다음으로 매긴다."""
    prefix = timezone.localtime().strftime('CAPA-%y%m%d-')
    last = Capa.objects.filter(number__startswith=prefix).order_by('-number').values_list('number', flat=True).first()
    return f'{prefix}{int(last[-3:]) + 1 if last and last[-3:].isdigit() else 1:03d}'

class Capa(models.Model):
    """시정·예방조치. 8D·SCAR·심사 발견사항·SPC·부적합 어디서 나왔든 한 목록에서 유효성 확인까지 추적한다."""
    SOURCES = [('8D', 'VoC(고객 불만)'), ('SCAR', '공급자(SCAR)'), ('AUDIT', '심사'), ('SPC', 'SPC 경보'),
               ('NC', '부적합'), ('OTHER', '기타')]

    number = models.CharField('CAPA 번호', max_length=50, unique=True, default=_capa_number)
    title = models.CharField('제목', max_length=200)
    source = models.CharField('출처', max_length=10, choices=SOURCES)
    source_type = models.ForeignKey(ContentType, on_delete=models.PROTECT, null=True, blank=True, verbose_name='출처 기록 종류',
                                    limit_choices_to=models.Q(app_label='qms', model__in=['customerclaim', 'scar', 'auditfinding'])
                                    | models.Q(app_label='core', model='nonconformance'))
    source_id = models.PositiveIntegerField('출처 기록 ID', null=True, blank=True)
    source_record = GenericForeignKey('source_type', 'source_id')
    root_cause = models.TextField('근본 원인', blank=True)
    action = models.TextField('조치 내용')
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='capas', verbose_name='담당자')
    due_date = models.DateField('기한')
    done_at = models.DateField('조치 완료일', null=True, blank=True)
    effective = models.BooleanField('유효성', null=True, blank=True, help_text='비움 = 미확인, 예 = 유효, 아니오 = 무효(새 CAPA 필요)')
    verified_at = models.DateField('유효성 확인일', null=True, blank=True)
    verified_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                                    related_name='+', verbose_name='확인자')
    verification_note = models.TextField('확인 근거', blank=True, help_text='예: 3개월간 재발 0건, 관련 LOT 공정능력 Cpk 1.67')
    closed_at = models.DateField('종결일', null=True, blank=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '시정조치(CAPA)'

    def __str__(self):
        return f'{self.number} {self.title}'

    @property
    def status(self):
        if self.closed_at:
            return '종결'
        if self.done_at:
            return '유효성 확인 대기'
        return '기한 초과' if self.due_date and self.due_date < timezone.localdate() else '진행'

    def clean(self):
        if self.effective is not None and not (self.done_at and self.verified_at and self.verified_by_id):
            raise ValidationError('유효성은 조치 완료 후 확인일·확인자와 함께 기록합니다.')
        if self.closed_at and self.effective is not True:
            raise ValidationError('유효성 확인 결과가 "유효"여야 종결할 수 있습니다. 무효면 새 CAPA를 만드세요.')

    def save(self, *args, **kwargs):
        self.clean()
        if self._state.adding:
            save_numbered(self, _capa_number, r'CAPA-\d{6}-\d{3}', lambda: super(Capa, self).save(*args, **kwargs))
        else:
            super().save(*args, **kwargs)
        if self.source_type_id and self.source_type.model == 'auditfinding':  # 심사 발견사항에서 만들면 지적에 연결
            AuditFinding.objects.filter(pk=self.source_id, capa__isnull=True).update(capa=self)


class InternalAudit(models.Model):
    """내부심사 계획·실시 (IATF 9.2). 중·경부적합 발견사항은 CAPA가 연결돼야 종결된다."""
    KINDS = [('INTERNAL', '내부(1자)'), ('CUSTOMER', '고객(2자)'), ('SUPPLIER', '공급자 심사(2자)'), ('CERT', '인증(3자)')]

    name = models.CharField('심사명', max_length=200, help_text='예: 2026 상반기 공정심사 - 조립')
    kind = models.CharField('구분', max_length=10, choices=KINDS, default='INTERNAL')
    scope = models.TextField('범위(공정·조항)', blank=True)
    checklist = models.ForeignKey(AuditChecklist, on_delete=models.SET_NULL, null=True, blank=True, verbose_name='체크리스트')
    planned_date = models.DateField('계획일')
    auditor = models.CharField('심사원', max_length=100)
    auditee = models.CharField('피심사 부서', max_length=100, blank=True)
    auditor_user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                                     related_name='+', verbose_name='심사원(사용자)')
    auditee_dept = models.ForeignKey('core.Department', on_delete=models.PROTECT, null=True, blank=True,
                                     related_name='audits', verbose_name='심사 대상 부서')
    supplier = models.ForeignKey('core.Partner', on_delete=models.PROTECT, null=True, blank=True, related_name='supplier_audits',
                                 limit_choices_to={'is_supplier': True}, verbose_name='심사 대상 공급자',
                                 help_text='구분이 「공급자 심사(2자)」일 때 고른다 (ISO 9001 8.4, IATF 8.4.2.4.1).')
    performed_at = models.DateField('실시일', null=True, blank=True)
    closed_at = models.DateField('종결일', null=True, blank=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '심사'
        ordering = ['-planned_date']

    def __str__(self):
        return f'{self.name} ({self.planned_date})'

    def clean(self):
        if self.kind == 'SUPPLIER' and not (self.supplier and self.supplier.is_supplier):
            raise ValidationError('공급자 심사는 심사 대상 공급자(거래처 구분 「공급자」)를 골라야 합니다.')
        if self.closed_at:
            if not self.performed_at:
                raise ValidationError('실시일 없이 종결할 수 없습니다.')
            if self.pk and self.findings.filter(grade__in=AuditFinding.NEEDS_CAPA, capa__isnull=True).exists():
                raise ValidationError('CAPA가 연결되지 않은 중·경부적합 발견사항이 있어 종결할 수 없습니다.')

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)


class AuditFinding(models.Model):
    GRADES = [('MAJOR', '중부적합'), ('MINOR', '경부적합'), ('OBS', '관찰'), ('OFI', '개선기회')]
    NEEDS_CAPA = ['MAJOR', 'MINOR']

    audit = models.ForeignKey(InternalAudit, on_delete=models.CASCADE, related_name='findings', verbose_name='심사')
    clause = models.CharField('조항', max_length=50, blank=True)
    grade = models.CharField('등급', max_length=5, choices=GRADES)
    description = models.TextField('발견 내용')
    capa = models.ForeignKey(Capa, on_delete=models.PROTECT, null=True, blank=True, related_name='findings', verbose_name='CAPA')
    clause_ref = models.ForeignKey(Clause, on_delete=models.SET_NULL, null=True, blank=True, related_name='findings',
                                   verbose_name='규격 조항')
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '심사 발견사항'

    def __str__(self):
        return f'{self.audit.name} {self.clause} {self.get_grade_display()}'


# AIAG PPAP 4판 18요소와 제출 수준(1~5)별 요구: S 제출, R 보관, * 고객 지정
# shortcut: 표준 표 그대로, 고객 특정 요구사항(CSR)가 다르면 요소 화면에서 '요구'를 직접 고친다
PPAP_ELEMENTS = [
    (1, '설계 기록', 'RSS*R'), (2, '설계 변경 문서', 'RSS*R'), (3, '고객 엔지니어링 승인', 'RRS*R'),
    (4, 'DFMEA', 'RRS*R'), (5, '공정 흐름도', 'RRS*R'), (6, 'PFMEA', 'RRS*R'), (7, '관리계획서', 'RRS*R'),
    (8, '측정시스템 분석(MSA)', 'RRS*R'), (9, '치수 측정 결과', 'RSS*R'), (10, '재료·성능 시험 결과', 'RSS*R'),
    (11, '초기 공정 능력 연구', 'RRS*R'), (12, '공인 시험실 문서', 'RSS*R'), (13, '외관 승인 보고서(AAR)', 'SSS*R'),
    (14, '샘플 제품', 'RSS*R'), (15, '마스터 샘플', 'RRR*R'), (16, '검사 보조구', 'RRR*R'),
    (17, '고객 특정 요구사항', 'RRS*R'), (18, '부품 제출 보증서(PSW)', 'SSSSR'),
]
PSW = 18


class PpapSubmission(Approvable):
    """PPAP 제출. 승인 서명 = 내부 PSW 서명이며, '제출(S)' 요소에 증적이 모두 있어야 한다."""
    item = models.ForeignKey(Item, on_delete=models.PROTECT, related_name='ppaps', verbose_name='품목')
    customer = models.CharField('고객사', max_length=100)
    partner = models.ForeignKey('core.Partner', on_delete=models.PROTECT, null=True, blank=True, related_name='ppaps',
                                limit_choices_to={'is_customer': True}, verbose_name='거래처')
    level = models.PositiveSmallIntegerField('제출 수준', choices=[(i, f'Level {i}') for i in range(1, 6)], default=3)
    reason = models.CharField('제출 사유', max_length=200, help_text='예: 신규 부품, 설계 변경, 4M 변경(공정 변경)')
    due_date = models.DateField('제출 기한', null=True, blank=True)
    submitted_at = models.DateField('제출일', null=True, blank=True)
    customer_approved_at = models.DateField('고객 승인일', null=True, blank=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = 'PPAP 제출'

    def __str__(self):
        return f'PPAP {self.item.code} {self.customer} Level {self.level}'

    def missing_elements(self):
        return [e for e in self.elements.filter(requirement='S').exclude(number=PSW) if not e.has_evidence]

    def clean(self):
        if self.approved_at and self.pk and (missing := self.missing_elements()):
            raise ValidationError(f'제출(S) 요소에 증적이 없습니다: {", ".join(f"{e.number}.{e.name}" for e in missing)}')

    AFTER_APPROVAL = {'submitted_at', 'customer_approved_at'}  # PSW 서명 후에도 기록하는 칸

    @transaction.atomic
    def save(self, *args, **kwargs):
        self.clean()
        old = PpapSubmission.objects.filter(pk=self.pk, approved_at__isnull=False).first() if self.pk else None
        if old and not getattr(self, '_edit_unlocked', False):
            changed = {f.name for f in self._meta.concrete_fields if getattr(old, f.attname) != getattr(self, f.attname)}
            if changed - self.AFTER_APPROVAL:
                raise ValidationError('PSW 승인 후에는 제출일·고객 승인일만 기록할 수 있습니다.')
            return models.Model.save(self, *args, **kwargs)  # Approvable의 승인 후 잠금을 이 두 칸에만 풀어 준다
        adding = self._state.adding
        super().save(*args, **kwargs)
        if adding:
            self._create_elements()

    def _create_elements(self):
        plan = ControlPlan.objects.filter(item=self.item, approved_at__isnull=False).order_by('-revision').first()
        dim = (Inspection.objects.filter(lot__item=self.item, result=Inspection.PASS, spec__inspection_type=InspectionSpec.OUTGOING)
               .order_by('-inspected_at').first())
        auto = {6: plan, 7: plan, 9: dim}  # 이미 있는 기록으로 채울 수 있는 요소
        for number, name, req in PPAP_ELEMENTS:
            rec = auto.get(number)
            PpapElement.objects.create(
                submission=self, number=number, name=name, requirement=req[self.level - 1],
                record_type=ContentType.objects.get_for_model(rec) if rec else None, record_id=rec.pk if rec else None,
                note='이 제출서 자체' if number == PSW else ('자동 연결' if rec else ''))

    def print_table(self):
        return ('부품 제출 보증서(PSW)', ['번호', '요소', '요구', '증적', '비고'],
                [[e.number, e.name, e.get_requirement_display(), str(e.document or e.record or '') or None, e.note or None]
                 for e in self.elements.order_by('number')])


class PpapElement(models.Model):
    REQUIREMENTS = [('S', '제출'), ('R', '보관'), ('*', '고객 지정')]

    submission = models.ForeignKey(PpapSubmission, on_delete=models.CASCADE, related_name='elements', verbose_name='PPAP')
    number = models.PositiveSmallIntegerField('번호')
    name = models.CharField('요소', max_length=100)
    requirement = models.CharField('요구', max_length=1, choices=REQUIREMENTS)
    document = models.ForeignKey(Document, on_delete=models.PROTECT, null=True, blank=True, verbose_name='문서')
    record_type = models.ForeignKey(ContentType, on_delete=models.PROTECT, null=True, blank=True, verbose_name='기록 종류',
                                    limit_choices_to=~models.Q(app_label__in=PRIVATE_APPS))
    record_id = models.PositiveIntegerField('기록 ID', null=True, blank=True)
    record = GenericForeignKey('record_type', 'record_id')
    note = models.CharField('비고', max_length=200, blank=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = 'PPAP 요소'
        ordering = ['submission', 'number']

    def __str__(self):
        return f'{self.number}. {self.name}'

    @property
    def has_evidence(self):
        return bool(self.document_id or (self.record_type_id and self.record_id))

    def save(self, *args, **kwargs):
        if self.submission.is_approved and not getattr(self, '_edit_unlocked', False):
            raise ValidationError('PSW 승인 후에는 요소를 수정할 수 없습니다.')
        super().save(*args, **kwargs)


# ---------- 초도품 검사 FAI (AS9102) ----------

def _fai_number():
    """FAI-YYMMDD-001: 날짜별 순번 (부적합·CAPA와 같은 방식)."""
    prefix = timezone.localtime().strftime('FAI-%y%m%d-')
    last = FaiReport.objects.filter(number__startswith=prefix).order_by('-number').values_list('number', flat=True).first()
    return f'{prefix}{int(last[-3:]) + 1 if last and last[-3:].isdigit() else 1:03d}'


FAI_LOCKED_MSG = '승인된 FAI 보고서는 수정할 수 없습니다. 새 FAI를 만드세요.'


class FaiReport(Approvable):
    """초도품 검사 보고서(AS9102 양식 1). 특성(양식 3)이 모두 판정돼야 승인되고, 승인 뒤에는 자재·특성까지 잠긴다.
    부분 FAI는 같은 품목의 승인된 FAI를 기준으로 바뀐 특성만 검사한다."""
    REASONS = [('NEW', '신규'), ('DESIGN', '설계 변경'), ('PROCESS', '공정·설비 변경'), ('SOURCE', '공급처 변경'),
               ('LAPSE', '2년 미생산'), ('CUSTOMER', '고객 요구')]
    FULL, PARTIAL = 'FULL', 'PARTIAL'
    KINDS = [(FULL, '전체'), (PARTIAL, '부분')]
    RESULTS = {'PASS': '합격', 'FAIL': '불합격', '': ''}

    number = models.CharField('FAI 번호', max_length=50, unique=True, default=_fai_number)
    item = models.ForeignKey(Item, on_delete=models.PROTECT, related_name='fai_reports', verbose_name='품목')
    item_rev = models.CharField('품목 개정', max_length=50, blank=True, help_text='비우면 검사일의 설계 개정(ECO)으로 채운다')
    lot = models.ForeignKey(Lot, on_delete=models.PROTECT, related_name='fai_reports', verbose_name='LOT')
    reason = models.CharField('FAI 사유', max_length=10, choices=REASONS)
    kind = models.CharField('구분', max_length=10, choices=KINDS, default=FULL)
    supplier = models.ForeignKey('core.Partner', on_delete=models.PROTECT, null=True, blank=True, related_name='fai_reports',
                                 verbose_name='공급처', help_text='외주·구매품 FAI면 공급처')
    baseline = models.ForeignKey('self', on_delete=models.PROTECT, null=True, blank=True, related_name='partials',
                                 verbose_name='기준 FAI', help_text='부분 FAI면 같은 품목의 승인된 FAI')
    inspected_on = models.DateField('검사일', default=timezone.localdate)
    note = models.TextField('비고', blank=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '초도품 검사(FAI)'
        ordering = ['-pk']

    def __str__(self):
        return f'{self.number} {self.item.code}'

    @property
    def result(self):
        """특성 중 불합격이 있으면 FAIL, 특성이 있고 모두 합격이면 PASS, 그 밖(특성 없음·판정 안 한 특성)은 ''."""
        oks = list(self.characteristics.values_list('ok', flat=True)) if self.pk else []
        if False in oks:
            return 'FAIL'
        return 'PASS' if oks and all(oks) else ''

    @property
    def result_text(self):
        return self.RESULTS[self.result]

    def clean(self):
        if self.kind == self.PARTIAL:
            b = self.baseline
            if b is None:
                raise ValidationError({'baseline': '부분 FAI는 기준 FAI를 골라야 합니다.'})
            if b.item_id != self.item_id:
                raise ValidationError({'baseline': '기준 FAI는 같은 품목이어야 합니다.'})
            if not b.is_approved or b.pk == self.pk:
                raise ValidationError({'baseline': '기준 FAI는 승인된 FAI여야 합니다.'})
        if self.approved_at and self.pk:
            chars = list(self.characteristics.all())
            if not chars:
                raise ValidationError('특성(양식 3)이 하나도 없어 승인할 수 없습니다.')
            if missing := [c.char_no for c in chars if c.ok is None]:
                raise ValidationError(f'판정하지 않은 특성이 있어 승인할 수 없습니다: {", ".join(map(str, missing))}번')

    def save(self, *args, **kwargs):
        if not self.item_rev and self.item_id:
            self.item_rev = self.item.revision_on(self.inspected_on)
        self.clean()
        if self._state.adding:
            return save_numbered(self, _fai_number, r'FAI-\d{6}-\d{3}', lambda: super(FaiReport, self).save(*args, **kwargs))
        super().save(*args, **kwargs)

    def can_load_spec_characteristics(self):
        return not self.is_approved and not self.characteristics.exists()

    @transaction.atomic
    def load_spec_characteristics(self):
        """「검사기준 특성 불러오기」: 품목의 승인된 최신 검사기준서 특성으로 양식 3을 채운다. 특성이 없을 때만."""
        if self.is_approved:
            raise ValidationError(FAI_LOCKED_MSG)
        if self.characteristics.exists():
            raise ValidationError('이미 특성이 있습니다. 불러오기는 특성이 없을 때만 됩니다.')
        specs = [s for t in sorted(InspectionSpec.types_for(self.item)) if (s := InspectionSpec.current(self.item, t))]
        chars = [c for s in specs for c in s.characteristics.order_by('pk')]
        if not chars:
            raise ValidationError('이 품목에 승인된 검사기준서 특성이 없습니다.')
        designator = {'CC': FaiCharacteristic.KC, 'SC': FaiCharacteristic.SPECIAL}
        for no, c in enumerate(chars, 1):
            FaiCharacteristic.objects.create(fai=self, char_no=no, requirement=f'{c.name} {c.spec_text()}', lsl=c.lsl, usl=c.usl,
                                             designator=designator.get(c.special, ''), characteristic=c)
        return len(chars)


def _fai_child_lock(obj):
    if obj.fai.is_approved and not getattr(obj, '_edit_unlocked', False):
        raise ValidationError(FAI_LOCKED_MSG)


class FaiMaterial(models.Model):
    """FAI 양식 2: 자재·특수공정·기능시험 근거(성적서 번호)."""
    KINDS = [('MATERIAL', '자재'), ('SPECIAL', '특수공정'), ('FUNCTION', '기능시험')]

    fai = models.ForeignKey(FaiReport, on_delete=models.CASCADE, related_name='materials', verbose_name='FAI')
    kind = models.CharField('구분', max_length=10, choices=KINDS, default='MATERIAL')
    name = models.CharField('자재·공정명', max_length=200, help_text='예: 알루미늄 6061-T6, 아노다이징')
    spec_no = models.CharField('규격 번호', max_length=100, blank=True)
    partner = models.ForeignKey('core.Partner', on_delete=models.PROTECT, null=True, blank=True, related_name='+',
                                verbose_name='공급처')
    cert_no = models.CharField('성적서 번호', max_length=100, blank=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = 'FAI 자재·특수공정'
        ordering = ['fai', 'pk']

    def __str__(self):
        return f'{self.get_kind_display()} {self.name}'

    def save(self, *args, **kwargs):
        _fai_child_lock(self)
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        _fai_child_lock(self)
        return super().delete(*args, **kwargs)


class FaiCharacteristic(models.Model):
    """FAI 양식 3: 도면 특성 하나의 요구와 실측. 규격과 숫자 측정값이 있으면 자동 판정하고, 불합격이면 부적합(→ LOT 보류)을 한 번 만든다."""
    KC, SPECIAL = 'KC', 'SPECIAL'
    DESIGNATORS = [('', '일반'), (KC, 'KC'), (SPECIAL, '특별특성')]

    fai = models.ForeignKey(FaiReport, on_delete=models.CASCADE, related_name='characteristics', verbose_name='FAI')
    char_no = models.PositiveIntegerField('특성 번호')
    location = models.CharField('도면 위치', max_length=50, blank=True, help_text='예: 시트 1 C3')
    designator = models.CharField('특성 구분', max_length=10, choices=DESIGNATORS, blank=True)
    requirement = models.CharField('요구사항', max_length=200, help_text='도면 치수·공차·주기 그대로')
    lsl = models.DecimalField('하한(LSL)', max_digits=14, decimal_places=5, null=True, blank=True)
    usl = models.DecimalField('상한(USL)', max_digits=14, decimal_places=5, null=True, blank=True)
    result_value = models.CharField('측정 결과', max_length=100, blank=True)
    ok = models.BooleanField('판정', null=True, blank=True, choices=[(True, '합격'), (False, '불합격')],
                             help_text='규격과 숫자 측정값이 있으면 자동 판정. 그 밖은 직접 고른다')
    gauge = models.ForeignKey(Gauge, on_delete=models.PROTECT, null=True, blank=True, related_name='+', verbose_name='계측기')
    nonconformance = models.ForeignKey(Nonconformance, on_delete=models.PROTECT, null=True, blank=True, related_name='+',
                                       verbose_name='부적합')
    characteristic = models.ForeignKey(Characteristic, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                       verbose_name='검사기준 항목')
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = 'FAI 특성'
        ordering = ['fai', 'char_no']

    def __str__(self):
        return f'{self.fai.number} #{self.char_no} {self.requirement}'

    def value(self):
        try:
            v = Decimal(self.result_value.strip())
        except InvalidOperation:
            return None
        return v if v.is_finite() else None

    def clean(self):
        check_limits(self)
        g = self.gauge
        if g and not g.usable_on(self.fai.inspected_on):
            raise ValidationError(f'계측기 {g.number}은(는) 교정 기한({g.next_due})이 지났거나 사용 중지되어 측정에 쓸 수 없습니다.')
        c = self.characteristic
        if g and c and g.fits(c) is False:  # 범위 검사는 단위가 있는 검사기준 항목에 이어진 특성만
            raise ValidationError(f'계측기 {g.number}({g.ranges_text()})로는 {c.name} 규격({c.spec_text()})을 잴 수 없습니다.')

    @transaction.atomic
    def save(self, *args, **kwargs):
        _fai_child_lock(self)
        self.clean()
        v = self.value()
        if v is not None and (self.lsl is not None or self.usl is not None):
            self.ok = (self.lsl is None or v >= self.lsl) and (self.usl is None or v <= self.usl)
        if self.ok is False and self.nonconformance_id is None:
            r = self.fai
            self.nonconformance = Nonconformance.objects.create(
                lot=r.lot, origin='PROCESS', measured_value=f'{self.result_value} (요구 {self.requirement})'[:200],
                special_char={'KC': 'CC', 'SPECIAL': 'SC'}.get(self.designator, ''),
                description=f'초도품 검사 {r.number} 특성 {self.char_no} 불합격: {self.requirement}')
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        _fai_child_lock(self)
        return super().delete(*args, **kwargs)

# ---------- 경영검토 (ISO 9001 9.3) ----------

class ManagementReview(Approvable):
    """경영검토 회의록. 9.3.2 입력은 칸마다 적고, 품질 성과·이전 조치 상태는 등록할 때 비어 있으면 자동 요약(qms/review.py)으로 채운다.
    승인(최고경영자 확인 서명) 뒤 잠긴다. 조치 사항은 승인 뒤에도 완료일을 기록한다."""
    held_on = models.DateField('검토일', default=timezone.localdate)
    period_start = models.DateField('검토 기간 시작')
    period_end = models.DateField('검토 기간 끝')
    chair = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+', verbose_name='의장')
    attendees = models.CharField('참석자', max_length=200)
    prev_actions = models.TextField('이전 경영검토 조치 상태', blank=True, help_text='비워 두면 이전 검토의 조치 사항으로 채웁니다.')
    issues = models.TextField('내·외부 이슈 변화', blank=True)
    customer_feedback = models.TextField('고객 만족·피드백', blank=True)
    performance = models.TextField('품질 성과', blank=True,
                                   help_text='비워 두면 검토 기간의 검사·부적합·클레임·CAPA·심사·공급자·계측기 현황으로 채웁니다.')
    resources = models.TextField('자원의 적절성', blank=True)
    risks = models.TextField('리스크·기회 조치의 효과성', blank=True, help_text='비워 두면 리스크·기회 등록부 현황으로 채웁니다.')
    improvements = models.TextField('개선 기회', blank=True)
    outputs = models.TextField('검토 결과', blank=True, help_text='개선 기회, 품질경영시스템 변경 필요성, 자원 필요성에 대한 결정. 승인 전에 적어야 합니다.')
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '경영검토'
        ordering = ['-held_on', '-pk']

    def __str__(self):
        return f'경영검토 {self.held_on}'

    def clean(self):
        if self.period_start and self.period_end and self.period_start > self.period_end:
            raise ValidationError({'period_end': '검토 기간 끝은 시작보다 앞설 수 없습니다.'})
        if self.approved_at and not self.outputs.strip():
            raise ValidationError('검토 결과를 적어야 승인할 수 있습니다.')

    def save(self, *args, **kwargs):
        self.clean()
        if self._state.adding:
            from . import review
            self.performance = self.performance or review.performance(self.period_start, self.period_end)
            self.prev_actions = self.prev_actions or review.previous_actions(self.held_on)
            self.risks = self.risks or review.risks(self.period_start, self.period_end)
            self.customer_feedback = self.customer_feedback or review.customer_feedback(self.period_start, self.period_end)
        super().save(*args, **kwargs)


class ManagementReviewAction(models.Model):
    review = models.ForeignKey(ManagementReview, on_delete=models.CASCADE, related_name='actions', verbose_name='경영검토')
    task = models.CharField('할 일', max_length=200)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+', verbose_name='담당자')
    due_date = models.DateField('기한')
    done_on = models.DateField('완료일', null=True, blank=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '경영검토 조치'
        ordering = ['due_date', 'pk']

    def __str__(self):
        return self.task


# ---------- 리스크·기회 등록부 (ISO 9001 6.1) ----------

SCALE = [(i, str(i)) for i in range(1, 6)]


def risk_level(score):
    return '높음' if score >= Risk.HIGH else '보통' if score >= 5 else '낮음'


class Risk(models.Model):
    """리스크·기회 등록부. 점수 = 발생가능성 × 영향(1~5). 높은 리스크(12점 이상)는 대응 조치·담당·기한이 있어야 하고,
    완료하려면 조치 뒤 다시 평가(재평가)해야 한다(조치 효과성). 진행 중 요약은 경영검토 「리스크·기회 조치의 효과성」에 자동으로 들어간다."""
    RISK, OPPORTUNITY = 'RISK', 'OPP'
    KIND_CHOICES = [(RISK, '리스크'), (OPPORTUNITY, '기회')]
    HIGH = 12

    kind = models.CharField('구분', max_length=4, choices=KIND_CHOICES, default=RISK)
    title = models.CharField('제목', max_length=200)
    source = models.CharField('출처·이슈', max_length=200, blank=True, help_text='내·외부 이슈, 이해관계자 요구 등')
    description = models.TextField('내용', blank=True)
    department = models.ForeignKey('core.Department', on_delete=models.PROTECT, null=True, blank=True, related_name='+',
                                   verbose_name='관련 부서')
    process = models.CharField('관련 프로세스', max_length=100, blank=True)
    likelihood = models.PositiveSmallIntegerField('발생가능성', choices=SCALE)
    impact = models.PositiveSmallIntegerField('영향', choices=SCALE)
    score = models.PositiveSmallIntegerField('점수', editable=False, default=0)
    action = models.TextField('대응 조치', blank=True)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='+',
                              verbose_name='담당자')
    due_date = models.DateField('기한', null=True, blank=True)
    closed_on = models.DateField('완료일', null=True, blank=True)
    residual_likelihood = models.PositiveSmallIntegerField('재평가 발생가능성', choices=SCALE, null=True, blank=True)
    residual_impact = models.PositiveSmallIntegerField('재평가 영향', choices=SCALE, null=True, blank=True)
    residual_score = models.PositiveSmallIntegerField('재평가 점수', editable=False, null=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '리스크·기회'
        ordering = ['closed_on', '-score', 'due_date', 'pk']

    def __str__(self):
        return f'[{self.get_kind_display()}] {self.title}'

    @property
    def level(self):
        return risk_level(self.score)

    def clean(self):
        for f in ('likelihood', 'impact', 'residual_likelihood', 'residual_impact'):
            v = getattr(self, f)
            if v is not None and not 1 <= v <= 5:
                raise ValidationError({f: '1~5 사이로 적어 주세요.'})
        if self.kind == self.RISK and self.likelihood and self.impact and self.likelihood * self.impact >= self.HIGH \
                and not (self.action.strip() and self.owner_id and self.due_date):
            raise ValidationError(f'점수 {self.HIGH}점 이상 리스크는 대응 조치·담당자·기한을 적어야 합니다.')
        if self.closed_on and not (self.residual_likelihood and self.residual_impact):
            raise ValidationError({'closed_on': '완료하려면 조치 뒤 재평가(발생가능성·영향)를 적어야 합니다.'})

    def save(self, *args, **kwargs):
        self.clean()
        self.score = self.likelihood * self.impact
        self.residual_score = (self.residual_likelihood * self.residual_impact
                               if self.residual_likelihood and self.residual_impact else None)
        super().save(*args, **kwargs)


class QualityObjective(models.Model):
    """품질목표(ISO 9001 6.2). 달성 계획(무엇·자원·담당·기한)이 있어야 하고, 가장 최근 월 실적으로 달성·미달을 판정한다.
    KPI 지표(PPM·1회 합격률(FPY)·부적합 비용·D3 준수율)는 방향·단위를 고정하고, 실적을 비우면 그 달 KPI 값으로 채운다."""
    MANUAL, PPM, FPY, COPQ, D3, OTD = 'MANUAL', 'PPM', 'FPY', 'COPQ', 'D3', 'OTD'
    METRIC_CHOICES = [(MANUAL, '직접 입력'), (PPM, '고객 불량 PPM'), (FPY, '1회 합격률(FPY)'), (COPQ, '부적합 비용'),
                      (D3, 'D3 봉쇄 기한 준수율'), (OTD, '납기 준수율(OTD)')]
    GE, LE = 'GE', 'LE'
    DIRECTION_CHOICES = [(GE, '이상'), (LE, '이하')]
    KPI = {PPM: (LE, 'PPM', 'ppm'), FPY: (GE, '%', 'fpy'), COPQ: (LE, '원', 'copq'), D3: (GE, '%', 'd3_on_time'), OTD: (GE, '%', 'otd')}

    year = models.PositiveSmallIntegerField('연도')
    title = models.CharField('목표', max_length=200)
    department = models.ForeignKey('core.Department', on_delete=models.PROTECT, null=True, blank=True, related_name='+',
                                   verbose_name='부서')
    metric = models.CharField('지표', max_length=6, choices=METRIC_CHOICES, default=MANUAL,
                              help_text='KPI 지표를 고르면 방향·단위가 정해지고, 실적을 비우면 그 달 KPI 값으로 채웁니다.')
    direction = models.CharField('달성 기준', max_length=2, choices=DIRECTION_CHOICES, default=GE)
    target = models.DecimalField('목표값', max_digits=14, decimal_places=2)
    unit = models.CharField('단위', max_length=20, blank=True)
    plan = models.TextField('달성 계획', help_text='무엇을 하고, 어떤 자원으로, 누가, 언제까지')
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+', verbose_name='담당자')
    due_date = models.DateField('기한')
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '품질목표'
        ordering = ['-year', 'pk']

    def __str__(self):
        return f'{self.year} {self.title}'

    def clean(self):
        if not self.plan.strip():
            raise ValidationError({'plan': '달성 계획(무엇·자원·담당·기한)을 적어 주세요.'})

    def save(self, *args, **kwargs):
        self.clean()
        if self.metric in self.KPI:
            self.direction, self.unit, _ = self.KPI[self.metric]
        super().save(*args, **kwargs)

    def met(self, actual):
        return actual >= self.target if self.direction == self.GE else actual <= self.target

    @property
    def latest(self):
        return self.results.order_by('-month').first()

    @property
    def status(self):
        r = self.latest
        return '실적 없음' if r is None else '달성' if self.met(r.actual) else '미달'


class ObjectiveResult(models.Model):
    """품질목표의 월 실적. 달은 첫날로 맞춘다. 실적을 비우면 KPI 지표는 그 달 KPI 값으로 채우고, 값이 없으면 거부한다."""
    objective = models.ForeignKey(QualityObjective, on_delete=models.CASCADE, related_name='results', verbose_name='품질목표')
    month = models.DateField('월')
    actual = models.DecimalField('실적', max_digits=14, decimal_places=2, null=True, blank=True)
    note = models.CharField('비고', max_length=200, blank=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '품질목표 실적'
        ordering = ['objective', 'month']
        constraints = [models.UniqueConstraint(fields=['objective', 'month'], name='objective_result_month')]

    def __str__(self):
        return f'{self.objective} {self.month:%Y-%m}'

    def save(self, *args, **kwargs):
        self.month = self.month.replace(day=1)
        if self.actual is None and self.objective.metric in QualityObjective.KPI:
            from . import kpi  # kpi가 이 모듈을 가져온다
            value = kpi.value(QualityObjective.KPI[self.objective.metric][2], self.month)
            self.actual = None if value is None else Decimal(str(round(value, 2)))
        if self.actual is None:
            raise ValidationError({'actual': '실적을 적어 주세요(이 달 KPI 값이 없습니다).'})
        super().save(*args, **kwargs)


class QualityCost(models.Model):
    """품질비용(COPQ) 한 건. 예방·평가·실패(PAF)로 나눠 월별로 모은다(qms/kpi.py quality_costs).
    부적합 기록의 실패비용은 내부 실패에 자동으로 더하므로 여기에 다시 적지 않는다."""
    PREVENTION, APPRAISAL, INTERNAL, CLAIM, FREIGHT, EXTERNAL = 'PREVENTION', 'APPRAISAL', 'INTERNAL', 'CLAIM', 'FREIGHT', 'EXTERNAL'
    KINDS = [(PREVENTION, '예방(교육·품질계획·FMEA)'), (APPRAISAL, '평가(검사·시험·교정)'),
             (INTERNAL, '내부 실패(부적합 외 폐기·재작업·선별)'), (CLAIM, '외부 실패: 클레임 보상·반품'),
             (FREIGHT, '외부 실패: 특별 운송'), (EXTERNAL, '외부 실패: 기타')]

    occurred_on = models.DateField('발생일', default=timezone.localdate)
    kind = models.CharField('구분', max_length=12, choices=KINDS)
    amount = models.DecimalField('금액(원)', max_digits=14, decimal_places=0)
    description = models.CharField('내용', max_length=200)
    claim = models.ForeignKey('CustomerClaim', on_delete=models.PROTECT, null=True, blank=True, related_name='costs',
                              verbose_name='고객 클레임')
    shipment = models.ForeignKey('core.Shipment', on_delete=models.PROTECT, null=True, blank=True, related_name='+',
                                 verbose_name='출하', help_text='특별 운송이면 그 출하')
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '품질비용(COPQ)'
        ordering = ['-occurred_on', '-pk']

    def __str__(self):
        return f'{self.occurred_on} · {self.get_kind_display()} · {self.amount:,.0f}원'

    def clean(self):
        if self.amount is not None and self.amount <= 0:
            raise ValidationError({'amount': '금액은 0보다 커야 합니다.'})

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)


# ---------- 교육·역량 (ISO 9001 7.2, IATF 16949 7.2.1~7.2.4) ----------

class Training(models.Model):
    """교육 실시 기록. 참석자와 평가 점수는 하위 표(참석자)로 남긴다. 검사원 자격은 Qualification이 따로 맡는다."""
    JOB, QUALITY, SAFETY, OUTSIDE = 'JOB', 'QUALITY', 'SAFETY', 'OUTSIDE'
    KIND_CHOICES = [(JOB, '직무(OJT)'), (QUALITY, '품질'), (SAFETY, '안전'), (OUTSIDE, '외부 교육')]

    title = models.CharField('교육명', max_length=200)
    kind = models.CharField('구분', max_length=8, choices=KIND_CHOICES, default=JOB)
    held_on = models.DateField('실시일')
    hours = models.DecimalField('시간', max_digits=5, decimal_places=1)
    trainer = models.CharField('강사', max_length=100)
    content = models.TextField('내용', blank=True)
    record = models.FileField('교육 자료', upload_to='training/%Y/', blank=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '교육'
        ordering = ['-held_on', '-pk']

    def __str__(self):
        return f'{self.held_on} {self.title}'


class TrainingAttendance(models.Model):
    """교육 참석자와 평가(점수 0~100, 합격·불합격). 평가가 없는 교육은 점수를 비운다."""
    PASS, FAIL = 'PASS', 'FAIL'
    RESULT_CHOICES = [(PASS, '합격'), (FAIL, '불합격')]

    training = models.ForeignKey(Training, on_delete=models.CASCADE, related_name='attendees', verbose_name='교육')
    employee = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+', verbose_name='참석자')
    score = models.PositiveSmallIntegerField('점수', null=True, blank=True)
    result = models.CharField('평가', max_length=4, choices=RESULT_CHOICES, default=PASS)
    note = models.CharField('비고', max_length=200, blank=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '교육 참석자'
        ordering = ['training', 'pk']
        constraints = [models.UniqueConstraint(fields=['training', 'employee'], name='training_attendee')]

    def __str__(self):
        return f'{self.training} · {self.employee}'

    def clean(self):
        if self.score is not None and not 0 <= self.score <= 100:
            raise ValidationError({'score': '점수는 0~100 사이로 적어 주세요.'})

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)


class Competency(models.Model):
    """역량 평가 한 건(역량 매트릭스의 한 칸). 공정 또는 기술 하나에 대한 수준 1~4(1 교육 중, 2 감독하에 작업, 3 단독 작업,
    4 교육 가능). 같은 사람·같은 칸은 가장 최근 평가가 유효하다. 유효기한이 있으면 30일 전부터 할 일에 띄운다."""
    LEVEL_CHOICES = [(1, '1 교육 중'), (2, '2 감독하에 작업'), (3, '3 단독 작업'), (4, '4 교육 가능')]

    employee = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='competencies',
                                 verbose_name='작업자')
    process = models.ForeignKey('core.Process', on_delete=models.PROTECT, null=True, blank=True, related_name='+',
                                verbose_name='공정')
    skill = models.CharField('기술', max_length=100, blank=True, help_text='공정이 아닌 역량(예: 용접, 지게차, 측정기 사용)')
    level = models.PositiveSmallIntegerField('수준', choices=LEVEL_CHOICES)
    assessed_on = models.DateField('평가일')
    assessor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+', verbose_name='평가자')
    valid_until = models.DateField('유효기한', null=True, blank=True)
    basis = models.CharField('근거', max_length=200, blank=True, help_text='예: OJT 40시간 이수, 실기 평가 합격')
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '역량 평가'
        ordering = ['-assessed_on', '-pk']

    def __str__(self):
        return f'{self.employee} {self.column} 수준 {self.level}'

    @property
    def column(self):
        return self.skill.strip() or (self.process.name if self.process_id else '')

    def clean(self):
        if not (self.process_id or self.skill.strip()):
            raise ValidationError('공정 또는 기술 중 하나를 적어 주세요.')
        if self.level is not None and not 1 <= self.level <= 4:
            raise ValidationError({'level': '수준은 1~4 사이로 적어 주세요.'})

    def save(self, *args, **kwargs):
        self.clean()
        self.skill = self.skill.strip()
        super().save(*args, **kwargs)


# ---------- 보고서 ----------

USER_FIELDS = {'username', 'first_name', 'last_name', 'get_full_name'}
READ_METHODS = {'all', 'first', 'last', 'count', 'exists'}  # 관계 관리자·쿼리셋에서 부를 수 있는 메서드


def _resolve(obj, path):
    """점 경로로 값을 읽는다. 사용자 비밀·개인 자료·쓰기 메서드는 막는다(None)."""
    value = obj
    for attr in path.split('.'):
        if attr.startswith('_') or attr == 'password' or isinstance(value, AbstractBaseUser) and attr not in USER_FIELDS:
            value = None  # 사용자 계정은 이름만 내보낸다 (암호·메일·개인 자료 차단)
            break
        prev, value = value, getattr(value, attr, None) if value is not None else None
        cls = value.model if isinstance(value, (models.Manager, models.QuerySet)) else type(value)
        if getattr(getattr(cls, '_meta', None), 'app_label', None) in PRIVATE_APPS and not isinstance(value, AbstractBaseUser):
            value = None  # 증적 기록 등으로 급여·연차·인증 기록에 닿으면 비운다 (사용자 이름은 위 규칙으로)
            break
        if callable(value) and not isinstance(value, models.Manager):  # 관계 관리자 자체는 호출하지 않는다
            # 읽기 전용만 호출한다: save·delete·update 등이 보고서 출력으로 기록을 바꾸지 못하게
            safe = (isinstance(prev, (models.Manager, models.QuerySet)) and attr in READ_METHODS
                    or isinstance(prev, models.Model) and attr.startswith('get_') and attr.endswith('_display')
                    or isinstance(prev, AbstractBaseUser) and attr == 'get_full_name'
                    or getattr(value, 'report_safe', False))
            value = value() if safe else None
    return value


def _cell_value(value):
    if isinstance(value, datetime.datetime):
        value = timezone.localtime(value).replace(tzinfo=None)  # 엑셀은 시간대를 저장하지 못한다
    return '' if value is None else value


def _as_text(cell):
    if isinstance(cell.value, str) and cell.value.startswith('='):
        cell.data_type = 's'  # 사용자가 쓴 글이 수식으로 실행되지 않게 한다(core/export.py _put과 같은 방식)


class ExcelTemplate(models.Model):
    """고객사 엑셀 양식에 값을 채운다. 양식이 바뀌면 매핑만 고친다."""
    name = models.CharField('양식 이름', max_length=100)
    target = models.ForeignKey(ContentType, on_delete=models.PROTECT, verbose_name='대상 기록',
                               limit_choices_to=~models.Q(app_label__in=PRIVATE_APPS))
    file = models.FileField('엑셀 양식', upload_to='templates/')
    mapping = models.JSONField('셀 매핑', help_text='예: {"B3": "number", "B4": "lot.number", "Sheet2!C5": "d4_root_cause"}. '
                                '여러 줄: {"A12:rows": {"path": "characteristics", "cols": {"A": "name", "B": "lsl"}}}')
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '엑셀 보고서 양식'

    def __str__(self):
        return self.name

    def fill(self, obj):
        from io import BytesIO

        from openpyxl import load_workbook
        from openpyxl.utils import column_index_from_string
        wb = load_workbook(self.file.path)
        for cell, path in self.mapping.items():
            sheet, _, ref = cell.rpartition('!')
            if ref.endswith(':rows'):  # 여러 줄: 관계의 각 행을 지정 셀부터 아래로, 열마다 경로를 읽어 채운다
                ws = wb[sheet] if sheet else wb.active
                rows = _resolve(obj, path['path'])
                rows = rows.all() if isinstance(rows, models.Manager) else rows if isinstance(rows, (models.QuerySet, list, tuple)) else []
                top = ws[ref[:-5]]
                for i, row in enumerate(rows):
                    for col, col_path in path['cols'].items():
                        v = _resolve(row, col_path)
                        _as_text(ws.cell(row=top.row + i, column=column_index_from_string(col), value=_cell_value(v)))
                continue
            value = _resolve(obj, path)
            ws = wb[sheet] if sheet else wb.active
            if isinstance(value, list):  # 표(예: coa_rows)는 지정 셀부터 오른쪽·아래로 채운다
                top = ws[ref]
                for i, row in enumerate(value):
                    for j, v in enumerate(row):
                        ws.cell(row=top.row + i, column=top.column + j, value=v)
                continue
            ws[ref] = _cell_value(value)
            _as_text(ws[ref])
        out = BytesIO()
        wb.save(out)
        return out.getvalue()


# ---------- 현장 메모 ----------

class Memo(models.Model):
    """심사원·감독관·고객의 말을 그 자리에서 관련 기록에 남긴다. 대상이 비면 '미분류'."""
    SPEAKERS = [('AUDITOR', '심사원'), ('INSPECTOR', '감독관'), ('CUSTOMER', '고객'), ('INTERNAL', '내부'), ('OTHER', '기타')]

    body = models.TextField('내용')
    speaker_kind = models.CharField('말한 사람', max_length=10, choices=SPEAKERS, default='AUDITOR')
    speaker_name = models.CharField('이름', max_length=100, blank=True)
    content_type = models.ForeignKey(ContentType, on_delete=models.PROTECT, null=True, blank=True, verbose_name='대상 기록 종류')
    object_id = models.PositiveIntegerField('대상 기록 ID', null=True, blank=True)
    target = GenericForeignKey('content_type', 'object_id')
    audit = models.ForeignKey(InternalAudit, on_delete=models.SET_NULL, null=True, blank=True, related_name='memos',
                              verbose_name='심사')
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+', verbose_name='작성자')
    created_at = models.DateTimeField('작성 일시', default=timezone.now)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '현장 메모'
        ordering = ['created_at']
        indexes = [models.Index(fields=['content_type', 'object_id'])]

    def __str__(self):
        return f'{self.get_speaker_kind_display()}: {self.body[:40]}'


class MemoPhoto(models.Model):
    memo = models.ForeignKey(Memo, on_delete=models.CASCADE, related_name='photos', verbose_name='메모')
    file = models.FileField('사진', upload_to='memo/%Y/', validators=[validate_photo])
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '메모 사진'


class DashboardLayout(models.Model):
    """사용자별 첫 화면 위젯 배치. [{'key': 위젯 키, 'size': 'normal'|'wide'}] 순서대로 그린다."""
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, verbose_name='사용자')
    widgets = models.JSONField('위젯 배치', default=list)

    class Meta:
        verbose_name = verbose_name_plural = '대시보드 배치'


# ---------- 고객만족 (ISO 9001 9.1.2, IATF 16949 9.1.2.1) ----------

class CustomerSatisfaction(models.Model):
    """고객 만족도 평가 한 건(설문·고객 평가표·면담). 점수는 100점 만점, 세부 점수는 선택."""
    SURVEY, SCORECARD, MEETING = 'SURVEY', 'SCORECARD', 'MEETING'
    SOURCE_CHOICES = [(SURVEY, '고객 설문'), (SCORECARD, '고객 평가표'), (MEETING, '면담·방문')]
    SCORES = ('score', 'quality', 'delivery', 'response')

    partner = models.ForeignKey('core.Partner', on_delete=models.PROTECT, related_name='satisfactions',
                                limit_choices_to={'is_customer': True}, verbose_name='고객사')
    surveyed_on = models.DateField('평가일', default=timezone.localdate)
    source = models.CharField('출처', max_length=10, choices=SOURCE_CHOICES, default=SURVEY)
    score = models.DecimalField('종합 점수', max_digits=4, decimal_places=1, help_text='100점 만점')
    quality = models.DecimalField('품질 점수', max_digits=4, decimal_places=1, null=True, blank=True)
    delivery = models.DecimalField('납기 점수', max_digits=4, decimal_places=1, null=True, blank=True)
    response = models.DecimalField('대응 점수', max_digits=4, decimal_places=1, null=True, blank=True)
    comment = models.TextField('고객 의견', blank=True)
    history = HistoricalRecords()

    class Meta:
        verbose_name = verbose_name_plural = '고객 만족도'
        ordering = ['-surveyed_on', '-pk']

    def __str__(self):
        return f'{self.partner} {self.surveyed_on} {self.score}점'

    def clean(self):
        if self.partner_id and not self.partner.is_customer:
            raise ValidationError({'partner': '고객사인 거래처만 고를 수 있습니다.'})
        for f in self.SCORES:
            v = getattr(self, f)
            if v is not None and not 0 <= v <= 100:
                raise ValidationError({f: '점수는 0~100입니다.'})

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)
