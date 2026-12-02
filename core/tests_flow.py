"""업무 흐름: 수주 줄마다 수주 → 발주 → 입고검사 → 작업지시 → 공정(인계 결재) → 출하검사 → 출하 단계 상태."""
import datetime
from decimal import Decimal as D

from django.contrib.auth.models import Permission, User
from django.test import TestCase
from django.utils import timezone

from core import flow
from core.models import (Item, Lot, LotLink, Partner, Process, PurchaseOrder, PurchaseOrderLine, RoutingStep, SalesOrder,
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
        self.assertEqual(res.json()['rows'][0]['order']['number'], self.line.order.number)
