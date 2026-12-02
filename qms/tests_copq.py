from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import TestCase

from core.models import Item, Lot, Nonconformance
from qms import kpi
from qms.models import QualityCost


class QualityCostTest(TestCase):
    def setUp(self):
        self.boss = User.objects.create_superuser('boss', password='pw')
        lot = Lot.objects.create(number='L-1', item=Item.objects.create(code='F1', name='브래킷', item_type=Item.FINISHED))
        Nonconformance.objects.create(lot=lot, description='찍힘', cost=1000)

    def cost(self, kind, amount):
        return QualityCost.objects.create(kind=kind, amount=amount, description='x')

    def test_monthly_paf(self):
        for kind, amount in (('INTERNAL', 500), ('CLAIM', 2000), ('FREIGHT', 300), ('PREVENTION', 100), ('APPRAISAL', 200)):
            self.cost(kind, amount)
        r = kpi.quality_costs(1)[0]
        self.assertEqual((r['prevention'], r['appraisal'], r['internal_nc'], r['internal'], r['claim'], r['freight'], r['external']),
                         (100, 200, 1000, 1500, 2000, 300, 2300))
        self.assertEqual(r['total'], 4100)
        self.assertAlmostEqual(r['failure_share'], 3800 / 4100 * 100)
        self.assertEqual(kpi.monthly(1)[0]['copq'], 1000)  # 기존 KPI(부적합 실패비용)는 그대로

    def test_amount_positive(self):
        with self.assertRaises(ValidationError):
            self.cost('INTERNAL', 0)

    def test_kpi_api_has_costs(self):
        self.cost('FREIGHT', 300)
        self.client.force_login(self.boss)
        data = self.client.get('/api/qms/kpi/?months=1').json()
        self.assertEqual(data['costs'][0]['total'], 1300)

    def test_registered(self):
        from core.modules import MODULES
        from core.recordspec import SPECS
        self.assertIn('qms.qualitycost', MODULES['qms_kpi'].models)
        self.assertIn('qms.qualitycost', SPECS)
