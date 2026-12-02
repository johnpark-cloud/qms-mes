"""MES J2 생산실적 확장: 설비·근무조·준비 시간·재작업 수량, 작업자 역량 경고(막지 않음)."""
import datetime

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from core.models import Equipment, Item, Process, RoutingStep, WorkOrder, WorkResult
from qms.models import Competency


class WorkResultExtTest(TestCase):
    def setUp(self):
        item = Item.objects.create(code='F1', name='브래킷', item_type=Item.FINISHED)
        self.process = Process.objects.create(code='P10', name='프레스')
        self.step = RoutingStep.objects.create(item=item, seq=10, process=self.process)
        self.wo = WorkOrder.objects.create(number='WO-1', item=item, planned_qty=10)
        self.eq = Equipment.objects.create(code='EQ-1', name='프레스 1호')
        self.op = User.objects.create_user('op1')
        self.boss = User.objects.create_user('boss')
        self.today = timezone.localdate()

    def result(self, **kw):
        return WorkResult.objects.create(work_order=self.wo, step=self.step, input_qty=10, good_qty=9, defect_qty=1, **kw)

    def assess(self, level, valid_until=None):
        Competency.objects.create(employee=self.op, process=self.process, level=level, assessed_on=self.today,
                                  assessor=self.boss, valid_until=valid_until)

    def test_new_fields_saved(self):
        r = self.result(equipment=self.eq, shift=WorkResult.DAY, setup_min=15, rework_qty=2)
        r.refresh_from_db()
        self.assertEqual((r.equipment, r.shift, r.setup_min, r.rework_qty), (self.eq, 'DAY', 15, 2))

    def test_rework_more_than_good_rejected(self):
        r = WorkResult(work_order=self.wo, step=self.step, input_qty=10, good_qty=3, defect_qty=0, rework_qty=4)
        with self.assertRaises(ValidationError):
            r.full_clean()

    def test_operator_warning(self):
        from qms.training import operator_warning
        self.assertEqual(operator_warning(self.result()), '')  # 작업자 없음
        r = self.result(operator=self.op)
        self.assertIn('평가가 없습니다', operator_warning(r))
        self.assess(2)
        self.assertIn('수준 2', operator_warning(r))
        self.assess(3, valid_until=self.today - datetime.timedelta(days=1))
        self.assertIn('유효기한', operator_warning(r))
        self.assess(3)
        self.assertEqual(operator_warning(r), '')

    def test_notice_on_record_and_not_blocking(self):
        from core.api.records import _notices
        r = self.result(operator=self.op)  # 역량 평가 없이도 저장된다(경고만)
        def competency(): return [n for n in _notices(r, self.boss) if '역량' in n['message']]
        self.assertEqual(len(competency()), 1)
        self.assess(4)
        self.assertEqual(competency(), [])

    def test_spec_has_new_fields(self):
        from core.recordspec import SPECS
        spec = SPECS['core.workresult']
        for f in ('equipment', 'shift', 'setup_min', 'rework_qty'):
            self.assertIn(f, spec.create)
            self.assertIn(f, spec.edit)
