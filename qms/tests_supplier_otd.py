"""SCM 공급자 납기 준수율(OTD): 발주 줄 입고 납기 대비 입고 LOT 날짜, 납기 지난 미입고 줄은 지연."""
import datetime

from django.test import TestCase
from django.utils import timezone

from core.models import Item, Lot, Partner, PurchaseOrder, PurchaseOrderLine
from qms import kpi


class SupplierOtdTest(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.item = Item.objects.create(code='R1', name='원판', item_type=Item.RAW)
        self.vendor = Partner.objects.create(name='B소재', is_supplier=True)
        self.po = PurchaseOrder.objects.create(supplier=self.vendor)

    def day(self, n):
        return self.today + datetime.timedelta(days=n)

    def line(self, due, qty=10, got=None, cancelled=False):
        """납기 due일, got=(입고 수량, 입고일 차) 목록."""
        po = self.po
        if cancelled:
            po = PurchaseOrder.objects.create(supplier=self.vendor, cancelled_on=self.today)
        ln = PurchaseOrderLine.objects.create(order=po, item=self.item, qty=qty, due_on=self.day(due))
        for q, d in got or ():
            Lot.objects.create(number=f'IN-{Lot.objects.count() + 1}', item=self.item, qty=q, po_line=ln,
                               created_at=timezone.make_aware(datetime.datetime.combine(self.day(d), datetime.time(9))))
        return ln

    def row(self):
        return next(r for r in kpi.suppliers() if r['name'] == 'B소재')

    def test_otd_counts_received_on_time_late_and_overdue_open(self):
        self.line(-10, got=[(10, -12)])           # 납기 전 다 받음 → 준수
        self.line(-5, got=[(4, -6), (6, -3)])     # 마지막 입고가 납기 뒤 → 지연
        self.line(-1, got=[(3, -2)])              # 일부만 받고 납기 지남 → 지연(미입고)
        self.line(5)                              # 납기 전 미입고 → 아직 판정 안 함
        self.line(-2, cancelled=True)             # 취소 발주 → 제외
        r = self.row()
        self.assertEqual(r['otd_n'], 3)
        self.assertAlmostEqual(r['otd'], 100 / 3)
        self.assertEqual(r['po_late'], 1)  # 지금 납기 지난 미입고 줄

    def test_supplier_with_only_purchase_orders_is_listed(self):
        self.line(-1)
        r = self.row()
        self.assertEqual((r['lots'], r['otd'], r['otd_n'], r['po_late']), (0, 0.0, 1, 1))

    def test_no_po_no_otd(self):
        Lot.objects.create(number='L1', item=self.item, supplier='B소재')
        r = self.row()
        self.assertEqual((r['otd'], r['otd_n'], r['po_late']), (None, 0, 0))

    def test_late_delivery_caps_suggested_grade(self):
        row = {'inspections': 10, 'fail_rate': 0.0, 'ppm': 50.0, 'scar_on_time': None}
        self.assertEqual(kpi.suggest_grade({**row, 'otd': 98.0}), 'A')
        self.assertEqual(kpi.suggest_grade({**row, 'otd': 92.0}), 'B')
        self.assertEqual(kpi.suggest_grade({**row, 'otd': 85.0}), 'C')
        self.assertEqual(kpi.suggest_grade({**row, 'otd': 50.0}), 'D')
        self.assertEqual(kpi.suggest_grade({'inspections': 0, 'fail_rate': None, 'ppm': None, 'scar_on_time': None,
                                            'otd': 50.0}), 'D')  # 납기 자료만 있어도 제안
