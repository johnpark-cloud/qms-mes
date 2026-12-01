"""ERP I2 발주·입고(ISO 9001 8.4 외부 제공 프로세스): 발주 번호·품목 줄·입고 LOT 연결·납기·상태."""
import datetime

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from core.models import Item, Lot, Partner, PurchaseOrder, PurchaseOrderLine


class PurchaseOrderTest(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.item = Item.objects.create(code='R1', name='원판', item_type=Item.RAW)
        self.other = Item.objects.create(code='R2', name='나사', item_type=Item.RAW)
        self.vendor = Partner.objects.create(name='B소재', is_supplier=True)
        self.po = PurchaseOrder.objects.create(supplier=self.vendor)
        self.line = PurchaseOrderLine.objects.create(order=self.po, item=self.item, qty=100,
                                                     due_on=self.today + datetime.timedelta(days=10))

    def receive(self, qty, **kw):
        lot = Lot(number=f'IN-{Lot.objects.count() + 1}', item=self.item, qty=qty, po_line=self.line, **kw)
        lot.full_clean()
        lot.save()
        return lot

    def test_number_and_line_no_are_assigned(self):
        self.assertRegex(self.po.number, r'^PO-\d{6}-001$')
        self.assertEqual(PurchaseOrder.objects.create(supplier=self.vendor).number[-3:], '002')
        second = PurchaseOrderLine.objects.create(order=self.po, item=self.other, qty=1, due_on=self.today)
        self.assertEqual((self.line.line_no, second.line_no), (1, 2))

    def test_supplier_must_be_supplier_and_not_suspended(self):
        customer = Partner.objects.create(name='A사', is_customer=True)
        with self.assertRaises(ValidationError):
            PurchaseOrder.objects.create(supplier=customer)
        self.vendor.status = Partner.SUSPENDED
        self.vendor.save()
        with self.assertRaises(ValidationError):
            PurchaseOrder.objects.create(supplier=self.vendor)
        self.po.note = '이미 낸 발주의 정정은 막지 않는다'
        self.po.save()

    def test_receipt_fills_supplier_and_must_match_item(self):
        lot = self.receive(40)
        self.assertEqual((lot.partner, lot.supplier), (self.vendor, 'B소재'))
        with self.assertRaises(ValidationError):
            Lot(number='IN-X', item=self.other, qty=1, po_line=self.line).full_clean()

    def test_cancelled_order_blocks_receipt(self):
        self.po.cancelled_on = self.today
        self.po.save()
        with self.assertRaises(ValidationError):
            self.receive(1)

    def test_status_follows_receipts(self):
        self.assertEqual(self.po.status, '발주')
        self.receive(40)
        self.assertEqual((self.po.status, self.line.received_qty), ('일부 입고', 40))
        self.receive(60)
        self.assertEqual(self.po.status, '완료')
        self.assertFalse(PurchaseOrderLine.open_lines().exists())

    def test_open_line_due_appears_in_todo(self):
        from qms.due import due_items
        self.assertEqual(due_items()['po_lines'], [])
        self.line.due_on = self.today
        self.line.save()
        self.assertEqual(due_items()['po_lines'], [self.line])

    def test_incoming_result_column(self):
        lot = self.receive(10)
        self.assertEqual(lot.incoming_result, '')

    def test_import_resolves_po_line(self):
        from core.importer import RESOLVE
        pk = RESOLVE[('core.lot', 'po_line')](f'{self.po.number}-1', {})
        self.assertEqual(pk, self.line.pk)
        with self.assertRaises(ValidationError):
            RESOLVE[('core.lot', 'po_line')](f'{self.po.number}-9', {})
