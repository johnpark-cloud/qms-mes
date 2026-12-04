"""업무 흐름: 수주 줄마다 수주 → 발주 → 입고(수입검사) → 작업지시 → 공정별 생산(인계 결재) → 출하검사 → 출하 단계 상태.
수주 없는 사내 작업지시(반제품·재고 생산)는 발주 → 입고검사 → 작업지시 → 생산 → 출하검사 줄로 따로 보인다.
발주·입고는 작업지시 LOT의 투입 계보(Lot.ancestors)에서 발주 품목이 있는 LOT으로 잇는다. 상태: done·active·wait·sign·late·ng·none."""
from django.utils import timezone

from .models import BomLine, Item, Lot, SalesOrderLine, WorkOrder, result_text
from .relations import record_url, trace_url

# 영업·생산·품질 누구든 볼 수 있다(core/nav.py 홈 묶음, core/api/views.py FlowView)
PERMS = ('core.view_salesorder', 'core.view_workorder', 'qms.view_inspection')


def can_view(user):
    return any(user.has_perm(p) for p in PERMS)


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


def _steps(item, qty, wos):
    """라우팅 공정마다 양품 합·인계 결재 대기. 공정 담당자가 있으면 결재 안 된 양품 실적이 있을 때 sign."""
    target = sum((w.planned_qty for w in wos), 0) or qty
    out = []
    for step in item.routing.select_related('process__owner'):
        results = list(step.results.filter(work_order__in=wos).order_by('-started_at', '-pk'))
        good = sum((r.good_qty for r in results), 0)
        pending = [r for r in results if step.process.owner_id and r.good_qty > 0 and r.handover_at is None]
        state = ('wait' if not results else 'sign' if pending else 'done' if good >= target else 'active')
        pick = pending[-1] if pending else results[0] if results else None
        out.append({'seq': step.seq, 'process': step.process.name, 'owner': str(step.process.owner or ''),
                    'good': _f(good), 'target': _f(target), 'pending': len(pending), 'state': state,
                    'url': record_url(pick) if pick else None})
    return out


def _middle(item, qty, wos, today):
    """발주 → 입고검사 → 작업지시 → 생산 단계와 작업지시 LOT. 수주 줄·사내 작업지시가 함께 쓴다."""
    lots = list(Lot.objects.filter(work_order__in=wos).select_related('item').order_by('number'))
    sources = {a.pk: a for lot in lots for a in lot.ancestors() if a.po_line_id}
    raw = sorted(sources.values(), key=lambda a: a.number)
    po_lines = {a.po_line_id: a.po_line for a in raw}

    stages, items = [], []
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

    stages.append({'key': 'production', 'title': '생산', 'items': [], **_production(_steps(item, qty, wos))})
    return stages, lots


def _production(steps):
    """공정 단계 상태·요약: 결재 대기 > 모두 완료 > 모두 대기 > 진행."""
    states = {s['state'] for s in steps}
    return {'steps': steps, 'state': 'none' if not steps else 'sign' if 'sign' in states else 'done' if states == {'done'} else
            'wait' if states == {'wait'} else 'active',
            'summary': f'인계 결재 대기 {sum(s["pending"] for s in steps)}건' if 'sign' in states else f'공정 {len(steps)}개'}


def _current(stages):
    """현재 단계: 끝나지 않은 첫 단계, 모두 끝났으면 마지막 단계."""
    s = next((s for s in stages if s['state'] not in ('done', 'none')), stages[-1] if stages else None)
    return {'title': s['title'], 'state': s['state']} if s else None


def _row(line, today):
    so = line.order
    wos = list(line.work_orders.all())
    stages, lots = _middle(line.item, line.qty, wos, today)
    stages.insert(0, {'key': 'order', 'title': '수주', 'state': 'done', 'summary': f'{so.number} · {_f(line.qty):g}개',
                      'items': [{'label': so.number, 'sub': f'납기 {line.due}', 'state': 'done', 'url': record_url(so)}]})

    shipped_lots = {s.lot for s in line.shipments.select_related('lot__item')}
    stages.append(_insp_stage('outgoing', '출하검사', sorted(set(lots) | shipped_lots, key=lambda x: x.number), 'OUTGOING'))

    shipped = line.shipped_qty
    late = line.due < today
    st = 'done' if shipped >= line.qty else 'late' if late else 'active' if shipped else 'wait'
    stages.append({'key': 'shipment', 'title': '출하', 'state': st, 'summary': f'출하 {_f(shipped):g}/{_f(line.qty):g} · {line.otd}',
                   'items': [{'label': str(s.lot), 'sub': f'{_f(s.qty):g}개 · {timezone.localtime(s.shipped_at):%m-%d}', 'state': 'done',
                              'url': record_url(s)} for s in line.shipments.select_related('lot')]})
    return {'key': f'so-{line.pk}', 'id': line.pk, 'item_id': line.item_id, 'line_no': line.line_no, 'item': f'{line.item.code} {line.item.name}', 'qty': _f(line.qty),
            'due': line.due, 'status': so.status,
            'order': {'number': so.number, 'customer': str(so.customer), 'customer_po_no': so.customer_po_no, 'url': record_url(so)},
            'stages': stages, 'current': _current(stages), 'wo_ids': [w.pk for w in wos]}


def _wo_row(wo, today):
    """수주 없는 사내 작업지시 한 건."""
    stages, lots = _middle(wo.item, wo.planned_qty, [wo], today)
    stages.append(_insp_stage('outgoing', '출하검사', lots, 'OUTGOING'))
    return {'key': f'wo-{wo.pk}', 'id': wo.pk, 'item_id': wo.item_id, 'line_no': None, 'item': f'{wo.item.code} {wo.item.name}', 'qty': _f(wo.planned_qty),
            'due': wo.due_date, 'status': wo.get_status_display(), 'order': None,
            'work_order': {'number': wo.number, 'url': record_url(wo)}, 'stages': stages, 'current': _current(stages), 'wo_ids': [wo.pk]}


def lines(done=False, limit=50):
    """취소 안 된 수주 줄(최근 수주 먼저) 다음 수주 없는 사내 작업지시. done=False면 완료된 수주·작업지시는 뺀다."""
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
    wos = WorkOrder.objects.filter(so_line__isnull=True).select_related('item').order_by('-pk')
    if not done:
        wos = wos.exclude(status=WorkOrder.DONE)
    return rows + [_wo_row(wo, today) for wo in wos[:limit]]


WORST = ('ng', 'late', 'sign', 'active', 'wait', 'done', 'none')  # 묶음 상태는 가장 나쁜 단계


def _worst(states):
    return next((s for s in WORST if s in states), 'none')


def _roots(item, seen=None):
    """이 품목을 쓰는 BOM 위 완제품들(코드 순). 완제품이면 자기 자신, 위에 완제품이 없으면 빈 목록."""
    if item.item_type == Item.FINISHED:
        return [item]
    seen = (seen or set()) | {item.pk}
    out = {}
    for b in BomLine.objects.filter(component=item).select_related('parent'):
        if b.parent_id not in seen:  # BOM 순환은 끊는다
            out.update({r.pk: r for r in _roots(b.parent, seen)})
    return sorted(out.values(), key=lambda i: i.code)


def _lots(item):
    """부품 LOT 검사 요약: 라우팅이 있으면 공정검사, 없으면 수입검사의 LOT별 최근 판정."""
    itype = 'PROCESS' if item.routing.exists() else 'INCOMING'
    count = {'total': 0, 'pass': 0, 'fail': 0, 'wait': 0}
    for lot in Lot.objects.filter(item=item):
        res = getattr(lot.latest_inspection(itype), 'result', '')
        count['total'] += 1
        count['pass' if res == 'PASS' else 'fail' if res == 'FAIL' else 'wait'] += 1
    return ('공정검사' if itype == 'PROCESS' else '수입검사'), count


def _parts(item, rows, depth=1, path=frozenset()):
    """BOM 아래 부품을 깊이 우선으로 펼친다. 부품마다 소요량·사내 작업지시 줄·LOT 검사 요약."""
    out = []
    for b in BomLine.objects.filter(parent=item).select_related('component').order_by('component__code'):
        c = b.component
        if c.pk in path:
            continue
        check, lots = _lots(c)
        out.append({'id': c.pk, 'code': c.code, 'name': c.name, 'type': c.get_item_type_display(), 'qty': format(b.qty.normalize(), 'f'),
                    'depth': depth, 'check': check, 'lots': lots, 'rows': rows.get(c.pk, [])})
        out += _parts(c, rows, depth + 1, path | {item.pk, c.pk})
    return out


def _merge(rows, key):
    """여러 줄의 같은 단계를 하나로: 항목은 합치고(중복 제외) 상태는 가장 나쁜 것."""
    ss = [s for r in rows for s in r['stages'] if s['key'] == key]
    if not ss:
        return None
    items = list({(i['label'], i['url']): i for s in ss for i in s['items']}.values())
    done = sum(i['state'] == 'done' for i in items)
    return {'key': key, 'title': ss[0]['title'], 'state': _worst({s['state'] for s in ss}), 'items': items,
            'summary': ss[0]['summary'] if len(ss) == 1 else f'완료 {done}/{len(items)}건'}


def _process(root, rows, all_rows, parts):
    """공정 순서 흐름: 수주 → 발주 → 자재 입고·수입검사 → 반제품 공정(BOM 깊은 것부터) → 완제품 공정 → 출하검사 → 출하."""
    main = rows or all_rows
    nodes = [_merge(rows, 'order'), _merge(all_rows, 'purchase')]
    raw = [x for x in parts if x['check'] == '수입검사']
    if raw:
        items = [{'label': f'{x["code"]} {x["name"]}', 'url': f'/app/items/{x["id"]}',
                  'state': 'none' if not x['lots']['total'] else 'ng' if x['lots']['fail'] else 'wait' if x['lots']['wait'] else 'done',
                  'sub': f'LOT {x["lots"]["total"]} · 합격 {x["lots"]["pass"]}' + (f' · 대기 {x["lots"]["wait"]}' if x['lots']['wait'] else '')
                         + (f' · 불합격 {x["lots"]["fail"]}' if x['lots']['fail'] else '')} for x in raw]
        nodes.append({'key': 'incoming', 'title': '자재 입고·수입검사', 'items': items,
                      'state': _worst({i['state'] for i in items}), 'summary': f'자재 {len(items)}종'})
    wo_ids = {pk for r in all_rows for pk in r['wo_ids']}
    made = sorted((x for x in parts if x['check'] == '공정검사'), key=lambda x: -x['depth'])  # 아래 부품부터 만든다
    for it in [Item.objects.get(pk=x['id']) for x in made] + [root]:
        wos = list(WorkOrder.objects.filter(pk__in=wo_ids, item=it).order_by('number'))
        if not wos and it.pk != root.pk:
            continue
        prod = _production(_steps(it, 0, wos))
        if prod['state'] == 'none':
            continue
        nodes.append({'key': f'make-{it.pk}', 'title': f'{it.code} {it.name}', **prod,
                      'items': [{'label': w.number, 'sub': f'{w.get_status_display()} · {w.progress or 0:.0f}%', 'url': record_url(w),
                                 'state': 'done' if w.status == w.DONE else 'active' if w.status == w.RUNNING else 'wait'} for w in wos]})
    nodes += [_merge(main, 'outgoing'), _merge(rows, 'shipment')]
    return [n for n in nodes if n]


def products(done=False, limit=50):
    """완제품 기준 묶음: 수주 줄은 그 품목, 사내 작업지시는 BOM 위 첫 완제품(없으면 자기 품목) 아래.
    묶음마다 단계별 가장 나쁜 상태와 BOM 부품 상세(부품 작업지시 줄·LOT 검사 요약)."""
    groups, part_rows = {}, {}
    for r in lines(done, limit):
        item = Item.objects.get(pk=r['item_id'])
        root = item if r['order'] else (_roots(item) or [item])[0]
        g = groups.setdefault(root.pk, {'id': root.pk, 'code': root.code, 'name': root.name, 'type': root.get_item_type_display(),
                                        'rows': [], 'part_rows': {}})
        if root.pk == item.pk:
            g['rows'].append(r)
        else:
            g['part_rows'].setdefault(item.pk, []).append(r)
    out = []
    for g in sorted(groups.values(), key=lambda g: g['code']):
        root = Item.objects.get(pk=g['id'])
        stages = {}
        for r in g['rows'] or [x for rs in g['part_rows'].values() for x in rs]:
            for s in r['stages']:
                stages.setdefault(s['key'], {'key': s['key'], 'title': s['title'], 'states': set()})['states'].add(s['state'])
        g['stages'] = [{'key': s['key'], 'title': s['title'], 'state': _worst(s['states'])} for s in stages.values()]
        g['state'] = _worst({s['state'] for s in g['stages']} | {s['state'] for rs in g['part_rows'].values() for r in rs for s in r['stages']})
        part_rows = g.pop('part_rows')
        g['parts'] = _parts(root, part_rows)
        g['process'] = _process(root, g['rows'], g['rows'] + [x for rs in part_rows.values() for x in rs], g['parts'])
        g['current'] = _current(g['process'])
        out.append(g)
    return out
