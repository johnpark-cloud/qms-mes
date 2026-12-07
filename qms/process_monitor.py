"""공정 현황: 진행 중 작업지시가 있는 품목마다 라우팅 공정 순서대로 실적과 그 공정 검사 특성의 SPC 상태를 모은다.

특성은 관리계획서 줄(plan_line)의 공정으로 공정에 붙는다. 공정이 없는 특성은 「공정 미지정」으로 따로 보인다.
SPC 계산은 SPC 관리도 화면과 같은 함수(qms/spc.py control_chart, Characteristic.spc_series)를 쓴다.
"""
from django.db.models import Sum

from core.models import WorkOrder, WorkResult
from qms import spc
from qms.models import Characteristic, InspectionSpec

RECENT = 5  # 최근 이 개수 점 안에 경보가 있으면 「경보」
CPK_OK = 1.33  # 이보다 낮으면 「주의」


def _f(v):
    return None if v is None else float(v)


def char_status(char):
    """특성 하나의 SPC 상태: alarm(최근 경보) / watch(Cpk 부족) / stable / nodata(관리도를 못 그림)."""
    base = {'id': char.pk, 'name': char.name, 'type': char.spec.get_inspection_type_display(), 'special': char.special,
            'unit': char.unit, 'lsl': _f(char.lsl), 'usl': _f(char.usl), 'cpk': None, 'last': None, 'points': [],
            'alarms': [], 'limits': None}
    try:
        res = spc.control_chart(char.spc_series(limit=30), char.lsl, char.usl)
    except ValueError as e:
        return {**base, 'status': 'nodata', 'message': str(e)}
    pts = res['points']
    alarms = sorted({a for p in pts[-RECENT:] for a in p['alarms']})
    cpk = _f(res['cpk'])
    status = 'alarm' if alarms else 'watch' if cpk is not None and cpk < CPK_OK else 'stable'
    return {**base, 'status': status, 'cpk': cpk, 'last': _f(pts[-1]['xbar']), 'alarms': alarms,
            'points': [{'v': _f(p['xbar']), 'alarm': bool(p['alarms'])} for p in pts],
            'limits': {k: _f(res['limits'][k]) for k in ('ucl', 'cl', 'lcl')}}


def _chars(item):
    """품목의 지금 쓰는(승인 최신) 검사기준 특성들."""
    specs = [s for t in sorted(InspectionSpec.types_for(item)) if (s := InspectionSpec.current(item, t))]
    return (Characteristic.objects.filter(spec__in=specs).select_related('spec__item', 'plan_line')
            .order_by('spec__inspection_type', 'pk'))


def item_board(item, orders, with_spc=True):
    steps = list(item.routing.select_related('process').order_by('seq'))
    results = WorkResult.objects.filter(work_order__in=orders)
    by_process, rows = {}, []
    for s in steps:
        mine = results.filter(step=s)
        t = mine.aggregate(i=Sum('input_qty'), g=Sum('good_qty'), d=Sum('defect_qty'))
        inp, good, bad = (float(t[k] or 0) for k in 'igd')
        last = mine.select_related('lot', 'operator').order_by('-started_at', '-pk').first()
        row = {'seq': s.seq, 'process': str(s.process), 'input': inp, 'good': good, 'defect': bad,
               'defect_rate': round(bad / inp * 100, 2) if inp else None, 'chars': [],
               'last': last and {'lot': str(last.lot or ''), 'lot_id': last.lot_id, 'at': last.started_at.isoformat(),
                                 'operator': str(last.operator or '')}}
        by_process.setdefault(s.process_id, row)  # 같은 공정이 두 번 나오면 첫 공정에 붙인다
        rows.append(row)
    other = []
    if with_spc:
        for c in _chars(item):
            pid = c.plan_line.process_id if c.plan_line else None
            (by_process[pid]['chars'] if pid in by_process else other).append(char_status(c))
    return {'id': item.pk, 'code': item.code, 'name': item.name, 'steps': rows, 'other_chars': other,
            'orders': [{'id': o.pk, 'number': o.number, 'planned_qty': float(o.planned_qty), 'progress': o.progress,
                        'due_date': o.due_date and o.due_date.isoformat()} for o in orders]}


def board(with_spc=True):
    """진행 중(RUNNING) 작업지시의 품목별 공정 현황."""
    groups = {}
    for wo in WorkOrder.objects.filter(status=WorkOrder.RUNNING).select_related('item').order_by('item__code', 'number'):
        groups.setdefault(wo.item, []).append(wo)
    return [item_board(item, orders, with_spc) for item, orders in groups.items()]
