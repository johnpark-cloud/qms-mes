"""PLM-lite G: 설계변경(ECO)·품목 개정·승인 시점 BOM·시행 후 초품(FAI) 확인(경고만, 막지 않음)."""
import datetime

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from core.models import BomLine, EngineeringChange, Item, Lot


class EngineeringChangeTest(TestCase):
    def setUp(self):
        self.item = Item.objects.create(code='F1', name='브래킷', item_type=Item.FINISHED)
        self.part = Item.objects.create(code='R1', name='강판', item_type=Item.RAW)
        BomLine.objects.create(parent=self.item, component=self.part, qty=2)
        self.boss = User.objects.create_superuser('boss', password='pw')
        self.today = timezone.localdate()

    def eco(self, number='ECO-1', **kw):
        return EngineeringChange.objects.create(number=number, item=self.item, reason='원가 절감', description='두께 변경', **kw)

    def approve(self, eco):
        from core.rules import approve
        approve(eco, self.boss, 'pw')
        return eco

    def test_revision_auto_fill(self):
        self.assertEqual(self.eco().revision, '0')
        self.assertEqual(self.eco('ECO-2').revision, '1')

    def test_duplicate_revision_rejected(self):
        self.eco(revision='A')
        with self.assertRaises(ValidationError):
            self.eco('ECO-2', revision='A')

    def test_approval_snapshots_bom_and_locks(self):
        e = self.approve(self.eco())
        e.refresh_from_db()
        self.assertIn('R1', e.bom_snapshot)
        self.assertIn('2', e.bom_snapshot)
        e.description = '바꿈'
        with self.assertRaises(ValidationError):
            e.save()

    def test_effective_before_approval_rejected(self):
        e = self.eco(effective_on=self.today - datetime.timedelta(days=1))
        from core.rules import approve
        with self.assertRaises(ValidationError):
            approve(e, self.boss, 'pw')

    def test_current_revision(self):
        self.assertEqual(self.item.current_revision, '')
        self.approve(self.eco(revision='A'))
        self.approve(self.eco('ECO-2', revision='B', effective_on=self.today + datetime.timedelta(days=5)))
        self.assertEqual(self.item.current_revision, 'A')  # B는 아직 시행 전
        self.assertEqual(self.item.revision_on(self.today + datetime.timedelta(days=5)), 'B')
        self.eco('ECO-3', revision='C')  # 미승인은 개정이 아니다
        self.assertEqual(self.item.revision_on(self.today + datetime.timedelta(days=9)), 'B')

    def test_lot_item_revision(self):
        self.approve(self.eco(revision='A'))
        lot = Lot.objects.create(number='L1', item=self.item)
        self.assertEqual(lot.item_revision, 'A')

    def test_first_article_notice(self):
        from core.api.records import _notices
        from qms.models import Inspection, InspectionSpec
        e = self.eco()
        def fai(): return [n for n in _notices(e, self.boss) if '초품' in n['message']]
        self.assertEqual(fai(), [])  # 미승인은 경고 없음
        self.approve(e)
        self.assertEqual(e.first_article_state, '미확인')
        self.assertEqual(len(fai()), 1)
        spec = InspectionSpec.objects.create(item=self.item, inspection_type='PROCESS', approved_by=self.boss,
                                             approved_at=timezone.now())
        lot = Lot.objects.create(number='L1', item=self.item)
        Inspection.objects.create(lot=lot, spec=spec, result=Inspection.PASS)
        self.assertEqual(fai(), [])
        self.assertEqual(e.first_article.lot, lot)

    def test_item_page_revision(self):
        self.approve(self.eco(revision='A'))
        self.client.force_login(self.boss)
        self.assertEqual(self.client.get(f'/api/core/items/{self.item.pk}/').json()['revision'], 'A')

    def test_registered(self):
        from core.modules import MODULES
        from core.recordspec import SPECS
        self.assertIn('core.engineeringchange', MODULES['plm'].models)
        self.assertIn('core.engineeringchange', SPECS)
        self.assertIn('item_revision', SPECS['core.lot'].fields)
