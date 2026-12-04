"""업무 흐름: 수주 줄마다 수주 → 발주 → 입고검사 → 작업지시 → 공정(인계 결재) → 출하검사 → 출하 단계 상태."""
import datetime
from decimal import Decimal as D

from django.contrib.auth.models import Permission, User
from django.test import TestCase
from django.utils import timezone

from core import flow
from core.models import (BomLine, Item, Lot, LotLink, Partner, Process, PurchaseOrder, PurchaseOrderLine, RoutingStep, SalesOrder,
                         SalesOrderLine, Shipment, WorkOrder, WorkResult)


class FlowTest(TestCase):
    def setUp(self):
        today = timezone.localdate()
        self.owner = User.objects.create_user('owner', password='pw', is_staff=True)
        cust = Partner.objects.create(name='고객A', is_customer=True)
        sup = Partner.objects.create(name='공급B', is_supplier=True)
        raw = Item.objects.create(code='R1', name='원판', item_type=Item.RAW)
        self.fg = Item.objects.create(code='F1', name='브래킷', item_type=Item.FINISHED)
        p10 = Process.objects.create(code='P10', name='프레스', owner=self.owner)
        self.s10 = RoutingStep.objects.create(item=self.fg, seq=10, process=p10)
        self.s20 = RoutingStep.objects.create(item=self.fg, seq=20, process=Process.objects.create(code='P20', name='용접'))
        so = SalesOrder.objects.create(customer=cust, customer_po_no='C-1')
        self.line = SalesOrderLine.objects.create(order=so, item=self.fg, qty=D(100), requested_on=today + datetime.timedelta(days=5))
        po = PurchaseOrder.objects.create(supplier=sup)
        self.pol = PurchaseOrderLine.objects.create(order=po, item=raw, qty=D(500), due_on=today - datetime.timedelta(days=1))
        self.raw_lot = Lot.objects.create(number='R-1', item=raw, qty=D(300), po_line=self.pol)
        self.wo = WorkOrder.objects.create(number='WO-1', item=self.fg, planned_qty=D(100), so_line=self.line)
        self.lot = Lot.objects.create(number='F-1', item=self.fg, qty=D(100), work_order=self.wo)
        LotLink.objects.create(parent=self.raw_lot, child=self.lot, qty=D(100))
        self.r10 = WorkResult.objects.create(work_order=self.wo, step=self.s10, lot=self.lot, input_qty=100, good_qty=100)

    def stages(self):
        row = next(r for r in flow.lines(done=True) if r['id'] == self.line.pk)
        return {s['key']: s for s in row['stages']}

    def test_stages_follow_lot_lineage(self):
        s = self.stages()
        self.assertEqual([k for k in s], ['order', 'purchase', 'incoming', 'work_order', 'production', 'outgoing', 'shipment'])
        self.assertEqual(s['order']['state'], 'done')
        self.assertEqual(s['purchase']['state'], 'late')  # 300/500 입고, 납기 지남
        self.assertEqual(s['purchase']['items'][0]['label'], f'{self.pol.order.number}-1')
        self.assertEqual(s['incoming']['state'], 'wait')  # 입고 LOT은 있으나 수입검사 없음
        self.assertEqual(s['work_order']['state'], 'active')
        self.assertEqual(s['shipment']['state'], 'wait')

    def test_production_steps_show_handover(self):
        steps = self.stages()['production']['steps']
        self.assertEqual([(x['seq'], x['state']) for x in steps], [(10, 'sign'), (20, 'wait')])
        self.assertEqual(steps[0]['owner'], 'owner')
        self.assertEqual(steps[0]['url'], f'/app/r/core/workresult/{self.r10.pk}')
        WorkResult.objects.filter(pk=self.r10.pk).update(handover_by=self.owner, handover_at=timezone.now())
        WorkResult.objects.create(work_order=self.wo, step=self.s20, lot=self.lot, input_qty=100, good_qty=40)
        steps = self.stages()['production']['steps']
        self.assertEqual([(x['seq'], x['state'], x['good']) for x in steps], [(10, 'done', 100.0), (20, 'active', 40.0)])

    def test_shipment_done_hides_by_default(self):
        Shipment.objects.create(lot=self.lot, so_line=self.line, qty=D(100))
        self.assertEqual(self.stages()['shipment']['state'], 'done')
        self.assertFalse(any(r['id'] == self.line.pk for r in flow.lines(done=False)))

    def test_api_needs_salesorder_view(self):
        user = User.objects.create_user('u', password='pw', is_staff=True)
        self.client.force_login(user)
        self.assertEqual(self.client.get('/api/core/flow/').status_code, 403)
        user.user_permissions.add(Permission.objects.get(codename='view_salesorder'))
        res = self.client.get('/api/core/flow/?all=1')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()['products'][0]['rows'][0]['order']['number'], self.line.order.number)

    def test_api_open_to_production_and_quality(self):
        for codename in ('view_workorder', 'view_inspection'):
            user = User.objects.create_user(f'u-{codename}', password='pw', is_staff=True)
            user.user_permissions.add(Permission.objects.get(codename=codename))
            self.client.force_login(user)
            self.assertEqual(self.client.get('/api/core/flow/').status_code, 200, codename)

    def test_internal_work_order_row(self):
        """수주 없는 사내 작업지시(반제품 등)도 발주 → 입고검사 → 작업지시 → 생산 → 출하검사 줄로 보인다."""
        wo = WorkOrder.objects.create(number='WO-IN', item=self.fg, planned_qty=D(50))
        rows = {r['key']: r for r in flow.lines()}
        self.assertIn(f'so-{self.line.pk}', rows)
        row = rows[f'wo-{wo.pk}']
        self.assertIsNone(row['order'])
        self.assertEqual([s['key'] for s in row['stages']], ['purchase', 'incoming', 'work_order', 'production', 'outgoing'])
        self.assertEqual(row['stages'][2]['items'][0]['label'], 'WO-IN')
        self.assertEqual(row['stages'][3]['steps'][0]['target'], 50.0)
        WorkOrder.objects.filter(pk=wo.pk).update(status=WorkOrder.DONE)
        self.assertNotIn(f'wo-{wo.pk}', {r['key'] for r in flow.lines()})
        self.assertIn(f'wo-{wo.pk}', {r['key'] for r in flow.lines(done=True)})

    def test_products_group_by_finished_item(self):
        # 완제품 기준 묶음: 수주 줄은 그 완제품 아래, 반제품 사내 작업지시는 BOM 위 완제품의 부품 아래로 간다
        semi = Item.objects.create(code='S1', name='반제품', item_type=Item.SEMI)
        BomLine.objects.create(parent=self.fg, component=semi, qty=D(2))
        BomLine.objects.create(parent=semi, component=self.raw_lot.item, qty=D(1))
        WorkOrder.objects.create(number='WO-S', item=semi, planned_qty=D(50))
        p = flow.products(done=True)
        self.assertEqual([g['code'] for g in p], ['F1'])
        g = p[0]
        self.assertEqual([r['key'] for r in g['rows']], [f'so-{self.line.pk}'])
        self.assertEqual(g['state'], 'late')  # 발주 납기 지남이 가장 나쁜 단계
        parts = {x['code']: x for x in g['parts']}
        self.assertEqual((parts['S1']['depth'], parts['S1']['qty'], [r['work_order']['number'] for r in parts['S1']['rows']]), (1, '2', ['WO-S']))
        self.assertEqual((parts['R1']['depth'], parts['R1']['check'], parts['R1']['lots']), (2, '수입검사', {'total': 1, 'pass': 0, 'fail': 0, 'wait': 1}))

    def test_product_process_order_and_current_stage(self):
        # 펼친 흐름은 공정 순서: 수주 → 발주 → 자재 입고·수입검사 → 반제품 공정 → 완제품 공정 → 출하검사 → 출하. 머리에는 현재 단계 하나
        semi = Item.objects.create(code='S1', name='반제품', item_type=Item.SEMI)
        BomLine.objects.create(parent=self.fg, component=semi, qty=D(2))
        BomLine.objects.create(parent=semi, component=self.raw_lot.item, qty=D(1))
        RoutingStep.objects.create(item=semi, seq=10, process=Process.objects.create(code='P05', name='절단'))
        WorkOrder.objects.create(number='WO-S', item=semi, planned_qty=D(50))
        g = flow.products(done=True)[0]
        nodes = g['process']
        self.assertEqual([n['key'] for n in nodes],
                         ['order', 'purchase', 'incoming', f'make-{semi.pk}', f'make-{self.fg.pk}', 'outgoing', 'shipment'])
        self.assertEqual(nodes[2]['items'][0]['label'], 'R1 원판')
        self.assertEqual(nodes[2]['state'], 'wait')  # 자재 LOT 수입검사 대기
        self.assertEqual([(s['process'], s['good']) for s in nodes[3]['steps']], [('절단', 0)])
        self.assertEqual([(s['process'], s['good']) for s in nodes[4]['steps']], [('프레스', 100), ('용접', 0)])
        self.assertEqual([i['label'] for i in nodes[4]['items']], ['WO-1'])
        self.assertEqual(g['current'], {'title': '발주', 'state': 'late'})  # 끝나지 않은 첫 단계
        self.assertEqual(g['rows'][0]['current'], {'title': '발주', 'state': 'late'})
