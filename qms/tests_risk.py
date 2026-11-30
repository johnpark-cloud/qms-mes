"""리스크·기회 등록부(ISO 9001 6.1): 점수 = 발생가능성 × 영향. 높은 리스크는 대응 계획이 있어야 하고, 완료하려면 재평가가 있어야 한다."""
import datetime

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from qms import review
from qms.due import due_items
from qms.models import ManagementReview, Risk


class RiskTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('qe', password='pw')
        self.today = timezone.localdate()

    def risk(self, **kw):
        return Risk.objects.create(**{'kind': Risk.RISK, 'title': '단일 공급사 의존', 'likelihood': 2, 'impact': 3} | kw)

    def test_score_and_level(self):
        r = self.risk()
        self.assertEqual((r.score, r.level), (6, '보통'))
        r = self.risk(likelihood=1, impact=4)
        self.assertEqual((r.score, r.level), (4, '낮음'))

    def test_range_checked(self):
        with self.assertRaises(ValidationError):
            self.risk(likelihood=6)
        with self.assertRaises(ValidationError):
            self.risk(impact=0)

    def test_high_risk_needs_plan(self):
        with self.assertRaisesMessage(ValidationError, '대응 조치'):
            self.risk(likelihood=4, impact=4)
        r = self.risk(likelihood=4, impact=4, action='2차 공급사 승인', owner=self.user, due_date=self.today)
        self.assertEqual((r.score, r.level), (16, '높음'))
        self.risk(kind=Risk.OPPORTUNITY, likelihood=4, impact=4)  # 기회는 계획 없이 적어 둘 수 있다

    def test_close_needs_reassessment(self):
        r = self.risk()
        r.closed_on = self.today
        with self.assertRaisesMessage(ValidationError, '재평가'):
            r.save()
        r.residual_likelihood, r.residual_impact = 1, 3
        r.save()
        self.assertEqual(r.residual_score, 3)

    def test_empty_choice_shows_blank(self):
        from core.recordspec import value_of  # 빈 선택지(재평가 전)는 None이 아니라 빈 글: 화면이 글로 다룬다
        self.assertEqual(value_of(self.risk(), 'residual_likelihood'), ('', None))

    def test_due_lists_open_actions_within_7_days(self):
        late = self.risk(owner=self.user, due_date=self.today - datetime.timedelta(days=1))
        soon = self.risk(owner=self.user, due_date=self.today + datetime.timedelta(days=7))
        self.risk(owner=self.user, due_date=self.today + datetime.timedelta(days=8))
        self.risk(due_date=self.today, closed_on=self.today, residual_likelihood=1, residual_impact=1)
        self.assertEqual(due_items()['risks'], [late, soon])

    def test_management_review_summarises_register(self):
        self.risk(likelihood=4, impact=4, action='2차 공급사', owner=self.user, due_date=self.today - datetime.timedelta(days=1))
        self.risk(kind=Risk.OPPORTUNITY)
        self.risk(closed_on=self.today, residual_likelihood=1, residual_impact=2)
        text = review.risks(self.today - datetime.timedelta(days=30), self.today)
        self.assertIn('진행 중 리스크 1건(높음 1), 기회 1건', text)
        self.assertIn('대응 기한 지남 1건', text)
        self.assertIn('검토 기간 완료 1건', text)
        mr = ManagementReview.objects.create(period_start=self.today, period_end=self.today, chair=self.user, attendees='대표')
        self.assertIn('진행 중 리스크', mr.risks)
        mr = ManagementReview.objects.create(period_start=self.today, period_end=self.today, chair=self.user, attendees='대표', risks='직접')
        self.assertEqual(mr.risks, '직접')
