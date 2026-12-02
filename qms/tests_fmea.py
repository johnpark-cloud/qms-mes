"""QMS 보강 K1: PFMEA 조치 추적(담당·기한·완료 전 재평가). 승인된 관리계획서에도 조치는 기록한다(경고만, 막지 않음)."""
import datetime

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from core.models import Item, Process
from qms.due import due_items
from qms.models import ControlPlan, ControlPlanLine, FmeaAction


class FmeaActionTest(TestCase):
    def setUp(self):
        self.boss = User.objects.create_superuser('boss', password='pw')
        item = Item.objects.create(code='F1', name='브래킷', item_type=Item.FINISHED)
        self.plan = ControlPlan.objects.create(item=item)
        self.line = ControlPlanLine.objects.create(plan=self.plan, process=Process.objects.create(code='P10', name='프레스'), characteristic='두께', failure_mode='두께 미달',
                                                   severity=9, occurrence=5, detection=6)
        self.today = timezone.localdate()

    def act(self, **kw):
        kw.setdefault('due_date', self.today)
        return FmeaAction.objects.create(line=self.line, action='금형 보정', owner=self.boss, **kw)

    def test_done_requires_reevaluation(self):
        with self.assertRaises(ValidationError):
            self.act(done_on=self.today)
        a = self.act(done_on=self.today, new_severity=6, new_occurrence=2, new_detection=3, outcome='설계 변경으로 심각도 낮춤, Cpk 1.67 확인')
        self.assertEqual(a.before_ap, 'H')
        self.assertEqual(a.after_ap, 'L')

    def test_scale_checked(self):
        with self.assertRaises(ValidationError):
            self.act(new_occurrence=11)

    def test_allowed_after_plan_approval(self):
        from core.rules import approve
        approve(self.plan, self.boss, 'pw')
        self.act()  # 승인된 계획서의 항목은 잠기지만 조치 기록은 막지 않는다
        self.assertEqual(self.line.actions.count(), 1)

    def test_due_items(self):
        late = self.act(due_date=self.today - datetime.timedelta(days=1))
        self.act(due_date=self.today + datetime.timedelta(days=30))
        self.act(done_on=self.today, new_severity=9, new_occurrence=2, new_detection=3)
        self.assertEqual(due_items()['fmea_actions'], [late])

    def test_registered(self):
        from core.modules import MODULES
        from core.recordspec import SPECS
        self.assertIn('qms.fmeaaction', MODULES['qms_inspection'].models)
        self.assertIn('qms.fmeaaction', SPECS)
