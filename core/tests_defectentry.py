"""MES J3 생산실적 불량 유형별 수량: 합계 ≤ 불량 수량, 나머지는 경고 띠(막지 않음)."""
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import TestCase

from core.api.records import _notices
from core.importer import targets
from core.models import DefectEntry, Item, Process, RoutingStep, WorkOrder, WorkResult
from core.recordspec import SPECS


class DefectEntryTest(TestCase):
    def setUp(self):
        item = Item.objects.create(code='F1', name='브래킷', item_type=Item.FINISHED)
        step = RoutingStep.objects.create(item=item, seq=10, process=Process.objects.create(code='P10', name='프레스'))
        wo = WorkOrder.objects.create(number='WO-1', item=item, planned_qty=10)
        self.r = WorkResult.objects.create(work_order=wo, step=step, input_qty=10, good_qty=7, defect_qty=3)
        self.user = User.objects.create_superuser('root', password='pw')

    def test_entries_up_to_defect_qty(self):
        DefectEntry.objects.create(work_result=self.r, defect_type='치수', qty=2)
        DefectEntry.objects.create(work_result=self.r, defect_type='외관', qty=1)
        self.assertEqual(self.r.defects.count(), 2)

    def test_sum_over_defect_qty_rejected(self):
        DefectEntry.objects.create(work_result=self.r, defect_type='치수', qty=2)
        with self.assertRaises(ValidationError):
            DefectEntry.objects.create(work_result=self.r, defect_type='외관', qty=2)

    def test_zero_qty_rejected(self):
        with self.assertRaises(ValidationError):
            DefectEntry(work_result=self.r, defect_type='치수', qty=0).full_clean()

    def test_lowering_defect_qty_below_entries_rejected(self):
        DefectEntry.objects.create(work_result=self.r, defect_type='치수', qty=2)
        self.r.defect_qty, self.r.good_qty = 1, 9
        with self.assertRaises(ValidationError):
            self.r.save()

    def test_unclassified_notice(self):
        DefectEntry.objects.create(work_result=self.r, defect_type='치수', qty=1)
        msgs = [n['message'] for n in _notices(self.r, self.user)]
        self.assertTrue(any('2' in m and '불량 유형' in m for m in msgs), msgs)
        DefectEntry.objects.create(work_result=self.r, defect_type='외관', qty=2)
        self.assertFalse(any('불량 유형' in n['message'] for n in _notices(self.r, self.user)))

    def test_child_on_workresult_and_not_import_target(self):
        self.assertIn('defects', [c.accessor for c in SPECS['core.workresult'].children])
        self.assertIn('core.defectentry', SPECS)
        self.assertNotIn('core.defectentry', targets())
