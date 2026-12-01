"""MES J1 비가동: 설비별 정지 시작·종료·사유, 정지 시간 계산."""
import datetime

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from core.models import Downtime, Equipment, Item, WorkOrder


class DowntimeTest(TestCase):
    def setUp(self):
        self.eq = Equipment.objects.create(code='EQ-1', name='프레스')
        self.start = timezone.now() - datetime.timedelta(hours=2)

    def test_duration_minutes(self):
        d = Downtime.objects.create(equipment=self.eq, reason=Downtime.BREAKDOWN, started_at=self.start,
                                    ended_at=self.start + datetime.timedelta(minutes=95))
        self.assertEqual(d.duration_min, 95)
        self.assertIsNone(Downtime.objects.create(equipment=self.eq, reason='SETUP', started_at=self.start).duration_min)

    def test_end_before_start_rejected(self):
        d = Downtime(equipment=self.eq, reason='SETUP', started_at=self.start, ended_at=self.start - datetime.timedelta(minutes=1))
        with self.assertRaises(ValidationError):
            d.full_clean()

    def test_future_start_rejected(self):
        d = Downtime(equipment=self.eq, reason='SETUP', started_at=timezone.now() + datetime.timedelta(hours=1))
        with self.assertRaises(ValidationError):
            d.full_clean()

    def test_open_downtime_tab_and_equipment_child(self):
        from core.recordspec import SPECS
        Downtime.objects.create(equipment=self.eq, reason='MATERIAL', started_at=self.start)
        Downtime.objects.create(equipment=self.eq, reason='SETUP', started_at=self.start, ended_at=timezone.now())
        tabs = dict((t[0], t[2]) for t in SPECS['core.downtime'].tabs)
        self.assertEqual(tabs['open'](Downtime.objects.all()).count(), 1)
        self.assertIn('downtimes', [c.accessor for c in SPECS['core.equipment'].children])

    def test_work_order_optional(self):
        item = Item.objects.create(code='P1', name='브래킷')
        wo = WorkOrder.objects.create(number='WO-1', item=item, planned_qty=10)
        d = Downtime(equipment=self.eq, reason='QUALITY', started_at=self.start, work_order=wo)
        d.full_clean()
