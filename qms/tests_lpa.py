"""QMS 보강 K2: 계층별 공정 감사(LPA). 질문은 심사 체크리스트, 감사를 만들면 질문별 결과 줄이 생긴다.
NG는 내용·즉시 조치를 적어야 하고, 층마다 주기(1층 매일·2층 매주·3층 매월)가 지나면 내 할 일에 뜬다(경고만, 막지 않음)."""
import datetime

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from core.models import Process
from qms.due import due_items
from qms.models import AuditChecklist, AuditItem, LpaAudit


class LpaTest(TestCase):
    def setUp(self):
        self.boss = User.objects.create_superuser('boss', password='pw')
        self.press = Process.objects.create(code='P10', name='프레스')
        self.cl = AuditChecklist.objects.create(name='LPA 프레스')
        AuditItem.objects.create(checklist=self.cl, clause='1', requirement='작업표준서가 게시되어 있는가')
        AuditItem.objects.create(checklist=self.cl, clause='2', requirement='초품 검사 기록이 있는가')
        self.today = timezone.localdate()

    def audit(self, layer=1, days_ago=0):
        return LpaAudit.objects.create(layer=layer, process=self.press, checklist=self.cl, auditor=self.boss,
                                       audited_on=self.today - datetime.timedelta(days=days_ago))

    def test_results_created_from_checklist(self):
        a = self.audit()
        self.assertEqual(a.results.count(), 2)
        self.assertEqual(a.unanswered, 2)
        self.assertEqual(a.ng_count, 0)

    def test_ng_needs_action(self):
        r = self.audit().results.first()
        r.ok = False
        with self.assertRaises(ValidationError):
            r.save()
        r.action = '표준서 재게시'
        r.save()
        self.assertEqual(r.audit.ng_count, 1)
        self.assertEqual(r.audit.unanswered, 1)

    def test_due_by_layer_frequency(self):
        self.audit(layer=1, days_ago=2)  # 매일: 지남
        self.audit(layer=3, days_ago=2)  # 매월: 아직
        rows = due_items()['lpa']
        self.assertEqual([(a.layer, a.next_due) for a in rows], [(1, self.today - datetime.timedelta(days=1))])
        self.audit(layer=1, days_ago=0)  # 오늘 했으면 최신 감사 기준으로 빠진다
        self.assertEqual(due_items()['lpa'], [])

    def test_registered(self):
        from core.modules import MODULES
        from core.recordspec import SPECS
        for label in ('qms.lpaaudit', 'qms.lparesult'):
            self.assertIn(label, MODULES['qms_audit'].models)
            self.assertIn(label, SPECS)
