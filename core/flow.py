"""업무 흐름: 수주 줄마다 수주 → 발주 → 입고(수입검사) → 작업지시 → 공정별 생산(인계 결재) → 출하검사 → 출하 단계 상태.
발주·입고는 작업지시 LOT의 투입 계보(Lot.ancestors)에서 발주 품목이 있는 LOT으로 잇는다. 상태: done·active·wait·sign·late·ng·none."""
from django.utils import timezone

from .models import Lot, SalesOrderLine, result_text
from .relations import record_url, trace_url


def _f(v):
    return float(v or 0)


def _insp_stage(key, title, lots, itype):
    """검사 단계: LOT별 최근 검사 판정. 불합격·보류 → ng, 모두 합격 → done, 나머지 → wait."""
    if not lots:
        return {'key': key, 'title': title, 'state': 'none', 'summary': '대상 LOT 없음', 'items': []}
    items = []
    for lot in lots:
        insp = lot.latest_inspection(itype)
        res = insp.result if insp else ''
        state = 'ng' if res == 'FAIL' or lot.on_hold else 'done' if res == 'PASS' else 'wait'
        items.append({'label': lot.number, 'sub': result_text(insp) + (' · 보류' if lot.on_hold else ''), 'state': state,
                      'url': record_url(insp) if insp else trace_url(lot.number)})
    states = {i['state'] for i in items}
    state = 'ng' if 'ng' in states else 'done' if states == {'done'} else 'wait'
    done = sum(i['state'] == 'done' for i in items)
    return {'key': key, 'title': title, 'state': state, 'summary': f'합격 {done}/{len(items)} LOT', 'items': items}


def _steps(line, wos):
    """라우팅 공정마다 양품 합·인계 결재 대기. 공정 담당자가 있으면 결재 안 된 양품 실적이 있을 때 sign."""
    target = sum((w.planned_qty for w in wos), 0) or line.qty
    out = []
    for step in line.item.routing.select_related('process__owner'):
        results = list(step.results.filter(work_order__in=wos).order_by('-started_at', '-pk'))
        good = sum((r.good_qty for r in results), 0)
        pending = [r for r in results if step.process.owner_id and r.good_qty > 0 and r.handover_at is None]
        state = ('wait' if not results else 'sign' if pending else 'done' if good >= target else 'active')
        pick = pending[-1] if pending else results[0] if results else None
        out.append({'seq': step.seq, 'process': step.process.name, 'owner': str(step.process.owner or ''),
                    'good': _f(good), 'target': _f(target), 'pending': len(pending), 'state': state,
                    'url': record_url(pick) if pick else None})
    return out


def _row(line, today):
    so = line.order
    wos = list(line.work_orders.all())
    lots = list(Lot.objects.filter(work_order__in=wos).select_related('item').order_by('number'))
    sources = {a.pk: a for lot in lots for a in lot.ancestors() if a.po_line_id}
    raw = sorted(sources.values(), key=lambda a: a.number)
    po_lines = {a.po_line_id: a.po_line for a in raw}

    stages = [{'key': 'order', 'title': '수주', 'state': 'done', 'summary': f'{so.number} · {_f(line.qty):g}개',
               'items': [{'label': so.number, 'sub': f'납기 {line.due}', 'state': 'done', 'url': record_url(so)}]}]

    items = []
    for pl in sorted(po_lines.values(), key=lambda p: (p.order.number, p.line_no)):
        got = pl.received_qty
        st = 'done' if got >= pl.qty else 'late' if pl.due_on < today else 'active'
        items.append({'label': f'{pl.order.number}-{pl.line_no}', 'sub': f'{pl.order.supplier} · 입고 {_f(got):g}/{_f(pl.qty):g}',
                      'state': st, 'url': record_url(pl.order)})
    states = {i['state'] for i in items}
    stages.append({'key': 'purchase', 'title': '발주', 'items': items,
                   'state': 'none' if not items else 'late' if 'late' in states else 'done' if states == {'done'} else 'active',
                   'summary': f'발주 {len(items)}건' if items else '투입 계보에 연결된 발주 없음'})
    stages.append(_insp_stage('incoming', '입고·수입검사', raw, 'INCOMING'))

    items = [{'label': w.number, 'sub': f'{w.get_status_display()} · {w.progress or 0:.0f}%',
              'state': 'done' if w.status == w.DONE else 'active' if w.status == w.RUNNING else 'wait', 'url': record_url(w)}
             for w in wos]
    states = {i['state'] for i in items}
    stages.append({'key': 'work_order', 'title': '작업지시', 'items': items,
                   'state': 'wait' if not items else 'done' if states == {'done'} else 'active' if states & {'active', 'done'} else 'wait',
                   'summary': f'작업지시 {len(items)}건' if items else '작업지시 없음'})

    steps = _steps(line, wos)
    states = {s['state'] for s in steps}
    stages.append({'key': 'production', 'title': '생산', 'items': [], 'steps': steps,
                   'state': 'none' if not steps else 'sign' if 'sign' in states else 'done' if states == {'done'} else
                   'wait' if states == {'wait'} else 'active',
                   'summary': f'인계 결재 대기 {sum(s["pending"] for s in steps)}건' if 'sign' in states else f'공정 {len(steps)}개'})

    shipped_lots = {s.lot for s in line.shipments.select_related('lot__item')}
    stages.append(_insp_stage('outgoing', '출하검사', sorted(set(lots) | shipped_lots, key=lambda x: x.number), 'OUTGOING'))

    shipped = line.shipped_qty
    late = line.due < today
    st = 'done' if shipped >= line.qty else 'late' if late else 'active' if shipped else 'wait'
    stages.append({'key': 'shipment', 'title': '출하', 'state': st, 'summary': f'출하 {_f(shipped):g}/{_f(line.qty):g} · {line.otd}',
                   'items': [{'label': str(s.lot), 'sub': f'{_f(s.qty):g}개 · {timezone.localtime(s.shipped_at):%m-%d}', 'state': 'done',
                              'url': record_url(s)} for s in line.shipments.select_related('lot')]})
    return {'id': line.pk, 'line_no': line.line_no, 'item': f'{line.item.code} {line.item.name}', 'qty': _f(line.qty),
            'due': line.due, 'status': so.status,
            'order': {'number': so.number, 'customer': str(so.customer), 'customer_po_no': so.customer_po_no, 'url': record_url(so)},
            'stages': stages}


def lines(done=False, limit=50):
    """취소 안 된 수주 줄(최근 수주 먼저). done=False면 완료된 수주는 뺀다."""
    today = timezone.localdate()
    qs = (SalesOrderLine.objects.filter(order__cancelled_on__isnull=True).select_related('order__customer', 'item')
          .order_by('-order__ordered_on', '-order__pk', 'line_no'))
    rows = []
    for line in qs:
        if not done and line.order.status == '완료':
            continue
        rows.append(_row(line, today))
        if len(rows) >= limit:
            break
    return rows
