"""ERP I3 재고: LOT 잔량 = 입고 수량 − 투입 − 출하 + 조정, 품목별 재고·보류 수량, 재고 조정 규칙."""
from decimal import Decimal

from django.contrib.auth.models import Permission, User
from django.core.exceptions import ValidationError
from django.test import TestCase

from core import inventory
from core.models import Item, Lot, LotLink, Nonconformance, Shipment, StockAdjustment


class InventoryTest(TestCase):
    def setUp(self):
        self.raw = Item.objects.create(code='R1', name='원판', item_type=Item.RAW)
        self.fg = Item.objects.create(code='F1', name='브래킷', item_type=Item.FINISHED)
        self.r1 = Lot.objects.create(number='R-1', item=self.raw, qty=100)
        self.r2 = Lot.objects.create(number='R-2', item=self.raw, qty=50)
        self.f1 = Lot.objects.create(number='F-1', item=self.fg, qty=30)
        LotLink.objects.create(parent=self.r1, child=self.f1, qty=40)
        Shipment.objects.create(lot=self.f1, customer='A사', qty=10)

    def test_on_hand(self):
        StockAdjustment.objects.create(lot=self.r1, qty=-5, reason='COUNT')
        self.assertEqual(self.r1.on_hand, Decimal('55'))  # 100 − 투입 40 − 조정 5
        self.assertEqual(self.f1.on_hand, Decimal('20'))  # 30 − 출하 10

    def test_adjustment_rejects_zero(self):
        with self.assertRaisesMessage(ValidationError, '0'):
            StockAdjustment.objects.create(lot=self.r2, qty=0, reason='OTHER')

    def test_adjustment_cannot_go_negative(self):
        with self.assertRaisesMessage(ValidationError, '잔량'):
            StockAdjustment.objects.create(lot=self.r2, qty=-51, reason='SCRAP')
        StockAdjustment.objects.create(lot=self.r2, qty=-50, reason='SCRAP')  # 딱 0까지는 된다
        self.assertEqual(self.r2.on_hand, 0)

    def test_held_lot_can_be_scrapped(self):
        Nonconformance.objects.create(lot=self.r2, description='이물')
        StockAdjustment.objects.create(lot=self.r2, qty=-50, reason='SCRAP')
        self.assertEqual(self.r2.on_hand, 0)

    def test_stock_by_item(self):
        Nonconformance.objects.create(lot=self.r2, description='이물')
        rows = {r['code']: r for r in inventory.stock()}
        raw = rows['R1']
        self.assertEqual((raw['on_hand'], raw['held'], raw['available'], raw['lots']), (110, 50, 60, 2))
        self.assertEqual(rows['F1']['on_hand'], 20)
        self.assertEqual({l['number'] for l in raw['lot_rows']}, {'R-1', 'R-2'})
        self.assertTrue(next(l for l in raw['lot_rows'] if l['number'] == 'R-2')['on_hold'])

    def test_negative_lot_is_flagged(self):
        Shipment.objects.create(lot=self.f1, customer='A사', qty=25)  # 출하 합 35 > 30: 막지 않고 경고
        row = next(r for r in inventory.stock() if r['code'] == 'F1')
        self.assertEqual(row['short'], 1)

    def test_empty_lots_hidden(self):
        StockAdjustment.objects.create(lot=self.r2, qty=-50, reason='SCRAP')
        raw = next(r for r in inventory.stock() if r['code'] == 'R1')
        self.assertEqual([l['number'] for l in raw['lot_rows']], ['R-1'])

    def test_api_needs_view_lot(self):
        user = User.objects.create_user('u', password='pw', is_staff=True)
        self.client.force_login(user)
        self.assertEqual(self.client.get('/api/core/inventory/').status_code, 403)
        user.user_permissions.add(Permission.objects.get(codename='view_lot'))
        res = self.client.get('/api/core/inventory/')
        self.assertEqual(res.status_code, 200)
        self.assertIn('R1', [r['code'] for r in res.json()['rows']])
