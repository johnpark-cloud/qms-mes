"""기록 설명서: 모델 하나를 새 기록 화면(/app/r/<app>/<model>/<id>)으로 여는 데 필요한 것을 모은다(REC-01).

설명서를 SPECS에 등록하면 records API·기록 화면·record_url 링크가 함께 따라온다. 등록되지 않은 모델은 404.
core는 qms 모델을 import하지 않는다('app.model' 라벨만). 삭제·잠금 규칙은 core/records.py에 있다(건드리지 않는다).
"""
import datetime
import decimal
import json
from typing import Callable, NamedTuple

from django.apps import apps
from django.contrib.auth.base_user import AbstractBaseUser
from django.contrib.contenttypes.fields import GenericForeignKey
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

ALL = ('all', '전체', None)


class Child(NamedTuple):
    accessor: str  # 역참조 이름(예: 'revisions')
    label: str
    fields: tuple
    order: tuple = ('-pk',)
    inline: tuple = ()  # 표에서 바로 고치는 칸(하위 기록 설명서 edit의 일부). 「결과 저장」으로 여러 줄을 한 번에 저장


class Spec(NamedTuple):
    fields: tuple  # 상세 칸(모델 필드 또는 속성 이름)
    columns: tuple  # 목록 열
    search: tuple = ()  # 목록 검색(icontains)
    tabs: tuple = (ALL,)  # (키, 이름, qs → qs). 첫 탭이 기본
    children: tuple = ()
    side: tuple = ('relations', 'memo', 'files', 'history')
    order: tuple = ('-pk',)
    # 기록 화면에서 고칠 수 있는 칸(fields의 부분집합, 외래키 가능). 서명·처분·보류 인터록 칸, 자동 번호, 붙어 있는 부모(문서·심사·PPAP 등),
    # 출하·실적의 LOT(보류 인터록), 정체를 바꾸는 칸(LOT·작업지시의 품번, 코드값·부서·거래처 코드), 파일·JSON 칸은 넣지 않는다. 규칙은 모델 clean/save가 막는다
    edit: tuple = ()
    sign: tuple = ()  # 이 기록에서만 서명 칸인 것(SIGN_FIELDS에 더한다)
    close: bool = False  # 「종결」 버튼(POST …/close/): 서버가 종결일을 넣고 모델 clean 규칙이 막는다(REC-09)
    lock_parent: str = ''  # 이 부모가 승인되면 잠긴다(예: PPAP 요소). 기록 화면에서는 시스템 관리자도 못 고친다(REC-10)
    create: tuple = ()  # 기록 화면 「새로 만들기」 칸(외래키 가능). 비면 관리 화면 추가 폼. 규칙은 모델 clean/save가 막는다
    hidden: tuple = ()  # create 중 화면에 안 보이고 주소(?키=값)로만 채우는 칸(예: CAPA 출처 기록)
    groups: tuple = ()  # (이름, 예/아니오 칸들): 한 줄에 체크 상자로 모아 보인다
    ack: bool = False  # 「열람 확인」 버튼(POST …/ack/): 승인된 기록을 읽었다는 본인 기록(qms.DocumentRead), 하위 표 reads
    overdue: str = ''  # 기한 지난 미완료 건의 탭 키: 목록 API가 그 건수를 「overdue」로 주고, 한눈에 보기 카드가 「지연 N」으로 먼저 보인다
    content: bool = False  # 문서 내용(절·표) 구역: 개정은 sections 칸, 문서는 최신 개정의 내용을 읽기로 보인다
    body: str = ''  # 긴 본문 칸: 칸 표가 아니라 아래 「본문」 구역(편집·이전 개정과 비교, 모델 previous), 양식지 본문(W7)
    sections: tuple = ()  # (구역 이름, 칸들): 기록 화면을 구역 카드로 나눈다. 빠진 칸은 「기타」, 비면 「기본 정보」 하나(P1)
    # (모델 메서드 이름, 버튼 이름): 기록 화면 버튼(POST …/action/<이름>/). change_ 권한, 잠긴 기록에는 안 보인다.
    # 모델에 can_<이름>()이 있으면 그것이 참일 때만 보인다. 규칙은 메서드가 ValidationError로 막는다
    actions: tuple = ()


# 승인 서명·판정 경로로만 바뀌는 칸. 범용 저장(PATCH)은 이 칸을 받지 않는다(REC-06).
# 보류 해제는 처분으로만, 종결은 「종결」 API로만 바뀐다(REC-08·09). 기록별 서명 칸은 설명서 sign에 둔다
SIGN_FIELDS = frozenset({'approved_by', 'approved_at', 'judgment', 'result', 'decided_by', 'decided_at', 'closed_at',
                         'released_at'})
# verbose_name이 없는 모델 칸·속성의 화면 이름 (마이그레이션 없이)
LABELS = {'core.downtime': {'duration_min': '정지 시간(분)'},
          'core.hold': {'lot': 'LOT', 'nonconformance': '부적합', 'created_at': '보류 일시', 'released_at': '해제 일시'},
          'qms.capa': {'source_record': '출처 기록', 'status': '상태'},
          'qms.risk': {'level': '등급'},
          'qms.fmeaaction': {'before_ap': '조치 전 AP', 'after_ap': '재평가 AP'},
          'qms.lpaaudit': {'next_due': '다음 감사 기한', 'ng_count': 'NG', 'unanswered': '미확인'},
          'core.salesorder': {'status': '상태', 'total_qty': '수량', 'due': '납기일'},
          'core.salesorderline': {'due': '납기', 'shipped_qty': '출하 수량', 'otd': '납기 준수'},
          'core.purchaseorder': {'status': '상태'},
          'core.purchaseorderline': {'received_qty': '입고 수량'},
          'core.lot': {'incoming_result': '수입검사', 'item_revision': '품목 개정', 'on_hand': '재고 잔량'},
          'core.engineeringchange': {'first_article_state': '초품(FAI) 합격'},
          'qms.document': {'status': '상태', 'next_review_on': '다음 검토일'},
          'qms.qualityobjective': {'status': '상태'},
          'qms.customerclaim': {'current_step': '현재 단계', 'containment_due': '봉쇄(D3) 기한', 'root_cause_due': '원인(D4) 기한',
                                'corrective_due': '대책(D5) 기한', 'closure_due': '종결(D8) 기한', 'step_status': '단계별 기한',
                                'delay': '지연'},
          'qms.changerequest': {'first_article_state': '초품 합격'},
          'qms.ppapelement': {'record': '증적 기록'},
          'qms.faireport': {'result_text': '결과'},
          'qms.evidence': {'record': '증적 기록'},
          'core.workorder': {'progress': '진도율(%)'},
          'core.shipment': {'outgoing_result': '출하검사'}}


# 여러 줄 표 칸(JSON 목록): 열 (키, 이름). 기록 화면에서 줄을 더하고 뺀다. 검사는 모델 clean이 한다
# 증적 기록으로 고를 수 있는 기록(W4) → 품목을 가리키는 경로. 개인·인증 기록은 넣지 않는다.
EVIDENCE_RECORDS = {'qms.controlplan': 'item', 'qms.inspectionspec': 'item', 'qms.inspection': 'lot__item',
                    'qms.changerequest': 'item'}
EVIDENCE_LIMIT = 50  # 종류마다 최근 기록만 고를 수 있게 보인다

# 승인 서명만 넣는 선택지: 수정 드롭다운에서 뺀다(모델 clean도 막는다)
SIGN_CHOICES = {'qms.changerequest': {'stage': {'APPROVED'}},
                'core.nonconformance': {'origin': {'OUTGOING', 'CLAIM', 'RETURN'}}}  # 옛 값은 보이기만, 새로 고르지 않는다


def _ncr(qs):
    return qs.exclude(origin__in=('CLAIM', 'RETURN'))
# 양식지 끝에 변경 이력(simple-history)을 「개정 이력」 표로 붙이는 기록
HISTORY_DOCS = {'qms.changerequest'}

ROWS = {'core.partner': {'contacts': (('role', '업무'), ('name', '이름'), ('phone', '전화'), ('email', '이메일'))}}


def rows_cols(obj, name):
    """표로 고치는 JSON 칸의 열 정의. 열은 (키, 이름) 또는 (키, 이름, 선택지)."""
    label = obj._meta.label_lower
    if label == 'qms.gauge' and name == 'ranges':
        from qms.models import GAUGE_RANGE_COLUMNS  # core 위쪽에서 qms를 불러오지 않도록 늦게 부른다
        return GAUGE_RANGE_COLUMNS
    return ROWS.get(label, {}).get(name)


# 기한 칸: 기록 화면에 남은 날수(D-day)를 붙인다. 종결·완료·폐기·사용 안 함인 기록에는 붙이지 않는다.
# 고객 클레임 단계 기한(D3~D5)은 단계별 기한 칸이 따로 보여 주므로 종결 기한만 넣는다
DUE_NAMES = frozenset({'due_date', 'valid_until', 'next_due', 'next_pm', 'closure_due', 'next_review_on'})


def due_of(obj, name):
    """기한까지 남은 날수(지났으면 음수). 기한 칸이 아니거나 끝난 기록이면 None."""
    if name not in DUE_NAMES or getattr(obj, 'closed_at', None) or getattr(obj, 'active', True) is False             or getattr(obj, 'status', None) in ('DONE', 'SCRAPPED'):
        return None
    v = getattr(obj, name, None)
    if not isinstance(v, datetime.date) or isinstance(v, datetime.datetime):
        return None
    return (v - _today()).days


def sections_of(spec, keys):
    """기록 화면 구역 [{label, keys}]: 설명서 순서, 화면에 있는 칸만, 남은 칸은 「기타」(구역이 없으면 「기본 정보」)."""
    out, seen = [], set()
    for label, names in spec.sections:
        ks = [k for k in names if k in keys]
        seen.update(ks)
        if ks:
            out.append({'label': label, 'keys': ks})
    rest = [k for k in keys if k not in seen]
    if rest:
        out.append({'label': '기타' if out else '기본 정보', 'keys': rest})
    return out


def groups_of(spec):
    return [{'label': label, 'keys': list(keys)} for label, keys in spec.groups]


def sign_fields(spec):
    return SIGN_FIELDS | set(spec.sign)


def _today():
    return timezone.localdate()


def _open_lines():
    return apps.get_model('core', 'SalesOrderLine').open_lines()


def _open_po_lines():
    return apps.get_model('core', 'PurchaseOrderLine').open_lines()


def _recalls():
    from qms.due import document_recalls  # qms.due가 모델을 불러오므로 늦게 부른다
    return document_recalls()


SPECS = {
    # 문서 체계(로드맵 B, ISO 9001 7.5): 상태·다음 검토일은 모델 계산. 외부 문서 발행처·양식 보존 기간·상위 문서 순환은 Document.clean
    'qms.document': Spec(
        content=True,
        sections=(('문서', ('number', 'title', 'level', 'doc_type', 'parent', 'status', 'current_revision')),
                  ('관리', ('department', 'owner', 'review_months', 'next_review_on', 'retention_years', 'obsoleted_on')),
                  ('외부 문서', ('issuer', 'ext_version'))),
        fields=('number', 'title', 'level', 'doc_type', 'parent', 'status', 'current_revision', 'department', 'owner',
                'review_months', 'next_review_on', 'retention_years', 'obsoleted_on', 'issuer', 'ext_version'),
        columns=('number', 'title', 'level', 'department', 'status', 'next_review_on'),
        search=('number', 'title', 'doc_type', 'department__name', 'issuer'),
        # shortcut: 다음 검토일은 계산 속성이라 파이썬으로 거른다. 문서가 수천 건이 되면 검토일 칸을 저장하도록 바꾼다
        tabs=(('active', '사용', lambda qs: qs.filter(obsoleted_on__isnull=True)),
              ('late', '검토 지연', lambda qs: qs.filter(pk__in=[d.pk for d in qs.filter(obsoleted_on__isnull=True)
                                                              if d.next_review_on and d.next_review_on < _today()])), ALL,
              ('obsolete', '폐기', lambda qs: qs.filter(obsoleted_on__isnull=False))),
        overdue='late',
        children=(Child('revisions', '개정 이력', ('revision', 'change_note', 'approved_at', 'effective_on', 'file'), ('-created_at', '-pk')),
                  Child('forms', '입력·출력 양식', ('code', 'name', 'direction', 'target'), ('direction', 'sort', 'code')),
                  Child('subdocuments', '하위 문서', ('number', 'title', 'level'), ('number',)),
                  Child('clause_links', '관련 규격 조항', ('clause', 'note'), ('clause__pk',))),
        order=('number',),
        edit=('number', 'title', 'level', 'doc_type', 'parent', 'department', 'owner', 'review_months', 'retention_years',
              'obsoleted_on', 'issuer', 'ext_version'),
        create=('number', 'title', 'level', 'doc_type', 'parent', 'department', 'owner', 'review_months', 'retention_years',
                'issuer', 'ext_version')),
    'qms.documentform': Spec(
        fields=('document', 'code', 'name', 'direction', 'revision', 'department', 'target', 'sort'),
        columns=('code', 'name', 'direction', 'document', 'department', 'target'),
        search=('code', 'name', 'document__number', 'document__title'),
        tabs=(ALL, ('in', '입력', lambda qs: qs.filter(direction='IN')), ('out', '출력', lambda qs: qs.filter(direction='OUT'))),
        side=('relations', 'files', 'history'),
        order=('document__number', 'direction', 'sort', 'code'),
        edit=('code', 'name', 'direction', 'revision', 'department', 'target', 'sort'),
        create=('document', 'code', 'name', 'direction', 'revision', 'department', 'target', 'sort')),
    'qms.formrecord': Spec(
        fields=('form', 'written_on', 'author', 'values', 'approved_by', 'approved_at'),
        columns=('form', 'written_on', 'author', 'approved_at'),
        search=('form__code', 'form__name'),
        tabs=(ALL, ('draft', '작성 중', lambda qs: qs.filter(approved_at__isnull=True)),
              ('approved', '승인됨', lambda qs: qs.filter(approved_at__isnull=False))),
        order=('-written_on', '-pk')),
    'qms.documentrevision': Spec(
        fields=('document', 'revision', 'file', 'change_note', 'created_at', 'approved_by', 'approved_at', 'effective_on', 'sections', 'body'),
        columns=('document', 'revision', 'created_at', 'approved_at', 'effective_on'),
        search=('document__number', 'document__title', 'revision'),
        tabs=(ALL, ('draft', '초안', lambda qs: qs.filter(approved_at__isnull=True)),
              ('approved', '승인됨', lambda qs: qs.filter(approved_at__isnull=False))),
        side=('relations', 'files', 'history'),
        order=('-created_at', '-pk'),
        children=(Child('reads', '열람 확인', ('user', 'read_at'), ('-read_at', '-pk')),
                  Child('distributions', '배포', ('department', 'user', 'copy_no', 'distributed_on', 'withdrawn_on'), ('distributed_on', 'pk'))),
        edit=('revision', 'change_note', 'effective_on', 'sections', 'body'),
        create=('document', 'revision', 'file', 'change_note', 'effective_on', 'sections', 'body'),
        ack=True, content=True,
        body='body'),
    # 관리본 배포 대장: 승인된 개정만(DocumentDistribution.clean). 새 개정 승인·문서 폐기 뒤 회수 안 한 건 = 회수 필요(qms.due.document_recalls)
    'qms.documentdistribution': Spec(
        fields=('revision', 'department', 'user', 'copy_no', 'distributed_on', 'withdrawn_on'),
        columns=('revision', 'department', 'user', 'copy_no', 'distributed_on', 'withdrawn_on'),
        search=('revision__document__number', 'revision__document__title', 'copy_no', 'department__name', 'user__username'),
        tabs=(('out', '배포 중', lambda qs: qs.filter(withdrawn_on__isnull=True)),
              ('recall', '회수 필요', lambda qs: qs.filter(pk__in=[x.pk for x in _recalls()])), ALL,
              ('withdrawn', '회수됨', lambda qs: qs.filter(withdrawn_on__isnull=False))),
        overdue='recall',
        side=('relations', 'files', 'history'),
        order=('-distributed_on', '-pk'),
        edit=('department', 'user', 'copy_no', 'distributed_on', 'withdrawn_on'),
        create=('revision', 'department', 'user', 'copy_no', 'distributed_on')),
    # 기록 보존 기간(IATF 7.5.3.2.1): 기간이 지나도 자동 삭제하지 않는다
    'qms.retentionrule': Spec(
        fields=('target', 'years', 'basis', 'form', 'disposal'),
        columns=('target', 'years', 'basis', 'form', 'disposal'),
        search=('target', 'basis'),
        side=('relations', 'files', 'history'),
        order=('target',),
        edit=('target', 'years', 'basis', 'form', 'disposal'),
        create=('target', 'years', 'basis', 'form', 'disposal')),
    'qms.gauge': Spec(
        sections=(('기본 정보', ('number', 'name', 'kind', 'maker', 'model_no', 'serial_no', 'asset_code', 'registered_on')),
                  ('측정 범위', ('ranges', 'resolution')),
                  ('관리', ('department', 'location', 'use_place', 'owner', 'active', 'note')),
                  ('교정', ('cal_type', 'cal_agency', 'interval_months', 'last_calibrated', 'next_due', 'certificate'))),
        fields=('number', 'name', 'kind', 'maker', 'model_no', 'serial_no', 'asset_code', 'registered_on', 'ranges', 'resolution',
                'department', 'location', 'use_place', 'owner', 'note', 'cal_type', 'cal_agency', 'interval_months', 'last_calibrated', 'next_due',
                'certificate', 'active'),
        columns=('number', 'name', 'kind', 'measuring_range', 'location', 'last_calibrated', 'next_due', 'active'),
        search=('number', 'name', 'kind', 'maker', 'model_no', 'serial_no', 'asset_code', 'location'),
        # shortcut: 다음 교정 기한은 계산 속성이라 파이썬으로 거른다. 계측기가 수천 대가 되면 기한 칸을 저장하도록 바꾼다
        tabs=(('active', '사용', lambda qs: qs.filter(active=True)),
              ('late', '지연', lambda qs: qs.filter(pk__in=[g.pk for g in qs.filter(active=True) if g.next_due < _today()])), ALL,
              ('inactive', '사용 중지', lambda qs: qs.filter(active=False))),
        overdue='late',
        children=(Child('calibrations', '교정 이력', ('calibrated_on', 'cal_type', 'agency', 'result', 'cert_no', 'certificate', 'note'),
                        ('-calibrated_on', '-pk')),
                  Child('msa_studies', '측정시스템 분석(MSA)', ('performed_on', 'kind', 'characteristic', 'grr_percent', 'ndc', 'result'),
                        ('-performed_on', '-pk'))),
        side=('relations', 'files', 'history'),
        order=('number',),
        # 최근 교정일은 교정 이력(합격)으로 바뀌는 것이 원칙이나, 이력 없이 쓰던 대장을 위해 직접 고치는 칸도 둔다
        edit=('number', 'name', 'kind', 'maker', 'model_no', 'serial_no', 'asset_code', 'registered_on', 'ranges', 'resolution', 'department', 'location',
              'use_place', 'owner', 'note', 'cal_type', 'cal_agency', 'interval_months', 'last_calibrated', 'active'),
        create=('number', 'name', 'kind', 'maker', 'model_no', 'serial_no', 'asset_code', 'registered_on', 'ranges', 'resolution', 'department',
                'location', 'use_place', 'owner', 'note', 'cal_type', 'cal_agency', 'interval_months', 'last_calibrated', 'active')),
    'qms.gaugecalibration': Spec(
        fields=('gauge', 'calibrated_on', 'cal_type', 'agency', 'result', 'cert_no', 'certificate', 'note'),
        columns=('gauge', 'calibrated_on', 'cal_type', 'agency', 'result', 'cert_no'),
        search=('gauge__number', 'gauge__name', 'agency', 'cert_no'),
        tabs=(ALL, ('fail', '불합격', lambda qs: qs.filter(result='FAIL'))),
        side=('relations', 'files', 'history'),
        order=('-calibrated_on', '-pk'),
        # 결과·교정일은 계측기 대장을 바꾸므로 등록 후 고치지 않는다(잘못 넣었으면 새 이력으로 바로잡는다)
        edit=('agency', 'cert_no', 'note'),
        create=('gauge', 'calibrated_on', 'cal_type', 'agency', 'result', 'cert_no', 'note')),
    'qms.msastudy': Spec(
        fields=('gauge', 'characteristic', 'kind', 'performed_on', 'grr_percent', 'ndc', 'result', 'summary', 'data', 'note'),
        columns=('gauge', 'kind', 'characteristic', 'performed_on', 'grr_percent', 'ndc', 'result'),
        search=('gauge__number', 'gauge__name', 'characteristic__name'),
        tabs=(ALL, ('reject', '부적합', lambda qs: qs.filter(result='REJECT')),
              ('conditional', '조건부', lambda qs: qs.filter(result='CONDITIONAL'))),
        side=('relations', 'files', 'history'),
        order=('-performed_on', '-pk'),
        # 계산 결과·판정은 원자료로 정해지므로 등록 후 고치지 않는다(다시 분석하면 새 기록)
        edit=('note',),
        create=('gauge', 'characteristic', 'kind', 'performed_on', 'data', 'grr_percent', 'ndc', 'result', 'note')),
    'qms.qualification': Spec(
        fields=('user', 'inspection_type', 'valid_until', 'basis', 'record'),
        columns=('user', 'inspection_type', 'valid_until', 'basis'),
        search=('user__username', 'user__first_name', 'user__last_name', 'basis'),
        tabs=(('valid', '유효', lambda qs: qs.filter(valid_until__gte=_today())),
              ('soon', '만료 임박', lambda qs: qs.filter(valid_until__gte=_today(),
                                                       valid_until__lte=_today() + datetime.timedelta(days=30))), ALL,
              ('expired', '만료', lambda qs: qs.filter(valid_until__lt=_today()))),
        overdue='expired',
        side=('relations', 'files', 'history'),
        order=('-valid_until', '-pk'),
        edit=('inspection_type', 'valid_until', 'basis', 'user'),
        create=('user', 'inspection_type', 'valid_until', 'basis'),
        sections=(('자격 내용', ('user', 'inspection_type', 'basis')), ('유효·근거', ('valid_until', 'record')))),
    'core.lot': Spec(
        fields=('number', 'item', 'item_revision', 'work_order', 'is_serial', 'qty', 'on_hand', 'supplier', 'supplier_lot', 'partner', 'po_line',
                'created_at'),
        columns=('number', 'item', 'qty', 'supplier', 'supplier_lot', 'created_at'),
        search=('number', 'item__code', 'supplier', 'supplier_lot'),
        tabs=(ALL, ('hold', '보류 중', lambda qs: qs.filter(holds__released_at__isnull=True).distinct())),
        children=(Child('nonconformances', '부적합', ('number', 'defect_type', 'disposition', 'closed_at'), ('-detected_at', '-pk')),
                  Child('holds', '보류', ('nonconformance', 'created_at', 'released_at'), ('-created_at', '-pk')),
                  Child('adjustments', '재고 조정', ('adjusted_at', 'reason', 'qty', 'note'), ('-adjusted_at', '-pk'))),
        order=('-created_at', '-pk'),
        edit=('number', 'is_serial', 'qty', 'supplier', 'supplier_lot', 'work_order', 'partner'),
        create=('number', 'item', 'qty', 'po_line', 'supplier', 'supplier_lot', 'partner', 'work_order', 'is_serial')),
    'core.nonconformance': Spec(
        sections=(('발생', ('number', 'origin', 'lot', 'process', 'detected_by', 'detected_at', 'special_char')),
                  ('불량 내용', ('defect_type', 'defect_qty', 'inspected_qty', 'measured_value', 'description')),
                  ('봉쇄·고객 통보', ('contained_qty', 'sorting_result', 'customer_notify', 'customer_notified_on', 'customer_approval_ref')),
                  ('처분·승인', ('disposition', 'cost', 'capa_required', 'approved_by', 'approved_at', 'closed_at'))),
        fields=('number', 'origin', 'lot', 'process', 'detected_by', 'detected_at', 'defect_type', 'defect_qty', 'inspected_qty',
                'description', 'measured_value', 'special_char', 'contained_qty', 'sorting_result', 'customer_notify',
                'customer_notified_on', 'disposition', 'customer_approval_ref', 'cost', 'capa_required', 'approved_by',
                'approved_at', 'closed_at'),
        columns=('number', 'origin', 'lot', 'defect_type', 'detected_at', 'disposition', 'closed_at'),
        search=('number', 'lot__number', 'description', 'defect_type'),
        # 고객 불만(CLAIM·RETURN)이 LOT 보류용으로 만든 연동 부적합은 VoC 메뉴에서 보고 여기에는 나오지 않는다
        tabs=(('open', '진행', lambda qs: _ncr(qs).filter(closed_at__isnull=True)),
              ('supplier', '공급업체', lambda qs: qs.filter(origin='INCOMING')),
              ('process', '사내 공정', lambda qs: qs.filter(origin__in=('PROCESS', 'OUTGOING'))),
              ('all', '전체', lambda qs: _ncr(qs)),
              ('closed', '종결', lambda qs: _ncr(qs).filter(closed_at__isnull=False))),
        children=(Child('holds', '보류', ('lot', 'created_at', 'released_at'), ('-created_at', '-pk')),
                  Child('photos', '사진', ('caption', 'file', 'uploaded_at'), ('pk',))),
        order=('-detected_at', '-pk'),
        sign=('disposition', 'customer_approval_ref'),  # MRB 처분(rules.dispose_nc)으로만
        # LOT·발견 일시는 보류 인터록 칸, 비용은 처분 칸이라 넣지 않는다 (종결 뒤에는 모델이 막는다)
        edit=('origin', 'defect_type', 'defect_qty', 'inspected_qty', 'description', 'measured_value', 'special_char',
              'contained_qty', 'sorting_result', 'customer_notify', 'customer_notified_on', 'process', 'detected_by', 'capa_required')),
    'core.hold': Spec(  # 읽기 전용: 부적합 등록으로 생기고 처분으로만 풀린다
        fields=('lot', 'nonconformance', 'created_at', 'released_at'),
        columns=('lot', 'nonconformance', 'created_at', 'released_at'),
        search=('lot__number', 'nonconformance__number'),
        tabs=(('active', '보류 중', lambda qs: qs.filter(released_at__isnull=True)), ALL,
              ('released', '해제', lambda qs: qs.filter(released_at__isnull=False))),
        side=('relations', 'history'),
        order=('-created_at', '-pk')),
    # 외래키(담당자·확인자·LOT·부적합·거래처·품번)·날짜시간·비어 있을 수 있는 예/아니오(CAPA 유효성)는 관리 화면에서
    'qms.capa': Spec(
        sections=(('개요', ('number', 'title', 'source', 'source_record', 'status', 'owner', 'due_date')),
                  ('원인·조치', ('root_cause', 'action', 'done_at')),
                  ('효과 검증', ('effective', 'verified_at', 'verified_by', 'verification_note', 'closed_at'))),
        fields=('number', 'title', 'source', 'source_record', 'status', 'owner', 'due_date', 'root_cause', 'action', 'done_at',
                'effective', 'verified_at', 'verified_by', 'verification_note', 'closed_at'),
        columns=('number', 'title', 'source', 'owner', 'due_date', 'closed_at'),
        search=('number', 'title', 'root_cause', 'action'),
        tabs=(('open', '진행', lambda qs: qs.filter(closed_at__isnull=True)),
              ('late', '지연', lambda qs: qs.filter(closed_at__isnull=True, done_at__isnull=True, due_date__lt=_today())), ALL,  # 상태 「기한 초과」
              ('closed', '종결', lambda qs: qs.filter(closed_at__isnull=False))),
        overdue='late',
        edit=('title', 'source', 'root_cause', 'action', 'due_date', 'done_at', 'verified_at', 'verification_note', 'owner', 'effective', 'verified_by'),
        close=True,
        create=('title', 'source', 'owner', 'due_date', 'action', 'root_cause', 'source_type', 'source_id'),
        hidden=('source_type', 'source_id')),
    'qms.customerclaim': Spec(
        sections=(('접수', ('number', 'customer', 'partner', 'lot', 'received_at', 'defect_qty', 'nonconformance', 'description')),
                  ('진행·기한', ('current_step', 'delay', 'containment_due', 'root_cause_due', 'corrective_due', 'closure_due', 'step_status')),
                  ('8D', ('d1_team', 'd2_problem', 'd3_containment', 'd4_root_cause', 'd5_corrective', 'd6_verification',
                          'd7_prevention', 'd8_closure', 'closed_at'))),
        fields=('number', 'customer', 'partner', 'lot', 'description', 'defect_qty', 'received_at', 'nonconformance',
                'current_step', 'delay', 'containment_due', 'root_cause_due', 'corrective_due', 'closure_due', 'step_status', 'd1_team', 'd2_problem', 'd3_containment', 'd4_root_cause',
                'd5_corrective', 'd6_verification', 'd7_prevention', 'd8_closure', 'closed_at'),
        columns=('number', 'customer', 'lot', 'received_at', 'current_step', 'delay', 'closed_at'),
        search=('number', 'customer', 'lot__number'),
        # shortcut: 단계 기한은 고객 규칙으로 계산하므로 파이썬으로 거른다(진행 중 클레임만). 수천 건이 되면 기한 칸을 저장한다
        tabs=(('open', '진행', lambda qs: qs.filter(closed_at__isnull=True)),
              ('late', '지연', lambda qs: qs.filter(pk__in=[c.pk for c in qs.filter(closed_at__isnull=True) if c.delay])), ALL,
              ('closed', '종결', lambda qs: qs.filter(closed_at__isnull=False))),
        overdue='late',
        order=('-received_at', '-pk'),
        edit=('customer', 'description', 'defect_qty', 'd1_team', 'd2_problem', 'd3_containment', 'd4_root_cause',
              'd5_corrective', 'd6_verification', 'd7_prevention', 'd8_closure', 'partner', 'lot', 'received_at'),
        close=True,
        create=('number', 'customer', 'partner', 'lot', 'description', 'defect_qty', 'received_at')),
    'qms.customerrule': Spec(
        fields=('customer', 'partner', 'containment_hours', 'root_cause_days', 'corrective_days', 'closure_days'),
        columns=('customer', 'containment_hours', 'root_cause_days', 'corrective_days', 'closure_days'),
        search=('customer',),
        side=('relations', 'history'),
        order=('customer',),
        edit=('customer', 'containment_hours', 'root_cause_days', 'corrective_days', 'closure_days', 'partner'),
        create=('customer', 'partner', 'containment_hours', 'root_cause_days', 'corrective_days', 'closure_days')),
    'qms.scar': Spec(
        fields=('number', 'supplier', 'partner', 'lot', 'nonconformance', 'request', 'issued_at', 'response_due', 'response',
                'responded_at', 'closed_at'),
        columns=('number', 'supplier', 'lot', 'issued_at', 'response_due', 'responded_at', 'closed_at'),
        search=('number', 'supplier', 'lot__number'),
        tabs=(('open', '진행', lambda qs: qs.filter(closed_at__isnull=True)),
              ('late', '지연', lambda qs: qs.filter(closed_at__isnull=True, responded_at__isnull=True, response_due__lt=_today())), ALL,
              ('closed', '종결', lambda qs: qs.filter(closed_at__isnull=False))),
        overdue='late',
        order=('-issued_at', '-pk'),
        edit=('supplier', 'request', 'issued_at', 'response_due', 'response', 'responded_at', 'partner', 'lot', 'nonconformance'),
        close=True,
        create=('number', 'supplier', 'partner', 'lot', 'nonconformance', 'request', 'issued_at', 'response_due')),
    'qms.changerequest': Spec(  # 출하 차단(초품 합격 전)은 Shipment.clean 그대로. 단계·고객 승인 규칙은 ChangeRequest.clean(W6)
        sections=(('변경 내용', ('number', 'item', 'category', 'stage', 'effective_at', 'first_article_state', 'description')),
                  ('고객 통보·승인', ('customer_notice', 'customer_status', 'customer_approval_ref')),
                  ('검토·승인', ('reviewer', 'reviewed_at', 'review_comment', 'approved_by', 'approved_at'))),
        fields=('number', 'item', 'category', 'stage', 'effective_at', 'description', 'customer_notice', 'customer_status',
                'customer_approval_ref', 'reviewer', 'reviewed_at', 'review_comment', 'approved_by', 'approved_at',
                'first_article_state'),
        columns=('number', 'item', 'category', 'stage', 'customer_status', 'effective_at', 'approved_at'),
        search=('number', 'item__code', 'description'),
        tabs=(ALL, ('draft', '진행 중', lambda qs: qs.filter(approved_at__isnull=True).exclude(stage__in=('HOLD', 'REJECTED'))),
              ('hold', '보류·반려', lambda qs: qs.filter(approved_at__isnull=True, stage__in=('HOLD', 'REJECTED'))),
              ('approved', '승인됨', lambda qs: qs.filter(approved_at__isnull=False))),
        order=('-effective_at', '-pk'),
        edit=('category', 'stage', 'description', 'customer_notice', 'customer_status', 'customer_approval_ref', 'item',
              'effective_at', 'reviewer', 'reviewed_at', 'review_comment'),
        create=('number', 'item', 'category', 'description', 'customer_notice', 'customer_approval_ref', 'effective_at',
                'reviewer')),
    'core.engineeringchange': Spec(  # 개정 채번·시행일·BOM 스냅숏은 EngineeringChange.clean/save. 초품 미확인은 경고만(_notices)
        sections=(('변경 내용', ('number', 'item', 'revision', 'drawing_no', 'reason', 'description')),
                  ('시행·초품', ('effective_on', 'first_article_state', 'bom_snapshot')),
                  ('승인', ('created_at', 'approved_by', 'approved_at'))),
        fields=('number', 'item', 'revision', 'drawing_no', 'reason', 'description', 'effective_on', 'first_article_state',
                'bom_snapshot', 'created_at', 'approved_by', 'approved_at'),
        columns=('number', 'item', 'revision', 'effective_on', 'approved_at'),
        search=('number', 'item__code', 'drawing_no', 'description'),
        tabs=(ALL, ('draft', '작성 중', lambda qs: qs.filter(approved_at__isnull=True)),
              ('approved', '승인됨', lambda qs: qs.filter(approved_at__isnull=False))),
        order=('-created_at', '-pk'),
        edit=('item', 'revision', 'drawing_no', 'reason', 'description', 'effective_on'),
        create=('number', 'item', 'revision', 'drawing_no', 'reason', 'description', 'effective_on')),
    # LPA(계층별 공정 감사): 만들면 체크리스트 질문마다 결과 줄이 생긴다. NG는 즉시 조치 필수(LpaResult.clean). 경고만, 차단 없음
    'qms.lpaaudit': Spec(
        sections=(('감사', ('layer', 'process', 'checklist', 'auditor', 'audited_on', 'next_due')),
                  ('결과', ('ng_count', 'unanswered', 'note'))),
        fields=('layer', 'process', 'checklist', 'auditor', 'audited_on', 'next_due', 'ng_count', 'unanswered', 'note'),
        columns=('audited_on', 'layer', 'process', 'auditor', 'ng_count', 'unanswered'),
        search=('process__name', 'process__code', 'note'),
        tabs=(ALL, ('ng', 'NG 있음', lambda qs: qs.filter(results__ok=False).distinct()),
              ('open', '미확인 있음', lambda qs: qs.filter(results__ok__isnull=True).distinct())),
        children=(Child('results', '질문별 결과', ('item', 'ok', 'action'), ('item__clause', 'pk')),),
        side=('relations', 'files', 'history'),
        order=('-audited_on', '-pk'),
        edit=('auditor', 'audited_on', 'note'),
        create=('layer', 'process', 'checklist', 'auditor', 'audited_on')),
    'qms.lparesult': Spec(
        fields=('audit', 'item', 'ok', 'action'),
        columns=('audit', 'item', 'ok', 'action'),
        search=('action', 'item__requirement'),
        tabs=(ALL, ('ng', 'NG', lambda qs: qs.filter(ok=False)), ('open', '미확인', lambda qs: qs.filter(ok__isnull=True))),
        side=('relations', 'history'),
        order=('audit', 'item__clause', 'pk'),
        edit=('ok', 'action')),
    'qms.internalaudit': Spec(  # 종결 규칙(실시일, CAPA 없는 중·경부적합)은 InternalAudit.clean 그대로
        fields=('name', 'kind', 'supplier', 'scope', 'checklist', 'planned_date', 'auditor', 'auditee', 'auditor_user', 'auditee_dept',
                'performed_at', 'closed_at'),
        columns=('name', 'kind', 'planned_date', 'auditor', 'performed_at', 'closed_at'),
        search=('name', 'auditor', 'auditee'),
        tabs=(('open', '진행', lambda qs: qs.filter(closed_at__isnull=True)),
              ('late', '지연', lambda qs: qs.filter(closed_at__isnull=True, performed_at__isnull=True, planned_date__lt=_today())), ALL,
              ('closed', '종결', lambda qs: qs.filter(closed_at__isnull=False))),
        overdue='late',
        children=(Child('findings', '발견사항', ('clause', 'grade', 'description', 'capa'), ('pk',)),),
        order=('-planned_date', '-pk'),
        edit=('name', 'kind', 'supplier', 'scope', 'planned_date', 'auditor', 'auditee', 'performed_at', 'checklist', 'auditor_user', 'auditee_dept'),
        close=True,
        create=('name', 'kind', 'scope', 'checklist', 'planned_date', 'auditor', 'auditee', 'auditor_user', 'auditee_dept')),
    'qms.auditfinding': Spec(  # CAPA 연결은 「CAPA 만들기」 → Capa.save가 지적에 건다
        fields=('audit', 'clause', 'clause_ref', 'grade', 'description', 'capa'),
        columns=('audit', 'clause', 'grade', 'capa'),
        search=('clause', 'description', 'audit__name'),
        edit=('clause', 'clause_ref', 'grade', 'description', 'capa'),
        create=('audit', 'clause', 'clause_ref', 'grade', 'description')),
    'qms.auditchecklist': Spec(
        fields=('name', 'standard'),
        columns=('name', 'standard'),
        search=('name', 'standard'),
        children=(Child('items', '심사 항목', ('clause', 'requirement'), ('clause', 'pk')),),
        side=('relations', 'files', 'history'),
        order=('name',),
        edit=('name', 'standard'),
        create=('name', 'standard')),
    'qms.audititem': Spec(
        fields=('checklist', 'clause', 'clause_ref', 'requirement'),
        columns=('checklist', 'clause', 'requirement'),
        search=('clause', 'requirement', 'checklist__name'),
        children=(Child('evidences', '증적', ('document', 'record', 'note'), ('pk',)),),
        side=('relations', 'files', 'history'),
        order=('checklist', 'clause'),
        edit=('clause', 'clause_ref', 'requirement'),
        create=('checklist', 'clause', 'clause_ref', 'requirement')),
    # 심사 대응(C1): 규격 → 조항 → 근거 문서. 조항의 증적·지적은 심사 항목·발견사항의 「규격 조항」으로 잇는다
    'qms.standard': Spec(
        fields=('code', 'name', 'kind', 'partner', 'edition_date'),
        columns=('code', 'name', 'kind', 'partner', 'edition_date'),
        search=('code', 'name'),
        children=(Child('clauses', '조항', ('number', 'title', 'applicable', 'owner_dept'), ('sort', 'number')),
                  Child('certificates', '회사 인증서', ('cert_no', 'certifier', 'valid_until', 'file'), ('-valid_until', '-pk'))),
        side=('relations', 'files', 'history'),
        order=('code',),
        edit=('name', 'kind', 'partner', 'edition_date'),
        create=('code', 'name', 'kind', 'partner', 'edition_date')),
    'qms.clause': Spec(
        fields=('standard', 'number', 'title', 'summary', 'applicable', 'exclusion_reason', 'owner_dept', 'sort'),
        columns=('standard', 'number', 'title', 'applicable', 'owner_dept'),
        search=('number', 'title', 'standard__code'),
        children=(Child('documents', '근거 문서', ('document', 'note'), ('pk',)),
                  Child('audit_items', '심사 항목', ('checklist', 'requirement'), ('pk',)),
                  Child('findings', '심사 발견사항', ('audit', 'grade', 'description', 'capa'), ('-pk',))),
        side=('relations', 'files', 'history'),
        order=('standard__code', 'sort', 'number'),
        edit=('title', 'summary', 'applicable', 'exclusion_reason', 'owner_dept', 'sort'),
        create=('standard', 'number', 'title', 'summary', 'applicable', 'exclusion_reason', 'owner_dept', 'sort')),
    'qms.clausedocument': Spec(
        fields=('clause', 'document', 'note'),
        columns=('clause', 'document', 'note'),
        search=('clause__number', 'document__number', 'document__title'),
        side=('relations', 'history'),
        order=('clause__standard__code', 'clause__number'),
        edit=('note',),
        create=('clause', 'document', 'note')),
    # 심사 대응(C2): 갱신하면 새 인증서를 등록한다(옛 것은 이력). 만료 90일 전부터 할 일에 뜬다
    'qms.certificate': Spec(
        fields=('standard', 'certifier', 'cert_no', 'scope', 'issued_on', 'valid_until', 'file', 'note'),
        columns=('standard', 'cert_no', 'certifier', 'valid_until'),
        search=('cert_no', 'certifier', 'standard__code'),
        tabs=(('valid', '유효', lambda qs: qs.filter(valid_until__gte=_today())),
              ('soon', '만료 임박', lambda qs: qs.filter(valid_until__gte=_today(),
                                                       valid_until__lte=_today() + datetime.timedelta(days=90))), ALL,
              ('expired', '만료', lambda qs: qs.filter(valid_until__lt=_today()))),
        overdue='expired',
        side=('relations', 'files', 'history'),
        order=('-valid_until', '-pk'),
        edit=('certifier', 'cert_no', 'scope', 'issued_on', 'valid_until', 'file', 'note'),
        create=('standard', 'certifier', 'cert_no', 'scope', 'issued_on', 'valid_until', 'file', 'note'),
        sections=(('인증 내용', ('standard', 'certifier', 'cert_no', 'scope')), ('유효·파일', ('issued_on', 'valid_until', 'file', 'note')))),
    # 제출일·고객 승인일(PSW 승인 후 기록 칸)은 승인 후 잠금 때문에 승인 뒤에는 관리 화면에서
    'qms.ppapsubmission': Spec(
        fields=('item', 'customer', 'partner', 'level', 'reason', 'due_date', 'submitted_at', 'customer_approved_at',
                'approved_by', 'approved_at'),
        columns=('item', 'customer', 'level', 'due_date', 'submitted_at', 'approved_at'),
        search=('item__code', 'customer', 'reason'),
        tabs=(ALL, ('draft', '초안', lambda qs: qs.filter(approved_at__isnull=True)),
              ('approved', '승인됨', lambda qs: qs.filter(approved_at__isnull=False)),
              ('late', '지연', lambda qs: qs.filter(submitted_at__isnull=True, due_date__lt=_today()))),
        overdue='late',
        children=(Child('elements', 'PPAP 요소', ('number', 'name', 'requirement', 'document', 'record', 'note'), ('number',)),),
        edit=('customer', 'reason', 'due_date', 'submitted_at', 'customer_approved_at', 'item', 'partner', 'level'),
        create=('item', 'customer', 'partner', 'level', 'reason', 'due_date')),
    'qms.ppapelement': Spec(  # 증적 기록(일반 연결)은 EVIDENCE_RECORDS 안에서 고른다(W4)
        fields=('submission', 'number', 'name', 'requirement', 'document', 'record', 'note'),
        columns=('submission', 'number', 'name', 'requirement'),
        search=('name', 'submission__customer', 'submission__item__code'),
        side=('relations', 'history'),
        order=('submission', 'number'),
        edit=('requirement', 'note', 'document', 'record'),
        lock_parent='submission'),
    # 초도품 검사(FAI, AS9102): 양식 1 = 보고서, 양식 2 = 자재·특수공정·기능시험, 양식 3 = 특성. 승인 뒤 자재·특성까지 잠긴다
    'qms.faireport': Spec(
        sections=(('양식 1 부품 정보', ('number', 'item', 'item_rev', 'lot', 'supplier', 'reason', 'kind', 'baseline', 'inspected_on')),
                  ('결과·승인', ('result_text', 'note', 'approved_by', 'approved_at'))),
        fields=('number', 'item', 'item_rev', 'lot', 'supplier', 'reason', 'kind', 'baseline', 'inspected_on', 'result_text', 'note',
                'approved_by', 'approved_at'),
        columns=('number', 'item', 'lot', 'reason', 'kind', 'inspected_on', 'result_text', 'approved_at'),
        search=('number', 'item__code', 'item__name', 'lot__number'),
        tabs=(ALL, ('draft', '초안', lambda qs: qs.filter(approved_at__isnull=True)),
              ('approved', '승인됨', lambda qs: qs.filter(approved_at__isnull=False))),
        children=(Child('materials', '양식 2 자재·특수공정·기능시험', ('kind', 'name', 'spec_no', 'partner', 'cert_no'), ('pk',)),
                  Child('characteristics', '양식 3 특성 검사 결과',
                        ('char_no', 'location', 'designator', 'requirement', 'lsl', 'usl', 'result_value', 'ok', 'gauge', 'nonconformance'),
                        ('char_no', 'pk'), inline=('result_value', 'ok', 'gauge'))),
        edit=('item_rev', 'reason', 'kind', 'supplier', 'baseline', 'inspected_on', 'note'),
        create=('item', 'lot', 'reason', 'kind', 'supplier', 'baseline', 'item_rev', 'inspected_on', 'note'),
        actions=(('load_spec_characteristics', '검사기준 특성 불러오기'),)),
    'qms.faimaterial': Spec(
        fields=('fai', 'kind', 'name', 'spec_no', 'partner', 'cert_no'),
        columns=('fai', 'kind', 'name', 'spec_no', 'partner', 'cert_no'),
        search=('name', 'spec_no', 'cert_no', 'fai__number'),
        side=('relations', 'history'),
        edit=('kind', 'name', 'spec_no', 'partner', 'cert_no'),
        create=('fai', 'kind', 'name', 'spec_no', 'partner', 'cert_no'),
        lock_parent='fai'),
    'qms.faicharacteristic': Spec(
        fields=('fai', 'char_no', 'location', 'designator', 'requirement', 'lsl', 'usl', 'result_value', 'ok', 'gauge',
                'nonconformance', 'characteristic'),
        columns=('fai', 'char_no', 'designator', 'requirement', 'result_value', 'ok', 'nonconformance'),
        search=('requirement', 'location', 'fai__number'),
        side=('relations', 'history'),
        order=('fai', 'char_no'),
        edit=('char_no', 'location', 'designator', 'requirement', 'lsl', 'usl', 'result_value', 'ok', 'gauge'),
        create=('fai', 'char_no', 'location', 'designator', 'requirement', 'lsl', 'usl', 'result_value', 'ok', 'gauge'),
        lock_parent='fai'),
    # 경영검토(ISO 9001 9.3): 품질 성과·이전 조치 상태는 등록할 때 비어 있으면 자동 요약(qms/review.py). 승인 뒤 잠금, 조치 완료일은 계속 기록
    'qms.managementreview': Spec(
        fields=('held_on', 'period_start', 'period_end', 'chair', 'attendees', 'prev_actions', 'issues', 'customer_feedback',
                'performance', 'resources', 'risks', 'improvements', 'outputs', 'approved_by', 'approved_at'),
        columns=('held_on', 'period_start', 'period_end', 'chair', 'approved_at'),
        search=('attendees', 'outputs'),
        tabs=(ALL, ('draft', '초안', lambda qs: qs.filter(approved_at__isnull=True)),
              ('approved', '승인됨', lambda qs: qs.filter(approved_at__isnull=False))),
        children=(Child('actions', '조치 사항', ('task', 'owner', 'due_date', 'done_on'), ('due_date', 'pk')),),
        order=('-held_on', '-pk'),
        edit=('held_on', 'period_start', 'period_end', 'chair', 'attendees', 'prev_actions', 'issues', 'customer_feedback',
              'performance', 'resources', 'risks', 'improvements', 'outputs'),
        create=('held_on', 'period_start', 'period_end', 'chair', 'attendees', 'issues', 'customer_feedback', 'resources',
                'risks', 'improvements', 'outputs')),
    'qms.managementreviewaction': Spec(
        fields=('review', 'task', 'owner', 'due_date', 'done_on'),
        columns=('task', 'review', 'owner', 'due_date', 'done_on'),
        search=('task',),
        tabs=(('open', '미완료', lambda qs: qs.filter(done_on__isnull=True)),
              ('late', '지연', lambda qs: qs.filter(done_on__isnull=True, due_date__lt=_today())), ALL),
        overdue='late',
        side=('relations', 'history'),
        order=('due_date', 'pk'),
        edit=('task', 'owner', 'due_date', 'done_on'),
        create=('review', 'task', 'owner', 'due_date')),
    # PFMEA 조치(AIAG-VDA 최적화): AP는 모델이 계산. 완료는 재평가 S·O·D가 있어야 한다(FmeaAction.clean). 승인된 계획서에도 쓴다
    'qms.fmeaaction': Spec(
        sections=(('조치', ('line', 'before_ap', 'action', 'owner', 'due_date')),
                  ('완료·재평가', ('done_on', 'new_severity', 'new_occurrence', 'new_detection', 'after_ap', 'outcome'))),
        fields=('line', 'before_ap', 'action', 'owner', 'due_date', 'done_on', 'new_severity', 'new_occurrence', 'new_detection',
                'after_ap', 'outcome'),
        columns=('line', 'action', 'before_ap', 'owner', 'due_date', 'done_on', 'after_ap'),
        search=('action', 'line__characteristic', 'line__failure_mode'),
        tabs=(('open', '진행', lambda qs: qs.filter(done_on__isnull=True)),
              ('late', '지연', lambda qs: qs.filter(done_on__isnull=True, due_date__lt=_today())), ALL,
              ('closed', '완료', lambda qs: qs.filter(done_on__isnull=False))),
        overdue='late',
        side=('relations', 'files', 'history'),
        order=('done_on', 'due_date', 'pk'),
        edit=('action', 'owner', 'due_date', 'done_on', 'new_severity', 'new_occurrence', 'new_detection', 'outcome'),
        create=('line', 'action', 'owner', 'due_date')),
    # 리스크·기회 등록부(ISO 9001 6.1): 점수·재평가 점수는 모델이 계산. 12점 이상 리스크는 대응 계획, 완료는 재평가가 있어야 한다(Risk.clean)
    'qms.risk': Spec(
        sections=(('리스크·기회', ('kind', 'title', 'source', 'description', 'department', 'process')),
                  ('평가', ('likelihood', 'impact', 'score', 'level')),
                  ('대응', ('action', 'owner', 'due_date')),
                  ('완료·재평가', ('closed_on', 'residual_likelihood', 'residual_impact', 'residual_score'))),
        fields=('kind', 'title', 'source', 'description', 'department', 'process', 'likelihood', 'impact', 'score', 'level',
                'action', 'owner', 'due_date', 'closed_on', 'residual_likelihood', 'residual_impact', 'residual_score'),
        columns=('title', 'kind', 'score', 'owner', 'due_date', 'closed_on'),
        search=('title', 'source', 'process'),
        tabs=(('open', '진행', lambda qs: qs.filter(closed_on__isnull=True)),
              ('high', '높음', lambda qs: qs.filter(closed_on__isnull=True, kind='RISK', score__gte=12)),
              ('late', '지연', lambda qs: qs.filter(closed_on__isnull=True, due_date__lt=_today())), ALL,
              ('closed', '완료', lambda qs: qs.filter(closed_on__isnull=False))),
        overdue='late',
        side=('relations', 'files', 'history'),
        order=('closed_on', '-score', 'due_date', 'pk'),
        edit=('kind', 'title', 'source', 'description', 'department', 'process', 'likelihood', 'impact', 'action', 'owner', 'due_date',
              'closed_on', 'residual_likelihood', 'residual_impact'),
        create=('kind', 'title', 'source', 'description', 'department', 'process', 'likelihood', 'impact', 'action', 'owner',
                'due_date')),
    # 품질목표(ISO 9001 6.2): 달성 계획 필수. KPI 지표는 방향·단위 고정, 월 실적을 비우면 그 달 KPI 값으로 채운다(ObjectiveResult.save)
    'qms.qualityobjective': Spec(
        sections=(('목표', ('year', 'title', 'department', 'metric', 'direction', 'target', 'unit', 'status')),
                  ('달성 계획', ('plan', 'owner', 'due_date'))),
        fields=('year', 'title', 'department', 'metric', 'direction', 'target', 'unit', 'status', 'plan', 'owner', 'due_date'),
        columns=('year', 'title', 'department', 'target', 'unit', 'owner', 'due_date'),
        search=('title', 'plan'),
        tabs=(('year', '올해', lambda qs: qs.filter(year=_today().year)), ALL),
        children=(Child('results', '월 실적', ('month', 'actual', 'note'), ('-month',)),),
        side=('relations', 'files', 'history'),
        order=('-year', 'pk'),
        edit=('year', 'title', 'department', 'metric', 'direction', 'target', 'unit', 'plan', 'owner', 'due_date'),
        create=('year', 'title', 'department', 'metric', 'direction', 'target', 'unit', 'plan', 'owner', 'due_date')),
    'qms.objectiveresult': Spec(
        fields=('objective', 'month', 'actual', 'note'),
        columns=('objective', 'month', 'actual', 'note'),
        search=('objective__title', 'note'),
        side=('relations', 'history'),
        order=('-month', 'pk'),
        edit=('actual', 'note'),
        create=('objective', 'month', 'actual', 'note')),
    # 교육·역량(H3, IATF 7.2): 교육 이력 + 참석자, 역량 평가(수준 1~4·유효기한). 매트릭스는 /app/skills
    'qms.training': Spec(
        sections=(('교육', ('title', 'kind', 'held_on', 'hours', 'trainer')), ('내용·기록', ('content', 'record'))),
        fields=('title', 'kind', 'held_on', 'hours', 'trainer', 'content', 'record'),
        columns=('held_on', 'title', 'kind', 'hours', 'trainer'),
        search=('title', 'trainer', 'content'),
        children=(Child('attendees', '참석자', ('employee', 'score', 'result', 'note'), ('pk',)),),
        side=('relations', 'files', 'history'),
        order=('-held_on', '-pk'),
        edit=('title', 'kind', 'held_on', 'hours', 'trainer', 'content'),
        create=('title', 'kind', 'held_on', 'hours', 'trainer', 'content')),
    'qms.trainingattendance': Spec(
        fields=('training', 'employee', 'score', 'result', 'note'),
        columns=('training', 'employee', 'score', 'result'),
        search=('training__title', 'employee__username', 'employee__first_name'),
        side=('relations', 'history'),
        order=('-training__held_on', 'pk'),
        edit=('score', 'note'),  # result는 판정 칸(SIGN_FIELDS) — 등록·관리 화면에서만
        create=('training', 'employee', 'score', 'result', 'note')),
    'qms.competency': Spec(
        sections=(('역량', ('employee', 'process', 'skill', 'level')), ('평가', ('assessed_on', 'assessor', 'valid_until', 'basis'))),
        fields=('employee', 'process', 'skill', 'level', 'assessed_on', 'assessor', 'valid_until', 'basis'),
        columns=('employee', 'process', 'skill', 'level', 'assessed_on', 'valid_until'),
        search=('employee__username', 'employee__first_name', 'employee__last_name', 'skill', 'basis'),
        tabs=(('valid', '유효', lambda qs: qs.filter(models.Q(valid_until__isnull=True) | models.Q(valid_until__gte=_today()))),
              ('soon', '만료 임박', lambda qs: qs.filter(valid_until__gte=_today(),
                                                       valid_until__lte=_today() + datetime.timedelta(days=30))), ALL,
              ('expired', '만료', lambda qs: qs.filter(valid_until__lt=_today()))),
        overdue='expired',
        side=('relations', 'history'),
        order=('-assessed_on', '-pk'),
        edit=('level', 'assessed_on', 'assessor', 'valid_until', 'basis'),
        create=('employee', 'process', 'skill', 'level', 'assessed_on', 'assessor', 'valid_until', 'basis')),
    # 작업지시·실적·출하(REC-11): LOT·작업지시·공정 같은 외래키는 관리 화면에서만 — 보류·4M 인터록(모델 clean/save)이 그대로 막는다.
    # 새 등록도 관리 화면 추가 폼. 기록 화면은 수량·납기 정정만(모델 clean: 양품+불량 ≤ 투입, 이전 공정 실적)
    'core.workorder': Spec(
        sections=(('작업지시', ('number', 'item', 'process', 'status', 'so_line')), ('계획·진도', ('planned_qty', 'due_date', 'progress'))),
        fields=('number', 'item', 'process', 'planned_qty', 'due_date', 'status', 'progress', 'so_line'),
        columns=('number', 'item', 'planned_qty', 'due_date', 'status'),
        search=('number', 'item__code', 'item__name'),
        tabs=(('open', '진행', lambda qs: qs.exclude(status='DONE')),
              ('late', '지연', lambda qs: qs.exclude(status='DONE').filter(due_date__lt=_today())), ALL,
              ('done', '완료', lambda qs: qs.filter(status='DONE'))),
        overdue='late',
        children=(Child('results', '작업 실적', ('step', 'lot', 'input_qty', 'good_qty', 'defect_qty', 'started_at'),
                        ('step__seq', 'started_at')),
                  Child('lots', 'LOT', ('number', 'qty', 'created_at'), ('-created_at', '-pk'))),
        edit=('planned_qty', 'due_date', 'status', 'process', 'so_line'),
        create=('number', 'item', 'process', 'planned_qty', 'due_date', 'so_line')),
    'core.workresult': Spec(
        children=(Child('defects', '불량 유형', ('defect_type', 'qty', 'note'), ('-qty', 'pk')),),
        fields=('work_order', 'step', 'lot', 'equipment', 'shift', 'input_qty', 'good_qty', 'defect_qty', 'rework_qty',
                'operator', 'setup_min', 'started_at', 'ended_at', 'handover_by', 'handover_at'),
        columns=('work_order', 'step', 'lot', 'equipment', 'shift', 'good_qty', 'defect_qty', 'started_at'),
        search=('work_order__number', 'lot__number', 'equipment__code'),
        order=('-started_at', '-pk'),
        edit=('equipment', 'shift', 'input_qty', 'good_qty', 'defect_qty', 'rework_qty', 'operator', 'setup_min',
              'started_at', 'ended_at'),
        create=('work_order', 'step', 'lot', 'equipment', 'shift', 'input_qty', 'good_qty', 'defect_qty', 'rework_qty',
                'setup_min')),
    'core.defectentry': Spec(
        fields=('work_result', 'defect_type', 'qty', 'note'),
        columns=('work_result', 'defect_type', 'qty', 'note'),
        search=('defect_type', 'work_result__work_order__number', 'work_result__lot__number'),
        order=('-pk',),
        edit=('defect_type', 'qty', 'note'),
        create=('work_result', 'defect_type', 'qty', 'note')),
    'core.shipment': Spec(
        fields=('lot', 'so_line', 'customer', 'partner', 'qty', 'shipped_at', 'due_date', 'premium_freight'),
        columns=('lot', 'customer', 'qty', 'shipped_at', 'due_date', 'outgoing_result'),
        search=('lot__number', 'customer', 'so_line__order__number'),
        order=('-shipped_at', '-pk'),
        edit=('customer', 'qty', 'partner', 'shipped_at', 'due_date', 'premium_freight'),
        create=('lot', 'so_line', 'partner', 'customer', 'qty', 'due_date', 'premium_freight')),
    # 재고 조정(ERP I3): 잔량이 0보다 작아지는 조정은 거부(StockAdjustment.clean). 보류 LOT도 폐기·반품 조정은 된다
    'core.stockadjustment': Spec(
        fields=('lot', 'qty', 'reason', 'note', 'adjusted_at'),
        columns=('lot', 'reason', 'qty', 'adjusted_at', 'note'),
        search=('lot__number', 'lot__item__code', 'note'),
        order=('-adjusted_at', '-pk'),
        edit=('reason', 'note'),
        create=('lot', 'qty', 'reason', 'note', 'adjusted_at')),
    # 수주(ERP I1, ISO 9001 8.2): 상태는 줄의 작업지시·출하로 계산(SalesOrder.status). 취소 수주로는 출하하지 못한다(Shipment.clean)
    'core.salesorder': Spec(
        sections=(('수주', ('number', 'customer', 'customer_po_no', 'ordered_on', 'total_qty', 'due', 'sales_rep', 'status')),
                  ('취소·비고', ('cancelled_on', 'note'))),
        fields=('number', 'customer', 'customer_po_no', 'ordered_on', 'total_qty', 'due', 'sales_rep', 'status', 'cancelled_on', 'note'),
        columns=('number', 'customer', 'customer_po_no', 'ordered_on', 'status'),
        search=('number', 'customer__name', 'customer_po_no'),
        # shortcut: 상태가 계산 속성이라 파이썬으로 거른다. 수주가 수천 건이 되면 상태 칸을 저장하도록 바꾼다
        tabs=(('open', '진행', lambda qs: qs.filter(pk__in=[o.pk for o in qs.filter(cancelled_on__isnull=True) if o.status != '완료'])),
              ('late', '납기 지연', lambda qs: qs.filter(pk__in=[x.order_id for x in _open_lines().filter(due_on__lt=_today())])), ALL,
              ('done', '완료', lambda qs: qs.filter(pk__in=[o.pk for o in qs.filter(cancelled_on__isnull=True) if o.status == '완료'])),
              ('cancelled', '취소', lambda qs: qs.filter(cancelled_on__isnull=False))),
        overdue='late',
        children=(Child('lines', '수주 품목', ('line_no', 'item', 'qty', 'due', 'shipped_qty', 'otd'), ('line_no',)),),
        order=('-ordered_on', '-pk'),
        edit=('customer_po_no', 'ordered_on', 'sales_rep', 'cancelled_on', 'note'),
        create=('number', 'customer', 'customer_po_no', 'ordered_on', 'sales_rep', 'note')),
    'core.salesorderline': Spec(
        fields=('order', 'line_no', 'item', 'qty', 'unit_price', 'requested_on', 'promised_on', 'due', 'shipped_qty', 'otd'),
        columns=('order', 'line_no', 'item', 'qty', 'shipped_qty', 'due', 'otd'),
        search=('order__number', 'order__customer__name', 'item__code', 'item__name'),
        tabs=(('open', '미출하', lambda qs: qs.filter(pk__in=[x.pk for x in _open_lines()])),
              ('late', '납기 지연', lambda qs: qs.filter(pk__in=[x.pk for x in _open_lines().filter(due_on__lt=_today())])), ALL),
        overdue='late',
        children=(Child('work_orders', '작업지시', ('number', 'planned_qty', 'due_date', 'status'), ('-pk',)),
                  Child('shipments', '출하', ('lot', 'qty', 'shipped_at'), ('-shipped_at', '-pk'))),
        order=('-order__ordered_on', 'order', 'line_no'),
        edit=('qty', 'unit_price', 'requested_on', 'promised_on'),
        create=('order', 'item', 'qty', 'unit_price', 'requested_on', 'promised_on')),
    # 발주·입고(ERP I2, ISO 9001 8.4): 입고 = 발주 품목을 가리키는 LOT(Lot.clean이 품목 일치·취소 발주를 막고 공급자를 채운다)
    'core.purchaseorder': Spec(
        sections=(('발주', ('number', 'supplier', 'ordered_on', 'buyer', 'status')), ('취소·비고', ('cancelled_on', 'note'))),
        fields=('number', 'supplier', 'ordered_on', 'buyer', 'status', 'cancelled_on', 'note'),
        columns=('number', 'supplier', 'ordered_on', 'status'),
        search=('number', 'supplier__name'),
        # shortcut: 상태가 계산 속성이라 파이썬으로 거른다(수주와 같음). 발주가 수천 건이 되면 상태 칸을 저장하도록 바꾼다
        tabs=(('open', '진행', lambda qs: qs.filter(pk__in=[o.pk for o in qs.filter(cancelled_on__isnull=True) if o.status != '완료'])),
              ('late', '입고 지연', lambda qs: qs.filter(pk__in=[x.order_id for x in _open_po_lines().filter(due_on__lt=_today())])), ALL,
              ('done', '완료', lambda qs: qs.filter(pk__in=[o.pk for o in qs.filter(cancelled_on__isnull=True) if o.status == '완료'])),
              ('cancelled', '취소', lambda qs: qs.filter(cancelled_on__isnull=False))),
        overdue='late',
        children=(Child('lines', '발주 품목', ('line_no', 'item', 'qty', 'due_on', 'received_qty'), ('line_no',)),),
        order=('-ordered_on', '-pk'),
        edit=('ordered_on', 'buyer', 'cancelled_on', 'note'),
        create=('number', 'supplier', 'ordered_on', 'buyer', 'note')),
    'core.purchaseorderline': Spec(
        fields=('order', 'line_no', 'item', 'qty', 'unit_price', 'due_on', 'received_qty'),
        columns=('order', 'line_no', 'item', 'qty', 'received_qty', 'due_on'),
        search=('order__number', 'order__supplier__name', 'item__code', 'item__name'),
        tabs=(('open', '미입고', lambda qs: qs.filter(pk__in=[x.pk for x in _open_po_lines()])),
              ('late', '입고 지연', lambda qs: qs.filter(pk__in=[x.pk for x in _open_po_lines().filter(due_on__lt=_today())])), ALL),
        overdue='late',
        children=(Child('lots', '입고 LOT', ('number', 'qty', 'created_at', 'incoming_result'), ('-created_at', '-pk')),),
        order=('-order__ordered_on', 'order', 'line_no'),
        edit=('qty', 'unit_price', 'due_on'),
        create=('order', 'item', 'qty', 'unit_price', 'due_on')),
    'qms.qualitycost': Spec(
        sections=(('비용', ('occurred_on', 'kind', 'amount', 'description')),
                  ('연결', ('claim', 'shipment'))),
        fields=('occurred_on', 'kind', 'amount', 'description', 'claim', 'shipment'),
        columns=('occurred_on', 'kind', 'amount', 'description', 'claim'),
        search=('description', 'claim__number'),
        order=('-occurred_on', '-pk'),
        tabs=(('prevention', '예방·평가', lambda qs: qs.filter(kind__in=('PREVENTION', 'APPRAISAL'))),
              ('internal', '내부 실패', lambda qs: qs.filter(kind='INTERNAL')),
              ('external', '외부 실패', lambda qs: qs.filter(kind__in=('CLAIM', 'FREIGHT', 'EXTERNAL')))),
        edit=('occurred_on', 'kind', 'amount', 'description', 'claim', 'shipment'),
        create=('occurred_on', 'kind', 'amount', 'description', 'claim')),  # 출하는 유일 키가 없어 만든 뒤 고친다(들여오기 대상)
    'qms.customersatisfaction': Spec(
        sections=(('평가', ('partner', 'surveyed_on', 'source', 'score')),
                  ('세부 점수', ('quality', 'delivery', 'response')),
                  ('고객 의견', ('comment',))),
        fields=('partner', 'surveyed_on', 'source', 'score', 'quality', 'delivery', 'response', 'comment'),
        columns=('partner', 'surveyed_on', 'source', 'score', 'quality', 'delivery', 'response'),
        search=('partner__name', 'comment'),
        order=('-surveyed_on', '-pk'),
        edit=('surveyed_on', 'source', 'score', 'quality', 'delivery', 'response', 'comment'),
        create=('partner', 'surveyed_on', 'source', 'score', 'quality', 'delivery', 'response', 'comment')),
    'core.equipment': Spec(
        sections=(('기본 정보', ('code', 'name', 'kind', 'process', 'location', 'status', 'owner')),
                  ('제조', ('maker', 'model_no', 'serial_no')),
                  ('예방보전', ('pm_interval_days', 'last_pm_on', 'next_pm'))),
        fields=('code', 'name', 'kind', 'process', 'location', 'maker', 'model_no', 'serial_no', 'owner', 'status',
                'pm_interval_days', 'last_pm_on', 'next_pm'),
        columns=('code', 'name', 'kind', 'location', 'status', 'last_pm_on', 'next_pm'),
        search=('code', 'name', 'location', 'maker', 'model_no', 'serial_no'),
        # shortcut: 다음 예방보전일은 계산 속성이라 파이썬으로 거른다. 설비가 수천 대가 되면 기한 칸을 저장하도록 바꾼다
        tabs=(('active', '사용', lambda qs: qs.exclude(status='SCRAPPED')),
              ('late', '지연', lambda qs: qs.filter(pk__in=[e.pk for e in qs.exclude(status='SCRAPPED') if e.next_pm and e.next_pm < _today()])),
              ALL, ('scrapped', '폐기', lambda qs: qs.filter(status='SCRAPPED'))),
        overdue='late',
        children=(Child('pm_records', '보전 이력', ('done_on', 'kind', 'content', 'parts', 'downtime_min', 'done_by'), ('-done_on', '-pk')),
                  Child('downtimes', '비가동', ('started_at', 'ended_at', 'reason', 'duration_min', 'work_order'), ('-started_at', '-pk'))),
        side=('relations', 'files', 'history'),
        order=('code',),
        # 최근 예방보전일은 보전 이력(예방)으로 바뀌는 것이 원칙이나, 이력 없이 쓰던 대장을 위해 직접 고치는 칸도 둔다
        edit=('name', 'kind', 'process', 'location', 'maker', 'model_no', 'serial_no', 'owner', 'status', 'pm_interval_days', 'last_pm_on'),
        create=('code', 'name', 'kind', 'process', 'location', 'maker', 'model_no', 'serial_no', 'owner', 'status',
                'pm_interval_days', 'last_pm_on')),
    'core.pmrecord': Spec(
        fields=('equipment', 'kind', 'done_on', 'done_by', 'content', 'parts', 'downtime_min', 'cost'),
        columns=('equipment', 'kind', 'done_on', 'done_by', 'downtime_min'),
        search=('equipment__code', 'equipment__name', 'content', 'parts'),
        tabs=(ALL, ('preventive', '예방', lambda qs: qs.filter(kind='PREVENTIVE')),
              ('breakdown', '사후', lambda qs: qs.filter(kind='BREAKDOWN'))),
        side=('relations', 'files', 'history'),
        order=('-done_on', '-pk'),
        # 구분·실시일은 설비의 최근 예방보전일을 바꾸므로 등록 후 고치지 않는다(잘못 넣었으면 새 이력으로 바로잡는다)
        edit=('done_by', 'content', 'parts', 'downtime_min', 'cost'),
        create=('equipment', 'kind', 'done_on', 'done_by', 'content', 'parts', 'downtime_min', 'cost')),
    'core.downtime': Spec(
        fields=('equipment', 'reason', 'started_at', 'ended_at', 'duration_min', 'work_order', 'note'),
        columns=('equipment', 'reason', 'started_at', 'ended_at', 'duration_min', 'work_order'),
        search=('equipment__code', 'equipment__name', 'note'),
        tabs=(('open', '진행 중', lambda qs: qs.filter(ended_at__isnull=True)), ALL,
              ('breakdown', '고장', lambda qs: qs.filter(reason='BREAKDOWN'))),
        side=('relations', 'files', 'history'),
        order=('-started_at', '-pk'),
        edit=('reason', 'started_at', 'ended_at', 'work_order', 'note'),
        create=('equipment', 'reason', 'started_at', 'ended_at', 'work_order', 'note')),
    # 기준정보: 코드·대상처럼 다른 기록이 가리키는 칸, 외래키, JSON(선택지·매핑)은 관리 화면에서
    'core.partner': Spec(
        sections=(('기본 정보', ('code', 'name', 'is_customer', 'is_supplier', 'is_outsource', 'is_calibrator', 'status', 'active')),
                  ('평가', ('grade', 'evaluated_on')), ('담당자·메모', ('contacts', 'note'))),
        fields=('code', 'name', 'is_customer', 'is_supplier', 'is_outsource', 'is_calibrator', 'contacts',
                'status', 'grade', 'evaluated_on', 'active', 'note'),
        columns=('code', 'name', 'is_customer', 'is_supplier', 'status', 'grade'),
        search=('code', 'name', 'contacts'),
        tabs=(ALL, ('customer', '고객', lambda qs: qs.filter(is_customer=True)),
              ('supplier', '공급', lambda qs: qs.filter(is_supplier=True))),
        children=(Child('certificates', '인증', ('standard', 'cert_no', 'valid_until', 'file'), ('valid_until',)),
                  Child('projects', '프로젝트', ('code', 'name', 'program', 'status'), ('code',))),
        order=('code',),
        edit=('name', 'is_customer', 'is_supplier', 'is_outsource', 'is_calibrator', 'contacts',
              'status', 'grade', 'evaluated_on', 'active', 'note'),
        create=('name', 'is_customer', 'is_supplier', 'is_outsource', 'is_calibrator', 'contacts', 'note'),  # 코드는 모델이 매긴다
        groups=(('구분', ('is_customer', 'is_supplier', 'is_outsource', 'is_calibrator')),)),
    'core.project': Spec(
        fields=('code', 'name', 'customer', 'program', 'status', 'start_date', 'end_date', 'routing_template', 'active', 'note'),
        columns=('code', 'name', 'customer', 'program', 'status', 'start_date', 'end_date'),
        search=('code', 'name', 'program', 'customer__name'),
        tabs=(('open', '진행 중', lambda qs: qs.exclude(status='closed').filter(active=True)), ALL,
              ('closed', '종료', lambda qs: qs.filter(status='closed'))),
        children=(Child('items', '품목', ('code', 'name', 'item_type'), ('code',)),),
        order=('code',),
        edit=('name', 'customer', 'program', 'status', 'start_date', 'end_date', 'routing_template', 'active', 'note'),
        create=('name', 'customer', 'program', 'status', 'start_date', 'end_date', 'routing_template', 'note')),  # 코드는 모델이 매긴다
    'core.department': Spec(
        fields=('code', 'name', 'parent', 'manager', 'sort', 'active', 'note'),
        columns=('code', 'name', 'parent', 'manager', 'active'),
        search=('code', 'name'),
        children=(Child('children', '하위 부서', ('code', 'name', 'manager'), ('sort', 'code')),),
        order=('sort', 'code'),
        edit=('name', 'sort', 'active', 'note', 'parent', 'manager'),
        create=('code', 'name', 'parent', 'manager', 'sort', 'note')),
    'core.codegroup': Spec(
        fields=('name', 'width', 'kind', 'parent', 'item_type', 'sort'),
        columns=('name', 'width', 'kind', 'parent', 'item_type', 'sort'),
        search=('name',),
        side=('relations', 'history'),
        order=('sort', 'pk'),
        edit=('name', 'width', 'kind', 'parent', 'item_type', 'sort'),  # 값이 생긴 뒤 모양 잠금은 모델 clean
        create=('name', 'width', 'kind', 'parent', 'item_type', 'sort')),
    'core.codevalue': Spec(
        fields=('group', 'code', 'name', 'parent', 'item_type', 'sort', 'active'),
        columns=('group', 'code', 'name', 'parent', 'active'),
        search=('code', 'name'),
        children=(Child('children', '하위 코드', ('code', 'name', 'active'), ('sort', 'code')),),
        side=('relations', 'history'),
        order=('group', 'sort', 'code'),
        edit=('name', 'item_type', 'sort', 'active', 'parent'),
        create=('group', 'code', 'name', 'parent', 'item_type', 'sort')),
    'core.numberrule': Spec(
        fields=('name', 'target', 'item_type', 'pattern', 'sort', 'active'),
        columns=('name', 'target', 'item_type', 'pattern', 'active'),
        search=('name', 'pattern'),
        side=('relations', 'history'),
        order=('target', 'sort'),
        edit=('name', 'item_type', 'pattern', 'sort', 'active'),
        create=('name', 'target', 'item_type', 'pattern', 'sort')),
    'core.fielddef': Spec(
        fields=('target', 'key', 'label', 'kind', 'choices', 'required', 'sort', 'active'),
        columns=('target', 'key', 'label', 'kind', 'active'),
        search=('key', 'label'),
        side=('relations', 'history'),
        order=('target', 'sort'),
        edit=('label', 'choices', 'required', 'sort', 'active'),  # 키·대상은 저장 후 못 바꾼다(모델 clean)
        create=('target', 'key', 'label', 'kind', 'choices', 'required', 'sort')),
    'qms.exceltemplate': Spec(
        fields=('name', 'target', 'file', 'mapping'),
        columns=('name', 'target', 'file'),
        search=('name',),
        side=('relations', 'history'),
        order=('name',),
        edit=('name',),
        create=('name', 'target', 'file', 'mapping')),
    'core.importprofile': Spec(
        fields=('name', 'target', 'header_row', 'mapping'),
        columns=('name', 'target', 'header_row'),
        search=('name',),
        side=('relations', 'history'),
        order=('name',),
        edit=('name', 'header_row'),
        create=('name', 'target', 'header_row', 'mapping')),
}


# 양식지(W3): 기록 화면 「양식지」 → A4 한 장(core/api/records.py document_of). (제목, ((구역, 칸들), ...)).
# 여기 없는 기록은 상세 칸 전부를 머리말 표로 그린다. 부적합·출하·PPAP는 모델 print_table 표(①~⑦·성적서·PSW)를 쓴다
DOCS = {
    'qms.documentrevision': ('문서', (('문서 정보', ('document', 'revision', 'created_at', 'change_note', 'file')),)),
    'qms.capa': ('시정조치 보고서(CAPA)', (
        ('개요', ('number', 'title', 'source', 'source_record', 'status', 'owner', 'due_date')),
        ('원인·대책', ('root_cause', 'action', 'done_at')),
        ('유효성 확인', ('effective', 'verified_by', 'verified_at', 'verification_note', 'closed_at')))),
    'qms.customerclaim': ('8D 보고서', (
        ('클레임', ('number', 'customer', 'partner', 'lot', 'received_at', 'defect_qty', 'nonconformance', 'description')),
        ('기한', ('current_step', 'delay', 'containment_due', 'root_cause_due', 'corrective_due', 'closure_due')),
        ('8D', ('d1_team', 'd2_problem', 'd3_containment', 'd4_root_cause', 'd5_corrective', 'd6_verification',
                'd7_prevention', 'd8_closure', 'closed_at')))),
    'qms.scar': ('공급자 시정조치 요구서(SCAR)', (
        ('요구', ('number', 'supplier', 'partner', 'lot', 'nonconformance', 'issued_at', 'response_due', 'request')),
        ('회신', ('response', 'responded_at', 'closed_at')))),
    'core.engineeringchange': ('설계변경 요청서(ECO)', (
        ('변경', ('number', 'item', 'revision', 'drawing_no', 'reason', 'description')),
        ('시행', ('effective_on', 'bom_snapshot')),
        ('승인·초품', ('approved_by', 'approved_at', 'first_article_state')))),
    'qms.changerequest': ('4M 변경 신청서', (
        ('변경', ('number', 'item', 'category', 'stage', 'effective_at', 'description')),
        ('고객', ('customer_notice', 'customer_status', 'customer_approval_ref')),
        ('검토', ('reviewer', 'reviewed_at', 'review_comment')),
        ('승인·초품', ('approved_by', 'approved_at', 'first_article_state')))),
    'qms.faireport': ('초도품 검사 보고서(FAI, AS9102)', (
        ('양식 1 부품 번호·책임', ('number', 'item', 'item_rev', 'lot', 'supplier', 'reason', 'kind', 'baseline', 'inspected_on')),
        ('결과', ('result_text', 'note')))),
    'qms.managementreview': ('경영검토 회의록', (
        ('회의', ('held_on', 'period_start', 'period_end', 'chair', 'attendees')),
        ('입력 (9.3.2)', ('prev_actions', 'issues', 'customer_feedback', 'performance', 'resources', 'risks', 'improvements')),
        ('검토 결과 (9.3.3)', ('outputs',)))),
    'qms.internalaudit': ('내부심사 보고서', (
        ('심사', ('name', 'kind', 'scope', 'checklist', 'planned_date', 'performed_at', 'closed_at')),
        ('심사원·피심사', ('auditor', 'auditor_user', 'auditee', 'auditee_dept')))),
}


def spec_of(label):
    return SPECS.get(label.lower())


def url_for(obj):
    """설명서가 있는 기록의 새 화면 주소, 없으면 None."""
    meta = obj._meta
    return f'/app/r/{meta.app_label}/{meta.model_name}/{obj.pk}' if meta.label_lower in SPECS else None


def label_of(model, name):
    if name in LABELS.get(model._meta.label_lower, {}):
        return LABELS[model._meta.label_lower][name]
    try:
        return str(model._meta.get_field(name).verbose_name)
    except Exception:  # 속성(next_due 등)
        return {'next_due': '다음 교정 기한', 'current_revision': '최신 승인본'}.get(name, name)


def shown(o):
    """기록 글자. 사람은 아이디가 아니라 이름(다른 화면·API와 같은 표기)."""
    if isinstance(o, AbstractBaseUser):
        return o.get_full_name() or o.get_username()
    return str(o)


def value_of(obj, name):
    """화면용 (글자, 링크). 선택지는 표시 이름, 외래키는 그 기록 주소, 파일은 내려받기 주소."""
    from .relations import record_url
    try:
        field = obj._meta.get_field(name)
    except Exception:
        field = None
    if field is not None and getattr(field, 'choices', None):
        shown_choice = getattr(obj, f'get_{name}_display')()
        return ('' if shown_choice is None else shown_choice), None  # 빈 숫자 선택지(null)도 화면에는 빈 글
    v = getattr(obj, name)
    if v is None or v == '':
        return '', None
    cols = rows_cols(obj, name)
    if cols and hasattr(obj, f'{name}_text'):  # 모델이 한 줄 글을 만들어 주는 표(계측기 측정 범위)
        return getattr(obj, f'{name}_text')(), None
    if cols:  # 한 줄에 한 사람: "업무 이름 · 전화 · 이메일"
        return '\n'.join(' · '.join(x for x in (f"{r.get('role', '')} {r.get('name', '')}".strip(),
                                                *(r.get(c[0], '') for c in cols[2:])) if x) for r in v), None
    if isinstance(v, models.Model):
        return shown(v), record_url(v)
    if isinstance(v, list) and all(isinstance(x, str) for x in v):  # 선택지 목록
        return ', '.join(v), None
    if isinstance(field, models.FileField):
        return (v.name.rsplit('/', 1)[-1], v.url) if v else ('', None)
    if isinstance(v, bool):
        return ('예' if v else '아니오'), None
    if isinstance(v, datetime.datetime):
        return timezone.localtime(v).strftime('%Y-%m-%d %H:%M'), None
    if isinstance(v, datetime.date):
        return v.isoformat(), None
    if isinstance(v, decimal.Decimal):  # 2000.000 → 2,000 (0 꼬리를 떼고 천 단위 쉼표)
        return f'{v.normalize():,f}', None
    if isinstance(v, dict):  # 열 매핑 같은 JSON: 한 줄에 한 쌍
        return '\n'.join(f'{k}: 표 {len(x)}줄' if isinstance(x, list) else f'{k}: {x}' for k, x in v.items()), None
    return str(v), None


def generic_value(v):
    return f'{v._meta.label_lower}:{v.pk}' if v is not None else None


def evidence_choices(obj, label):
    """증적 후보 한 종류. PPAP 요소는 그 제출 품목의 기록만."""
    qs = apps.get_model(label).objects.order_by('-pk')
    sub = getattr(obj, 'submission', None)
    return qs.filter(**{EVIDENCE_RECORDS[label]: sub.item_id}) if sub else qs


def generic_target(obj, name, value):
    """editor가 낸 'app.model:pk'를 기록으로. 빈 값은 None, 지금 값은 그대로, 그 밖은 후보 안에서만."""
    current = getattr(obj, name)
    if not value:
        return None
    if value == generic_value(current):
        return current
    label, _, pk = str(value).partition(':')
    found = label in EVIDENCE_RECORDS and pk.isdigit() and evidence_choices(obj, label).filter(pk=pk).first()
    if not found:
        raise ValidationError({name: ['고를 수 없는 기록입니다.']})
    return found


def editor(obj, name):
    """수정 칸 하나의 입력 종류와 원래 값. 외래키는 폼 queryset(limit_choices_to 반영) 앞 CHOICE_LIMIT개 + 지금 값."""
    f = obj._meta.get_field(name)
    v = getattr(obj, name)
    if isinstance(f, GenericForeignKey):  # 증적 기록: 'app.model:pk'
        objs = [o for label in EVIDENCE_RECORDS for o in evidence_choices(obj, label)[:EVIDENCE_LIMIT]]
        if v is not None and v not in objs:
            objs.insert(0, v)
        return {'key': name, 'label': label_of(type(obj), name), 'type': 'choice', 'value': generic_value(v),
                'required': False, 'choices': [{'value': generic_value(o), 'label': f'{o._meta.verbose_name} · {o}'}
                                               for o in objs]}
    if f.is_relation:
        from django.forms import modelform_factory
        objs = list(modelform_factory(type(obj), fields=[name])().fields[name].queryset[:CHOICE_LIMIT])
        if v is not None and v not in objs:
            objs.insert(0, v)
        return {'key': name, 'label': str(f.verbose_name), 'type': 'choice', 'value': str(v.pk) if v else None,
                'required': not f.blank, 'choices': [{'value': str(o.pk), 'label': shown(o)} for o in objs]}
    cols = rows_cols(obj, name)
    if cols:
        return {'key': name, 'label': str(f.verbose_name), 'type': 'rows', 'value': v or [], 'required': False, 'choices': None,
                'columns': [{'key': c[0], 'label': c[1], **({'options': list(c[2])} if len(c) > 2 else {})} for c in cols]}
    if isinstance(f, models.JSONField) and name == 'sections':  # 문서 내용: 절마다 제목·글·표
        return {'key': name, 'label': str(f.verbose_name), 'type': 'sections', 'value': v or [], 'required': False, 'choices': None,
                'template': getattr(type(obj), 'SECTION_TEMPLATE', []), 'help': str(f.help_text)}
    if isinstance(f, models.JSONField) and f.default is list:  # 글 목록(사용자 정의 칸 선택지): 입력하고 Enter
        return {'key': name, 'label': str(f.verbose_name), 'type': 'tags', 'value': v or [], 'required': False, 'choices': None}
    if isinstance(f, models.JSONField):  # 사전(셀·열 매핑): JSON 글로 적는다. 예시는 help
        return {'key': name, 'label': str(f.verbose_name), 'type': 'json', 'required': not f.blank, 'choices': None,
                'value': json.dumps(v, ensure_ascii=False, indent=2) if v else '', 'help': str(f.help_text)}
    if isinstance(f, models.FileField):  # 새로 만들기에서만(파일은 multipart로 보낸다)
        return {'key': name, 'label': str(f.verbose_name), 'type': 'file', 'value': None, 'required': not f.blank, 'choices': None,
                'help': str(f.help_text)}
    if f.choices:
        kind = 'choice'
    elif isinstance(f, models.BooleanField):
        kind = 'bool'
    elif isinstance(f, models.DateTimeField):
        kind, v = 'datetime', timezone.localtime(v).strftime('%Y-%m-%dT%H:%M') if v else None
    elif isinstance(f, models.DateField):
        kind, v = 'date', v.isoformat() if v else None
    elif isinstance(f, (models.IntegerField, models.DecimalField)):
        kind = 'int'  # 숫자 입력(소수 포함)
    elif isinstance(f, models.TextField):
        kind = 'text'
    else:
        kind = 'str'
    skip = SIGN_CHOICES.get(obj._meta.label_lower, {}).get(name, ())
    return {'key': name, 'label': str(f.verbose_name), 'type': kind, 'value': v, 'required': not f.blank,
            'choices': [{'value': k, 'label': str(n)} for k, n in f.choices if k not in skip] if f.choices else None}


CHOICE_LIMIT = 500  # shortcut: 외래키 선택지는 앞 500개만 — 기록이 더 많아지면 검색 API로 바꾼다


def creator(model, name, form):
    """새로 만들기 칸 하나. 외래키는 폼 queryset(limit_choices_to 반영)을 선택지로."""
    f = model._meta.get_field(name)
    if not f.is_relation:
        return editor(model(), name)
    qs = form.fields[name].queryset[:CHOICE_LIMIT]
    return {'key': name, 'label': str(f.verbose_name), 'type': 'choice', 'value': None, 'required': not f.blank,
            'choices': [{'value': str(o.pk), 'label': shown(o)} for o in qs]}


def cells(obj, names):
    return {n: value_of(obj, n)[0] for n in names}
