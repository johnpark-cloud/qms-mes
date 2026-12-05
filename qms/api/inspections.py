"""검사 입력 API. 옛 htmx 화면(qms/views.py inspect_*)과 같은 qms.rules 함수를 쓴다."""
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Exists, F, OuterRef, Q, Subquery
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils import timezone
from django.utils.http import content_disposition_header
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from core.api import listing
from core.api.permissions import require_perm
from core.export import XLSX, document_xlsx, export_table, xlsx_response
from core.models import BomLine, Hold, ImportLog, Item, Lot, Nonconformance, RoutingStep
from core.relations import record_url, trace_url
from qms.models import Capa, ExcelTemplate, Gauge, Inspection, InspectionSpec
from qms.rules import (RECEIVE_MSG, UPLOAD_GUIDE, UPLOAD_RESULT, fitting_gauges, gauge_kind, gauge_note, measurement, pick_gauge, receive_lot, submit_inspection,
                       upload_measurements, upload_template, upload_template_xlsx, usable_gauges)

from .specs import BAD_BODY, PAGE_SIZE, _bad

PERM = 'qms.add_inspection'
QUEUE_COLUMNS = ['LOT', '품번', '품명', '공급자', '수량', '생성일', '보류']


def _int(v):
    """JSON 정수 또는 ASCII 숫자 글만 id로 받는다(True·'a'·'²'·None·DB 범위 밖은 None)."""
    if isinstance(v, str) and v.isascii() and v.isdigit():
        v = int(v)
    if isinstance(v, bool) or not isinstance(v, int):
        return None
    return v if 0 <= v < 2**63 else None  # 더 크면 SQLite가 OverflowError를 낸다


def _str(v):
    return v if isinstance(v, str) else ''


def _qty(d):
    return format(d.normalize(), 'f')


def _lot(lot, on_hold=None):
    return {'id': lot.pk, 'number': lot.number, 'item_id': lot.item_id, 'item_code': lot.item.code, 'item_name': lot.item.name,
            'supplier': lot.supplier, 'qty': _qty(lot.qty), 'on_hold': lot.on_hold if on_hold is None else on_hold}


def _specs(lot):
    done = set(Inspection.objects.filter(lot=lot).values_list('spec__inspection_type', flat=True))
    return [{'id': s.pk, 'title': str(s), 'inspection_type': s.inspection_type,
             'inspection_type_display': s.get_inspection_type_display(), 'done': s.inspection_type in done}
            for t, _ in InspectionSpec.TYPES if (s := InspectionSpec.current(lot.item, t))]


def _values(raw):
    """{"<id>": 글} → {int id: 글}. 숫자가 아닌 키와 글이 아닌 값은 버린다(그러면 판정이 '값을 입력하세요'로 거부한다)."""
    return {_int(k): v for k, v in raw.items() if isinstance(k, str) and _int(k) is not None and isinstance(v, str)}


class QueueView(APIView):
    """검사 대기: 그 구분의 승인된 기준이 있고 그 구분 검사가 아직 없는 LOT. 오래된 순."""
    schema = None

    def get(self, request):
        require_perm(request.user, PERM)
        tab = request.query_params.get('tab')
        tab = tab if tab in dict(InspectionSpec.TYPES) else InspectionSpec.INCOMING
        q = request.query_params.get('q', '').strip()
        base, approved = _waiting(tab)
        if q:
            base = base.filter(Q(number__icontains=q) | Q(item__code__icontains=q) | Q(supplier__icontains=q))
        qs = (base.filter(held=False).select_related('item')
              .annotate(spec_id=Subquery(approved.order_by('-revision').values('pk')[:1])).order_by('created_at', 'pk'))
        if request.query_params.get('export') in ('xlsx', 'pdf'):
            rows = [[x.number, x.item.code, x.item.name, x.supplier, _qty(x.qty),
                     timezone.localtime(x.created_at).strftime('%Y-%m-%d'), '보류' if x.held else ''] for x in qs]
            return export_table(request, '검사 대기', QUEUE_COLUMNS, rows)
        try:
            page = min(max(int(request.query_params.get('page', 1)), 1), 10**6)
        except ValueError:
            page = 1
        count = qs.count()
        start = (page - 1) * PAGE_SIZE
        return Response({'count': count, 'page': page, 'has_more': start + PAGE_SIZE < count,
                         'results': [{**_lot(x, x.held), 'created_at': timezone.localtime(x.created_at).isoformat(), 'spec_id': x.spec_id}
                                     for x in qs[start:start + PAGE_SIZE]]})


def _relevant(tab):
    """그 구분 검사가 걸리는 LOT: 수입=작업지시 없는 LOT(사 온 것), 공정=작업지시 LOT, 출하=완제품 LOT."""
    lots = Lot.objects.all()
    if tab == InspectionSpec.INCOMING:
        return lots.filter(work_order__isnull=True)
    if tab == InspectionSpec.PROCESS:
        return lots.filter(work_order__isnull=False)
    return lots.filter(item__item_type=Item.FINISHED)


def _stocked(lots):
    """잔량(left)과 열린 보류(held)를 붙인다."""
    from core.inventory import _sum
    from core.models import LotLink, Shipment, StockAdjustment
    return lots.annotate(left=F('qty') - _sum(LotLink, 'parent') - _sum(Shipment, 'lot') + _sum(StockAdjustment, 'lot'),
                         held=Exists(Hold.objects.filter(lot=OuterRef('pk'), released_at__isnull=True)))


def _waiting(tab):
    """정상 검사 대기 후보: 그 구분이 걸리는 LOT 중 승인 기준 있음·그 구분 검사 없음·잔량 있음. 보류 여부(held)는 부르는 쪽이 가른다."""
    approved = InspectionSpec.objects.filter(item=OuterRef('item'), inspection_type=tab, approved_at__isnull=False)
    lots = _relevant(tab).filter(Exists(approved), ~Exists(Inspection.objects.filter(lot=OuterRef('pk'), spec__inspection_type=tab)))
    return _stocked(lots).filter(left__gt=0), approved


class InspectGuideView(APIView):
    """검사 대기가 왜 비었는지 알려 준다: 구분별 대기 수, 승인된 기준 품목 수, 초안 기준 수, 기준이 없어 대기에 못 오는 LOT."""
    schema = None

    def get(self, request):
        require_perm(request.user, PERM)
        tabs = {}
        for tab in dict(InspectionSpec.TYPES):
            approved = InspectionSpec.objects.filter(item=OuterRef('item'), inspection_type=tab, approved_at__isnull=False)
            untested = ~Exists(Inspection.objects.filter(lot=OuterRef('pk'), spec__inspection_type=tab))
            specs = InspectionSpec.objects.filter(inspection_type=tab)
            bare = _relevant(tab).filter(untested, ~Exists(approved))
            items = Item.objects.filter(pk__in=bare.values('item')).order_by('code')
            tabs[tab] = {'waiting': _waiting(tab)[0].filter(held=False).count(),
                         'spec_items': specs.filter(approved_at__isnull=False).values('item').distinct().count(),
                         'draft_specs': specs.filter(approved_at__isnull=True).count(),
                         'no_spec_lots': bare.count(),
                         'no_spec_items': [{'id': i.pk, 'code': i.code, 'name': i.name} for i in items[:20]]}
        return Response({'tabs': tabs})


def _checks(item):
    """품목에 걸리는 검사: 원자재·라우팅 없는 반제품=수입, 라우팅 있음=공정, 완제품=출하, 그 밖에 기준이 있는 구분."""
    has_routing = item.routing.exists()
    types = {t for t, on in ((InspectionSpec.INCOMING, item.item_type != Item.FINISHED and not has_routing),
                             (InspectionSpec.PROCESS, has_routing), (InspectionSpec.OUTGOING, item.item_type == Item.FINISHED)) if on}
    types |= set(InspectionSpec.objects.filter(item=item).values_list('inspection_type', flat=True))
    out = []
    for t in dict(InspectionSpec.TYPES):
        if t not in types:
            continue
        spec = InspectionSpec.current(item, t)
        draft = None if spec else InspectionSpec.objects.filter(item=item, inspection_type=t).order_by('-revision').first()
        waiting = (Lot.objects.filter(item=item).exclude(inspections__spec__inspection_type=t).count() if spec else 0)
        out.append({'type': t, 'type_display': dict(InspectionSpec.TYPES)[t], 'state': 'approved' if spec else 'draft' if draft else 'none',
                    'spec_id': (spec or draft).pk if (spec or draft) else None, 'waiting': waiting})
    return out


def _flow(item, qty, path):
    node = {'id': item.pk, 'code': item.code, 'name': item.name, 'type': item.get_item_type_display(), 'qty': qty}
    if item.pk in path:  # BOM 순환: 한 번만 보이고 끊는다
        return {**node, 'cycle': True, 'routing': [], 'checks': [], 'children': []}
    path = path | {item.pk}
    return {**node, 'routing': [{'seq': r.seq, 'process': r.process.name} for r in RoutingStep.objects.filter(item=item).select_related('process')],
            'checks': _checks(item),
            'children': [_flow(b.component, _qty(b.qty), path) for b in BomLine.objects.filter(parent=item).select_related('component').order_by('component__code')]}


STATE_TEXT = {'wait': '대기', 'nospec': '검사기준 없음', 'ng': '불합격', 'open': '판정 전', 'done': '합격'}


class StockView(APIView):
    """재고 LOT 검사 현황: 잔량이 있는 LOT마다 걸리는 검사(수입·공정·출하)와 그 단계. 할 일(대기·기준 없음)이 먼저.
    걸리는 검사 = 작업지시 없는 LOT 수입, 작업지시 LOT 공정, 완제품 출하, 그리고 이미 해 본 구분."""
    schema = None

    def get(self, request):
        require_perm(request.user, PERM)
        from core.models import WorkResult
        q = request.query_params.get('q', '').strip()
        lots = _stocked(Lot.objects.select_related('item', 'work_order__process')).exclude(left=0).order_by('created_at', 'pk')
        if q:
            lots = lots.filter(Q(number__icontains=q) | Q(item__code__icontains=q) | Q(item__name__icontains=q) | Q(supplier__icontains=q))
        lots = list(lots)
        # 공정: 그 LOT의 마지막 작업 실적 공정 → 작업지시 공정 → 작업지시 없으면 입고
        procs = {}
        for lot_id, code, name in (WorkResult.objects.filter(lot__in=[x.pk for x in lots]).order_by('started_at', 'pk')
                                   .values_list('lot_id', 'step__process__code', 'step__process__name')):
            procs[lot_id] = (code, name)
        for x in lots:
            p = x.work_order and x.work_order.process
            x.stage = procs.get(x.pk) or ((p.code, p.name) if p else ('', '입고') if x.work_order_id is None else ('~', '공정 미지정'))
        last = {}  # (lot, 구분) → 마지막 판정. 오래된 것부터 덮어쓴다.
        for lot_id, t, res in (Inspection.objects.filter(lot__in=[x.pk for x in lots])
                               .order_by('inspected_at', 'pk').values_list('lot_id', 'spec__inspection_type', 'result')):
            last[lot_id, t] = res
        specs, names, rows = {}, dict(InspectionSpec.TYPES), []
        for x in lots:
            types = {t for t, on in ((InspectionSpec.INCOMING, x.work_order_id is None), (InspectionSpec.PROCESS, x.work_order_id is not None),
                                     (InspectionSpec.OUTGOING, x.item.item_type == Item.FINISHED)) if on}
            types |= {t for (lid, t) in last if lid == x.pk}
            checks = []
            for t in names:
                if t not in types:
                    continue
                if (x.pk, t) in last:
                    res = last[x.pk, t]
                    checks.append({'type': t, 'type_display': names[t], 'state': 'done' if res == Inspection.PASS else 'ng' if res else 'open', 'spec_id': None})
                    continue
                key = (x.item_id, t)
                if key not in specs:
                    specs[key] = getattr(InspectionSpec.current(x.item, t), 'pk', None)
                checks.append({'type': t, 'type_display': names[t], 'state': 'wait' if specs[key] else 'nospec', 'spec_id': specs[key]})
            todo = next((c for c in checks if c['state'] in ('wait', 'nospec', 'open')), None)
            ng = next((c for c in checks if c['state'] == 'ng'), None)
            step = (f"{todo['type_display']} {STATE_TEXT[todo['state']]}" if todo and todo['state'] != 'nospec'
                    else '검사기준 없음' if todo else f"{ng['type_display']} 불합격" if ng else '검사 완료' if checks else '검사 없음')
            rows.append({**_lot(x, x.held), 'on_hand': _qty(x.left), 'work_order': x.work_order_id is not None, 'stage': x.stage[1],
                         'created_at': timezone.localtime(x.created_at).isoformat(), 'checks': checks, 'next': step, 'todo': todo is not None})
        rows.sort(key=lambda r: not r['todo'])  # 안정 정렬: 할 일 먼저, 그 안은 오래된 순
        stages = [name for _, name in sorted({x.stage for x in lots})]
        # 보류 LOT은 정상 검사 대기가 아니다 → 본 목록에서 빼고 보류 사유(부적합)와 함께 따로
        held = [r for r in rows if r['on_hold']]
        reasons = {}
        for h in (Hold.objects.filter(lot__in=[r['id'] for r in held], released_at__isnull=True)
                  .select_related('nonconformance').order_by('created_at', 'pk')):
            reasons.setdefault(h.lot_id, []).append({'nc_id': h.nonconformance_id, 'nc_number': h.nonconformance.number,
                                                     'reason': h.nonconformance.description[:120],
                                                     'created_at': timezone.localtime(h.created_at).isoformat()})
        rows = [r for r in rows if not r['on_hold']]
        return Response({'rows': rows[:500], 'count': len(rows), 'stages': stages,
                         'held': [{**r, 'holds': reasons.get(r['id'], [])} for r in held[:500]]})


class ItemFlowView(APIView):
    """품목 공정 흐름: BOM 아래로 내려가며 품목마다 라우팅 공정과 걸리는 검사·기준 상태·대기 LOT 수."""
    schema = None

    def get(self, request, item_id):
        require_perm(request.user, 'core.view_item')
        return Response(_flow(get_object_or_404(Item, pk=item_id), None, frozenset()))


class LotLookupView(APIView):
    schema = None

    def get(self, request):
        require_perm(request.user, PERM)
        number = request.query_params.get('number', '').strip()
        if not number:
            return _bad('LOT 번호를 입력하세요.', 'number')
        lot = Lot.objects.filter(number=number).select_related('item').first()
        if lot:
            return Response({'lot': _lot(lot), 'specs': _specs(lot)})
        body = {'detail': '등록되지 않은 LOT입니다.', 'can_receive': request.user.has_perm('core.add_lot')}
        if body['can_receive']:  # 입고 권한이 없으면 품목·공급자 목록도 주지 않는다
            with_spec = InspectionSpec.objects.filter(approved_at__isnull=False).values('item')
            body['items'] = [{'value': i.pk, 'label': str(i)} for i in Item.objects.filter(pk__in=with_spec).order_by('code')]
            body['suppliers'] = list(Lot.objects.exclude(supplier='').order_by('supplier')
                                     .values_list('supplier', flat=True).distinct())
        return Response(body, status=404)


class ReceiveView(APIView):
    schema = None

    def post(self, request):
        require_perm(request.user, PERM)
        require_perm(request.user, 'core.add_lot')
        d = request.data
        if not isinstance(d, dict):
            return _bad(BAD_BODY)
        qty = d.get('qty')
        qty = str(qty) if isinstance(qty, (int, float)) and not isinstance(qty, bool) else _str(qty)
        item_id = _int(d.get('item'))
        item = Item.objects.filter(pk=item_id).first() if item_id else None
        try:
            lot, created = receive_lot(_str(d.get('number')).strip(), item, qty, _str(d.get('supplier')))
        except ValidationError:
            return _bad(RECEIVE_MSG)
        return Response({'lot': _lot(lot), 'specs': _specs(lot), 'created': created}, status=201 if created else 200)


class FormView(APIView):
    schema = None

    def get(self, request, lot_id, spec_id):
        from qms.views import DEFECT_TYPES  # 옛 화면과 같은 목록(옮기지 않는다)
        require_perm(request.user, PERM)
        lot = get_object_or_404(Lot.objects.select_related('item'), pk=lot_id)
        spec = get_object_or_404(InspectionSpec, pk=spec_id, approved_at__isnull=False)
        try:  # 품번·최신 승인본을 판정 때와 같은 규칙으로 미리 확인한다 (값을 다 넣은 뒤에 거부되지 않게)
            Inspection(lot=lot, spec=spec).clean()
        except ValidationError as e:
            return _bad(e.messages[0])
        usable = usable_gauges()

        def pick(c):
            g = pick_gauge(c, usable)
            return g.pk if g else None

        def options(c):  # 규격을 못 덮는 계측기는 목록에 없다(서버도 판정 때 다시 거부한다)
            return [{'value': g.pk, 'label': f'{g} · {g.ranges_text() or "범위 미등록"}'} for g in fitting_gauges(c, usable)]

        chars = spec.characteristics.select_related('plan_line').order_by('pk')
        return Response({
            'lot': _lot(lot), 'spec': {'id': spec.pk, 'title': str(spec), 'sampling': spec.sampling},
            'characteristics': [{'id': c.pk, 'name': c.name, 'spec_text': c.spec_text(), 'unit': c.unit,
                                 'is_variable': c.is_variable, 'special': c.special, 'gauge_kind': gauge_kind(c),
                                 'gauge': pick(c) if c.is_variable else None, 'gauges': options(c) if c.is_variable else [],
                                 'gauge_note': gauge_note(c, usable)}
                                for c in chars],
            'defect_types': DEFECT_TYPES,
            'done': Inspection.objects.filter(lot=lot, spec__inspection_type=spec.inspection_type).exists(),  # 재검사 확인용
            'watch': lot.supplier_watch() if spec.inspection_type == InspectionSpec.INCOMING else '',
        })


class CheckView(APIView):
    """입력 즉시 항목별 합부(저장하지 않음). 숫자가 아니거나 OK/NG가 아니면 null."""
    schema = None

    def post(self, request):
        require_perm(request.user, PERM)
        d = request.data
        if not isinstance(d, dict) or not isinstance(d.get('values'), dict) or _int(d.get('spec')) is None:
            return _bad(BAD_BODY)
        spec = get_object_or_404(InspectionSpec, pk=_int(d['spec']))
        raw = d['values']
        results = {}
        for c in spec.characteristics.all():
            if str(c.pk) in raw:
                v = raw[str(c.pk)]
                m = measurement(c, v) if isinstance(v, str) else None
                results[str(c.pk)] = None if m is None else m.passed
        return Response({'results': results})


class SubmitView(APIView):
    """판정. 실패하면 검사·측정값은 하나도 남지 않는다(submit_inspection의 트랜잭션)."""
    schema = None

    def post(self, request):
        require_perm(request.user, PERM)
        d = request.data
        if not isinstance(d, dict):
            return _bad(BAD_BODY)
        if not isinstance(d.get('values'), dict):
            return _bad('측정값 형식이 올바르지 않습니다.', 'values')
        lot_id, spec_id = _int(d.get('lot')), _int(d.get('spec'))
        if lot_id is None or spec_id is None:
            return _bad(BAD_BODY)
        gauge = None
        if d.get('gauge') is not None:
            gauge_id = _int(d['gauge'])
            if gauge_id is None:
                return _bad(BAD_BODY, 'gauge')
            gauge = Gauge.objects.filter(pk=gauge_id).first()
            if gauge is None:
                return _bad('계측기를 찾을 수 없습니다.', 'gauge')
        lot, spec = get_object_or_404(Lot, pk=lot_id), get_object_or_404(InspectionSpec, pk=spec_id)
        gauges = {}  # 항목별 계측기 {검사항목 id: 계측기 id}. 비면 위 gauge를 모든 계량형 항목에 쓴다
        raw = d.get('gauges') or {}
        if not isinstance(raw, dict):
            return _bad(BAD_BODY, 'gauges')
        for k, v in raw.items():
            cid, gid = _int(k), _int(v)
            if cid is None or gid is None:
                return _bad(BAD_BODY, 'gauges')
            g = Gauge.objects.filter(pk=gid).first()
            if g is None:
                return _bad('계측기를 찾을 수 없습니다.', 'gauges')
            gauges[cid] = g
        qty = d.get('defect_qty')
        qty = str(qty) if isinstance(qty, (int, float)) and not isinstance(qty, bool) else (qty if isinstance(qty, str) else None)
        try:
            insp = submit_inspection(lot, spec, request.user, gauge, _values(d['values']), _str(d.get('defect_type')), qty, gauges)
        except ValidationError as e:
            return _bad(' '.join(e.messages))
        nc = insp.nonconformance
        return Response({'id': insp.pk, 'result': insp.result, 'result_display': insp.get_result_display(),
                         'nonconformance': {'id': nc.pk, 'number': nc.number} if nc else None}, status=201)


UPLOAD_LABEL = '측정 원자료(검사 판정)'


class UploadView(APIView):
    """측정 원자료 업로드(docs/data-flow.md 5절). GET은 미리보기 열, POST(file, commit 0|1)는 판정한다. 올린 사람이 검사원."""
    schema = None
    parser_classes = [MultiPartParser]

    def get(self, request):
        require_perm(request.user, PERM)
        return Response({'label': UPLOAD_LABEL, 'columns': UPLOAD_RESULT, 'guide': UPLOAD_GUIDE})

    def post(self, request):
        require_perm(request.user, PERM)
        d = request.data
        if not d.get('file'):
            return _bad('파일을 선택하세요.', 'file')
        if d.get('commit') not in ('0', '1'):
            return _bad('commit 값이 올바르지 않습니다.', 'commit')
        if d['commit'] == '0':
            count, errors, rows = upload_measurements(d['file'], request.user, True)
            return Response({'count': count, 'errors': errors, 'rows': rows})
        with transaction.atomic():
            count, errors, rows = upload_measurements(d['file'], request.user, False)
            if not errors:
                ImportLog.keep(Inspection, UPLOAD_LABEL, d['file'], request.user, count)
        return Response({'count': count, 'errors': errors, 'rows': rows})


class UploadTemplateView(APIView):
    schema = None

    def get(self, request):
        fmt = request.query_params.get('kind', 'csv')
        if fmt not in ('csv', 'xlsx'):
            return _bad('양식 형식은 csv 또는 xlsx입니다.', 'kind')
        require_perm(request.user, PERM)
        if fmt == 'xlsx':
            r = HttpResponse(upload_template_xlsx(), content_type=XLSX)
        else:
            r = HttpResponse(upload_template(), content_type='text/csv; charset=utf-8')
        r['Content-Disposition'] = content_disposition_header(True, f'측정 원자료 양식.{fmt}')
        return r


LIST_COLUMNS = ['검사 일시', 'LOT', '품번', '품명', '공급자', '검사기준', '검사자', '판정', '부적합']
VIEW_PERM = 'qms.view_inspection'


def _who(u):
    return (u.get_full_name() or u.username) if u else ''


def _day(x):
    return timezone.localtime(x).strftime('%Y-%m-%d %H:%M')


class InspectionListView(APIView):
    schema = None

    def get(self, request):
        require_perm(request.user, VIEW_PERM)
        tab = request.query_params.get('tab')
        tab = tab if tab in dict(InspectionSpec.TYPES) else InspectionSpec.INCOMING
        q = request.query_params.get('q', '').strip()
        qs = (Inspection.objects.filter(spec__inspection_type=tab)
              .select_related('lot__item', 'spec', 'inspector', 'nonconformance').order_by('-inspected_at', '-pk'))
        if q:
            qs = qs.filter(Q(lot__number__icontains=q) | Q(lot__item__code__icontains=q) | Q(lot__supplier__icontains=q))
        sorts, filters = listing.field_controls(Inspection, ('inspected_at', 'result', 'inspector'),
                                                Inspection.objects.filter(spec__inspection_type=tab))
        sorts.update(lot_number='lot__number', item_code='lot__item__code', item_name='lot__item__name',
                     supplier='lot__supplier', spec_title='spec__item__code', inspector='inspector__username')
        qs = listing.apply(qs, request.query_params, sorts, filters, ('-inspected_at', '-pk'))
        if request.query_params.get('export') in ('xlsx', 'pdf'):
            rows = [[_day(x.inspected_at), x.lot.number, x.lot.item.code, x.lot.item.name, x.lot.supplier, str(x.spec),
                     _who(x.inspector), x.get_result_display() or '미판정', x.nonconformance.number if x.nonconformance else '']
                    for x in qs]
            return export_table(request, '검사 기록', LIST_COLUMNS, rows)
        try:
            page = min(max(int(request.query_params.get('page', 1)), 1), 10**6)
        except ValueError:
            page = 1
        summary = qs.aggregate(total=Count('pk'), passed=Count('pk', filter=Q(result=Inspection.PASS)),
                               failed=Count('pk', filter=Q(result=Inspection.FAIL)), pending=Count('pk', filter=Q(result='')))
        count = summary['total']
        start = (page - 1) * PAGE_SIZE
        return Response({'count': count, 'page': page, 'has_more': start + PAGE_SIZE < count, 'summary': summary,
                         'filters': listing.public(filters), 'sortable': sorted(sorts), 'results': [
            {'id': x.pk, 'inspected_at': timezone.localtime(x.inspected_at).isoformat(), 'lot_number': x.lot.number, 'item_code': x.lot.item.code,
             'item_name': x.lot.item.name, 'supplier': x.lot.supplier, 'spec_title': str(x.spec), 'inspector': _who(x.inspector),
             'result': x.result, 'result_display': x.get_result_display() or '미판정',
             'nc_number': x.nonconformance.number if x.nonconformance else ''} for x in qs[start:start + PAGE_SIZE]]})


def _inspection(pk):
    return get_object_or_404(Inspection.objects.select_related('lot__item', 'spec__item', 'spec__approved_by', 'inspector',
                                                               'nonconformance'), pk=pk)


def _num(d):
    return format(d.normalize(), 'f') if d is not None else None


def _decimals(c):
    """표시 자릿수 = 하한·상한 중 소수 자릿수가 큰 쪽. 계수형은 None."""
    if not c.is_variable:
        return None
    return max(max(0, -d.normalize().as_tuple().exponent) for d in (c.lsl, c.usl) if d is not None)


def _measurement(m):
    c = m.characteristic
    return {'name': c.name, 'spec_text': c.spec_text(),
            'value': (_num(m.value) if c.is_variable else {True: 'OK', False: 'NG'}.get(m.ok)),
            'gauge': m.gauge.number if m.gauge else '', 'passed': m.passed,
            'lsl': _num(c.lsl), 'usl': _num(c.usl), 'unit': c.unit, 'is_variable': c.is_variable, 'special': c.special,
            'decimals': _decimals(c), 'gauge_name': m.gauge.name if m.gauge else ''}


class InspectionDetailView(APIView):
    schema = None

    def get(self, request, pk):
        require_perm(request.user, VIEW_PERM)
        x = _inspection(pk)
        ct = ContentType.objects.get_for_model(Inspection)
        nc = x.nonconformance
        capas = Capa.objects.filter(source_type=ContentType.objects.get_for_model(Nonconformance), source_id=nc.pk).order_by('pk') if nc else []
        return Response({
            'id': x.pk, 'title': str(x), 'status': x.get_result_display() or '미판정',
            'lot': {'id': x.lot.pk, 'number': x.lot.number, 'trace_url': trace_url(x.lot.number),
                    'supplier': x.lot.supplier, 'qty': _qty(x.lot.qty)},
            'item': {'code': x.lot.item.code, 'name': x.lot.item.name},
            'spec': {'id': x.spec.pk, 'title': str(x.spec), 'sampling': x.spec.sampling, 'revision': x.spec.revision,
                     'approved_by': _who(x.spec.approved_by),
                     'approved_at': timezone.localtime(x.spec.approved_at).isoformat() if x.spec.approved_at else None},
            'inspector': _who(x.inspector), 'inspected_at': timezone.localtime(x.inspected_at).isoformat(),
            'nonconformance': {'id': nc.pk, 'number': nc.number,
                               'url': record_url(nc)} if nc else None,
            'measurements': [_measurement(m) for m in x.measurements.select_related('characteristic', 'gauge').order_by('pk')],
            'capa': [{'id': c.pk, 'number': c.number, 'url': record_url(c)}
                     for c in capas],
            'templates': [{'id': t.pk, 'name': t.name, 'url': reverse('excel_report', args=[t.pk, x.pk])}
                          for t in ExcelTemplate.objects.filter(target=ct)],
        })


class InspectionDocumentView(APIView):
    schema = None

    def get(self, request, pk):
        require_perm(request.user, VIEW_PERM)
        x = _inspection(pk)
        doc = x.document()
        if request.query_params.get('export') == 'xlsx':
            return xlsx_response(document_xlsx(doc), f'{x.lot.number}_{x.spec.get_inspection_type_display()}성적서.xlsx')
        return Response(doc)


def _ledger_value(m):
    return {'value': _num(m.value) if m.characteristic.is_variable else {True: 'OK', False: 'NG'}.get(m.ok), 'passed': m.passed}


class LedgerView(APIView):
    """검사 관리대장(수입·공정·출하). 한 줄이 검사 한 건. 품목을 고르면 그 품목 최신 승인 기준의 검사항목이 열로 붙는다.
    새 줄 입력은 화면이 기존 inspect/lot·form·check·submit을 그대로 쓴다(판정 규칙은 submit_inspection 한 곳)."""
    schema = None

    def get(self, request):
        require_perm(request.user, VIEW_PERM)
        p = request.query_params
        kind = p.get('type') if p.get('type') in dict(InspectionSpec.TYPES) else InspectionSpec.INCOMING
        approved = InspectionSpec.objects.filter(inspection_type=kind, approved_at__isnull=False)
        items = Item.objects.filter(pk__in=approved.values('item')).order_by('code')
        item = items.filter(pk=_int(p.get('item'))).first() if _int(p.get('item')) is not None else None
        spec = InspectionSpec.current(item, kind) if item else None
        chars = list(spec.characteristics.order_by('pk')) if spec else []
        qs = (Inspection.objects.filter(spec__inspection_type=kind)
              .select_related('lot__item', 'lot__work_order', 'inspector', 'nonconformance').order_by('-inspected_at', '-pk'))
        if item:
            qs = qs.filter(lot__item=item).prefetch_related('measurements__characteristic')
        q = p.get('q', '').strip()
        if q:
            qs = qs.filter(Q(lot__number__icontains=q) | Q(lot__supplier__icontains=q) | Q(lot__work_order__number__icontains=q))
        incoming = kind == InspectionSpec.INCOMING

        def source(x):
            return x.lot.supplier if incoming else (x.lot.work_order.number if x.lot.work_order else '')

        def values(x):  # 옛 개정으로 잰 값도 항목 이름으로 맞춘다
            return {m.characteristic.name: _ledger_value(m) for m in x.measurements.all()} if item else {}

        if p.get('export') in ('xlsx', 'pdf'):
            head = ['검사 일시', 'LOT', '품번', '품명', '공급자' if incoming else '작업지시', '검사자',
                    *[f'{c.name} ({c.spec_text()})' for c in chars], '판정', '부적합']
            rows = []
            for x in qs:
                v = values(x)
                rows.append([_day(x.inspected_at), x.lot.number, x.lot.item.code, x.lot.item.name, source(x), _who(x.inspector),
                             *[(v.get(c.name) or {}).get('value') or '' for c in chars],
                             x.get_result_display() or '미판정', x.nonconformance.number if x.nonconformance else ''])
            name = f'{dict(InspectionSpec.TYPES)[kind]} 관리대장'
            cond = [('품목', str(item) if item else '전체')] + ([('검색', q)] if q else [])
            return export_table(request, name, head, rows, head=cond, formal=True)  # CI 양식(회사 이름·작성/승인 칸)
        try:
            page = min(max(int(p.get('page', 1)), 1), 10**6)
        except ValueError:
            page = 1
        count = qs.count()
        start = (page - 1) * PAGE_SIZE
        return Response({
            'type': kind, 'item': item.pk if item else None, 'spec_id': spec.pk if spec else None,
            'items': [{'value': i.pk, 'label': str(i)} for i in items],
            'columns': [{'name': c.name, 'spec_text': c.spec_text(), 'is_variable': c.is_variable} for c in chars],
            'count': count, 'page': page, 'has_more': start + PAGE_SIZE < count,
            'rows': [{'id': x.pk, 'inspected_at': timezone.localtime(x.inspected_at).isoformat(), 'lot_number': x.lot.number,
                      'item_code': x.lot.item.code, 'item_name': x.lot.item.name, 'source': source(x), 'inspector': _who(x.inspector),
                      'result': x.result, 'result_display': x.get_result_display() or '미판정',
                      'nc_number': x.nonconformance.number if x.nonconformance else '',
                      'nc_url': record_url(x.nonconformance) if x.nonconformance else '', 'values': values(x)}
                     for x in qs[start:start + PAGE_SIZE]]})
