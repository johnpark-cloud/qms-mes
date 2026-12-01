"""ERP I1 수주(ISO 9001 8.2 고객 요구사항): 수주 번호·품목 줄·출하 연결·납기·상태."""
import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from core.models import Item, Lot, Partner, SalesOrder, SalesOrderLine, Shipment, WorkOrder


class SalesOrderTest(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.item = Item.objects.create(code='C1', name='셀', item_type=Item.FINISHED)
        self.other = Item.objects.create(code='C2', name='모듈', item_type=Item.FINISHED)
        self.acme = Partner.objects.create(name='A사', is_customer=True)
        self.so = SalesOrder.objects.create(customer=self.acme, customer_po_no='PO-77')
        self.line = SalesOrderLine.objects.create(order=self.so, item=self.item, qty=100,
                                                  requested_on=self.today + datetime.timedelta(days=10))

    def ship(self, qty, **kw):
        lot = Lot.objects.create(number=f'L-{Lot.objects.count() + 1}', item=self.item)
        return Shipment.objects.create(lot=lot, qty=qty, so_line=self.line, **kw)

    def test_number_and_line_no_are_assigned(self):
        self.assertRegex(self.so.number, r'^SO-\d{6}-001$')
        self.assertEqual(SalesOrder.objects.create(customer=self.acme).number[-3:], '002')
        self.assertEqual(self.line.line_no, 1)
        second = SalesOrderLine.objects.create(order=self.so, item=self.other, qty=1, requested_on=self.today)
        self.assertEqual(second.line_no, 2)

    def test_line_qty_must_be_positive(self):
        with self.assertRaises(ValidationError):
            SalesOrderLine(order=self.so, item=self.item, qty=0, requested_on=self.today).full_clean()

    def test_customer_must_be_customer_and_not_suspended(self):
        supplier = Partner.objects.create(name='B소재', is_supplier=True)
        with self.assertRaises(ValidationError):
            SalesOrder.objects.create(customer=supplier)
        self.acme.status = Partner.SUSPENDED
        self.acme.save()
        with self.assertRaises(ValidationError):
            SalesOrder.objects.create(customer=self.acme)

    def test_shipment_fills_customer_and_due_from_line(self):
        s = self.ship(40)
        self.assertEqual((s.partner, s.customer), (self.acme, 'A사'))
        self.assertEqual(s.due, self.line.requested_on)
        self.line.promised_on = self.today + datetime.timedelta(days=3)
        self.line.save()
        s.refresh_from_db()
        self.assertEqual(s.due, self.line.promised_on)  # 약속 납기가 요청 납기보다 앞선다
        self.assertEqual(self.line.shipped_qty, Decimal('40'))

    def test_shipment_item_must_match_line(self):
        lot = Lot.objects.create(number='X-1', item=self.other)
        with self.assertRaises(ValidationError):
            Shipment.objects.create(lot=lot, qty=1, so_line=self.line)

    def test_cancelled_order_blocks_shipment(self):
        self.so.cancelled_on = self.today
        self.so.save()
        with self.assertRaises(ValidationError):
            self.ship(1)

    def test_status_follows_lines(self):
        self.assertEqual(self.so.status, '접수')
        wo = WorkOrder.objects.create(number='WO-1', item=self.item, planned_qty=100, so_line=self.line)
        self.assertEqual(wo.due_date, self.line.requested_on)  # 비운 작업지시 납기는 수주 납기로
        self.assertEqual(self.so.status, '생산 중')
        self.ship(40)
        self.assertEqual(self.so.status, '일부 출하')
        self.ship(60)
        self.assertEqual(self.so.status, '완료')
        self.so.cancelled_on = self.today
        self.assertEqual(self.so.status, '취소')

    def test_work_order_item_must_match_line(self):
        with self.assertRaises(ValidationError):
            WorkOrder.objects.create(number='WO-2', item=self.other, planned_qty=1, so_line=self.line)

    def test_import_resolves_so_line(self):
        from core.importer import _so_line
        self.assertEqual(_so_line(f'{self.so.number}-1', {}), self.line.pk)
        with self.assertRaises(ValidationError):
            _so_line(f'{self.so.number}-9', {})

    def test_line_otd(self):
        self.assertEqual(self.line.otd, '미출하')
        self.ship(100)
        self.assertEqual(self.line.otd, '정시')
        late = timezone.now() + datetime.timedelta(days=20)
        Shipment.objects.filter(so_line=self.line).update(shipped_at=late)
        self.assertEqual(self.line.otd, '지연')
