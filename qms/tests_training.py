"""H3 교육·역량(ISO 9001 7.2, IATF 7.2.1~7.2.4): 교육·참석, 역량 평가 규칙, 만료 알림, 역량 매트릭스."""
import datetime

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from core.models import Process
from qms.due import expiring_competencies
from qms.models import Competency, Training, TrainingAttendance
from qms.training import matrix


class TrainingTest(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.boss = User.objects.create_user('boss')
        self.kim = User.objects.create_user('kim', first_name='김')
        self.lee = User.objects.create_user('lee', first_name='이')
        self.press = Process.objects.create(code='P10', name='프레스')

    def comp(self, employee=None, **kw):
        kw = dict(employee=employee or self.kim, process=self.press, level=3, assessed_on=self.today, assessor=self.boss) | kw
        return Competency.objects.create(**kw)

    def test_competency_needs_process_or_skill(self):
        with self.assertRaisesMessage(ValidationError, '공정 또는 기술'):
            self.comp(process=None, skill=' ')
        self.assertEqual(self.comp(process=None, skill='용접').column, '용접')
        self.assertEqual(self.comp().column, '프레스')

    def test_competency_level_1_to_4(self):
        for bad in (0, 5):
            with self.assertRaisesMessage(ValidationError, '1~4'):
                self.comp(level=bad)

    def test_attendance_score_0_to_100(self):
        t = Training.objects.create(title='SPC 기초', kind=Training.JOB, held_on=self.today, hours=4, trainer='사내 강사')
        with self.assertRaisesMessage(ValidationError, '0~100'):
            TrainingAttendance.objects.create(training=t, employee=self.kim, score=101)
        a = TrainingAttendance.objects.create(training=t, employee=self.kim, score=90)
        self.assertEqual(a.result, TrainingAttendance.PASS)
        self.assertEqual(list(t.attendees.all()), [a])

    def test_expiring_competencies(self):
        soon = self.comp(valid_until=self.today + datetime.timedelta(days=10))
        self.comp(employee=self.lee, valid_until=self.today + datetime.timedelta(days=90))  # 멀다
        self.comp(employee=self.lee, process=None, skill='용접', valid_until=self.today - datetime.timedelta(days=1))
        self.comp(employee=self.lee, process=None, skill='용접', valid_until=self.today + datetime.timedelta(days=365))  # 갱신됨
        self.assertEqual(expiring_competencies(self.today), [soon])

    def test_matrix_uses_latest_assessment(self):
        self.comp(level=1, assessed_on=self.today - datetime.timedelta(days=100))
        self.comp(level=3)
        self.comp(employee=self.lee, process=None, skill='용접', level=2, valid_until=self.today - datetime.timedelta(days=1))
        m = matrix(self.today)
        self.assertEqual(m['columns'], ['용접', '프레스'])
        rows = {r['employee']: r['cells'] for r in m['rows']}
        self.assertEqual(rows['김'], {'프레스': {'level': 3, 'expired': False}})
        self.assertEqual(rows['이'], {'용접': {'level': 2, 'expired': True}})

    def test_matrix_api_needs_permission(self):
        self.comp()
        self.client.force_login(User.objects.create_user('nobody', is_staff=True))
        self.assertEqual(self.client.get('/api/qms/training/matrix/').status_code, 403)
        self.client.force_login(User.objects.create_superuser('root'))
        data = self.client.get('/api/qms/training/matrix/').json()
        self.assertEqual(data['columns'], ['프레스'])
        self.assertEqual(data['rows'][0]['cells']['프레스']['level'], 3)
