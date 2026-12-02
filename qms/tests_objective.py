"""품질목표(ISO 9001 6.2): 달성 계획(무엇·자원·담당·기한)이 있어야 하고, 월 실적으로 달성·미달을 판정한다.
KPI에 있는 지표(PPM·초도 합격률·부적합 비용·D3 준수율)는 실적 칸을 비우면 그 달 값을 KPI에서 채운다."""
import datetime
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from qms import review
from qms.models import ObjectiveResult, QualityObjective


class QualityObjectiveTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('qe', password='pw')
        self.today = timezone.localdate()
        self.month = self.today.replace(day=1)

    def objective(self, **kw):
        return QualityObjective.objects.create(**{'year': self.today.year, 'title': '고객 불량 줄이기', 'target': 100,
                                                  'plan': '출하검사 강화', 'owner': self.user,
                                                  'due_date': self.today} | kw)

    def test_plan_required(self):
        with self.assertRaisesMessage(ValidationError, '달성 계획'):
            self.objective(plan=' ')

    def test_kpi_metric_sets_direction_and_unit(self):
        o = self.objective(metric=QualityObjective.PPM, direction=QualityObjective.GE)
        self.assertEqual((o.direction, o.unit), (QualityObjective.LE, 'PPM'))
        o = self.objective(metric=QualityObjective.FPY)
        self.assertEqual((o.direction, o.unit), (QualityObjective.GE, '%'))

    def test_status_from_latest_result(self):
        o = self.objective(direction=QualityObjective.LE, unit='건')
        self.assertEqual(o.status, '실적 없음')
        ObjectiveResult.objects.create(objective=o, month=self.month - datetime.timedelta(days=40), actual=150)
        self.assertEqual(o.status, '미달')
        r = ObjectiveResult.objects.create(objective=o, month=self.today, actual=80)
        self.assertEqual(r.month, self.month)  # 달의 첫날로 맞춘다
        self.assertEqual(o.status, '달성')

    def test_manual_result_needs_value(self):
        o = self.objective()
        with self.assertRaisesMessage(ValidationError, '실적'):
            ObjectiveResult.objects.create(objective=o, month=self.month)

    def test_kpi_result_filled_from_kpi(self):
        o = self.objective(metric=QualityObjective.COPQ, target=1000000)
        r = ObjectiveResult.objects.create(objective=o, month=self.month)
        self.assertEqual(r.actual, Decimal(0))  # 이 달 부적합 비용 합계(없으면 0)
        self.assertEqual(o.status, '달성')
        o = self.objective(metric=QualityObjective.FPY, target=95)
        with self.assertRaisesMessage(ValidationError, '실적'):  # 판정한 검사가 없으면 값이 없다
            ObjectiveResult.objects.create(objective=o, month=self.month)

    def test_management_review_reports_objectives(self):
        missed = self.objective(title='클레임 줄이기', direction=QualityObjective.LE, unit='건', target=2)
        ObjectiveResult.objects.create(objective=missed, month=self.month, actual=5)
        met = self.objective(title='교육 이수')
        ObjectiveResult.objects.create(objective=met, month=self.month, actual=120)
        self.objective(title='새 목표')
        self.objective(title='작년 목표', year=self.today.year - 1)
        text = review.performance(self.month, self.today)
        self.assertIn(f'품질목표({self.today.year}년): 3건 중 달성 1, 미달 1, 실적 없음 1', text)
        self.assertIn('미달: 클레임 줄이기 (목표 2건 이하, 실적 5건)', text)

    def test_kpi_api_lists_this_year_objectives_for_charts(self):
        """대시보드 그래프: 올해 품질목표마다 목표값·달성 기준·월 실적·상태를 KPI API에 싣는다. 품질목표 보기 권한이 있어야 보인다."""
        from django.contrib.auth.models import Permission
        o = self.objective(title='클레임 줄이기', direction=QualityObjective.LE, unit='건', target=2)
        ObjectiveResult.objects.create(objective=o, month=self.month, actual=5)
        self.objective(title='작년 목표', year=self.today.year - 1)
        viewer = User.objects.create_user('v', password='pw', is_staff=True)
        viewer.user_permissions.add(Permission.objects.get(codename='view_customerclaim'))
        self.client.force_login(viewer)
        self.assertEqual(self.client.get('/api/qms/kpi/').json()['objectives'], [])
        viewer.user_permissions.add(Permission.objects.get(codename='view_qualityobjective'))
        rows = self.client.get('/api/qms/kpi/').json()['objectives']
        self.assertEqual([(r['title'], r['target'], r['direction'], r['unit'], r['status']) for r in rows],
                         [('클레임 줄이기', 2.0, 'LE', '건', '미달')])
        self.assertEqual(rows[0]['series'], [{'month': self.month.strftime('%Y-%m'), 'actual': 5.0}])
        self.assertTrue(rows[0]['url'].startswith('/app/r/qms/qualityobjective/'))
