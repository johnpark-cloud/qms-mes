"""H4 고객만족·납기 준수율(ISO 9001 9.1.2, IATF 9.1.2.1): 출하 납기·OTD, 고객 만족도 평가, 고객 성적표, 경영검토 입력."""
import datetime
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from core.models import Item, Lot, Partner, Shipment, WorkOrder
from qms import kpi
from qms.models import CustomerClaim, CustomerSatisfaction, ManagementReview, ObjectiveResult, QualityObjective


class CustomerTest(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.item = Item.objects.create(code='C1', name='셀', item_type=Item.FINISHED)
        self.wo = WorkOrder.objects.create(number='WO-1', item=self.item, planned_qty=10, due_date=self.today)
        self.lot = Lot.objects.create(number='CELL-1', item=self.item, work_order=self.wo)
        self.acme = Partner.objects.create(name='A사', is_customer=True)

    def ship(self, days_ago=0, **kw):
        at = timezone.now() - datetime.timedelta(days=days_ago)
        return Shipment.objects.create(**{'lot': self.lot, 'customer': 'A사', 'partner': self.acme, 'qty': 1000,
                                          'shipped_at': at} | kw)

    def test_due_falls_back_to_work_order(self):
        s = self.ship()
        self.assertEqual(s.due, self.today)
        self.assertTrue(s.on_time)
        s.due_date = self.today - datetime.timedelta(days=1)
        self.assertFalse(s.on_time)
        self.wo.due_date = None
        self.wo.save()
        self.assertIsNone(self.ship().on_time)  # 납기를 모르면 OTD 집계에서 뺀다

    def test_satisfaction_rules(self):
        kw = dict(partner=self.acme, surveyed_on=self.today, source=CustomerSatisfaction.SURVEY)
        for bad in (Decimal('-1'), Decimal('100.1')):
            with self.assertRaisesMessage(ValidationError, '0~100'):
                CustomerSatisfaction.objects.create(score=bad, **kw)
        with self.assertRaisesMessage(ValidationError, '0~100'):
            CustomerSatisfaction.objects.create(score=80, delivery=Decimal('120'), **kw)
        supplier = Partner.objects.create(name='B소재', is_supplier=True)
        with self.assertRaisesMessage(ValidationError, '고객사'):
            CustomerSatisfaction.objects.create(score=80, **(kw | {'partner': supplier}))

    def test_scorecard_row(self):
        self.ship()                                                   # 납기 당일 → 준수
        self.ship(due_date=self.today - datetime.timedelta(days=2), premium_freight=True)  # 지연 + 특별 운송
        CustomerClaim.objects.create(number='CL-1', customer='A사', partner=self.acme, lot=self.lot, description='x',
                                     defect_qty=2)
        CustomerSatisfaction.objects.create(partner=self.acme, surveyed_on=self.today - datetime.timedelta(days=90),
                                            source=CustomerSatisfaction.SURVEY, score=70)
        CustomerSatisfaction.objects.create(partner=self.acme, surveyed_on=self.today,
                                            source=CustomerSatisfaction.SCORECARD, score=85)
        row = next(r for r in kpi.customers(6) if r['name'] == 'A사')
        self.assertEqual((row['shipments'], row['shipped'], row['claims']), (2, 2000, 1))
        self.assertEqual((row['otd'], row['otd_n'], row['premium']), (50.0, 2, 1))
        self.assertEqual(row['ppm'], 1000)
        self.assertEqual((row['satisfaction'], row['partner']), (85, self.acme.pk))

    def test_monthly_otd_and_objective(self):
        self.ship()
        self.assertEqual(kpi.monthly(1)[0]['otd'], 100.0)
        obj = QualityObjective.objects.create(year=self.today.year, title='납기 준수율', metric=QualityObjective.OTD,
                                              target=95, plan='출하 계획 관리', owner=User.objects.create_user('own'),
                                              due_date=self.today)
        self.assertEqual((obj.direction, obj.unit), (QualityObjective.GE, '%'))
        res = ObjectiveResult.objects.create(objective=obj, month=self.today.replace(day=1))
        self.assertEqual(res.actual, 100)

    def test_api_permission_and_rows(self):
        self.ship()
        url = '/api/qms/customers/?months=3'
        plain = User.objects.create_user('plain', is_staff=True)
        self.client.force_login(plain)
        self.assertEqual(self.client.get(url).status_code, 403)
        eng = User.objects.create_user('eng', is_staff=True)
        eng.groups.add(Group.objects.get(name='품질엔지니어'))
        self.client.force_login(eng)
        d = self.client.get(url).json()
        self.assertEqual(d['months'], 3)
        self.assertEqual([(r['name'], r['otd']) for r in d['rows']], [('A사', 100.0)])

    def test_review_customer_feedback_autofill(self):
        self.ship()
        CustomerSatisfaction.objects.create(partner=self.acme, surveyed_on=self.today,
                                            source=CustomerSatisfaction.SURVEY, score=Decimal('82.5'))
        kw = dict(held_on=self.today, period_start=self.today - datetime.timedelta(days=30), period_end=self.today,
                  chair=User.objects.create_user('chair'), attendees='대표')
        r = ManagementReview.objects.create(**kw)
        self.assertIn('평균 82.5점', r.customer_feedback)
        self.assertIn('납기 준수율(OTD) 100.0%', r.customer_feedback)
        typed = ManagementReview.objects.create(customer_feedback='직접 쓴 내용', **kw)
        self.assertEqual(typed.customer_feedback, '직접 쓴 내용')
