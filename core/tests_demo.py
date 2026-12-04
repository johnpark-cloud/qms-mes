"""예시 데이터 명령(demo_data): 모든 주요 모델에 행이 생기고, 다시 실행해도 행이 늘지 않는다."""
from io import StringIO

from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase

COVERED = [
    'core.Item', 'core.Process', 'core.BomLine', 'core.RoutingStep', 'core.WorkOrder', 'core.WorkResult', 'core.Lot', 'core.LotLink',
    'core.Shipment', 'core.Nonconformance', 'core.Hold', 'core.Partner', 'core.Department', 'core.FieldDef', 'core.NumberRule',
    'core.CodeValue', 'core.ImportProfile', 'core.Project',
    'qms.Inspection', 'qms.Measurement', 'qms.Gauge', 'qms.GaugeCalibration', 'qms.Qualification', 'qms.Capa', 'qms.ChangeRequest',
    'qms.Document', 'qms.DocumentRevision', 'qms.InternalAudit', 'qms.AuditFinding', 'qms.AuditChecklist', 'qms.AuditItem', 'qms.Evidence',
    'qms.CustomerClaim', 'qms.CustomerRule', 'qms.Scar', 'qms.PpapSubmission', 'qms.PpapElement', 'qms.InspectionSpec',
    'qms.Characteristic', 'qms.ControlPlan', 'qms.ControlPlanLine', 'qms.Memo',
    'personal.LeaveProfile', 'personal.LeaveUse', 'personal.Payslip',
    # 메뉴에 없는 하위 기록
    'core.DefectEntry', 'qms.LpaResult', 'qms.Clause', 'qms.FormRecord', 'qms.DocumentRead', 'qms.ObjectiveResult',
    'qms.ManagementReviewAction',
]
NO_DEMO = {'qms.exceltemplate', 'core.moduleswitch', 'auth.user'}  # 양식 파일·설정·보안 화면


def nav_models():
    """메뉴의 관리 목록 화면(admin:<앱>_<모델>_changelist)이 가리키는 모델."""
    from core.nav import NAV
    out = set()
    for _, items in NAV:
        for _, url, _ in items:
            if url.startswith('admin:') and url.endswith('_changelist'):
                app, _, model = url[6:-11].partition('_')
                out.add(f'{app}.{model}')
    return out - NO_DEMO


def counts():
    return {m._meta.label: m.objects.count() for app in ('core', 'qms', 'personal') for m in apps.get_app_config(app).get_models()}


class DemoDataTest(TestCase):
    def test_run_twice(self):
        get_user_model().objects.create_superuser('root', 'r@example.com', 'x')
        call_command('demo_data', stdout=StringIO())
        first = counts()
        for label in COVERED:
            self.assertGreaterEqual(first[label], 1, label)
        empty = sorted(m for m in nav_models() if not apps.get_model(m).objects.exists())
        self.assertEqual(empty, [], '예시 데이터가 없는 메뉴')
        self.assertGreaterEqual(first['core.Hold'], 3)
        self.assertTrue(get_user_model().objects.get(username='ex_lead').has_usable_password() is False)
        call_command('demo_data', stdout=StringIO())
        self.assertEqual(counts(), first)
        from qms.models import Characteristic, InspectionSpec
        self.assertTrue(Characteristic.objects.filter(spec__item__code='EX-R100', gauge_kind='외측 마이크로미터').exists())
        self.assertTrue(InspectionSpec.objects.filter(item__code='EX-F300', revision=2, approved_at__isnull=True).exists())
        # 조립 전용 흐름: 구매품 수입검사 → 체결 공정검사 → 시운전(출하검사) 합격, 수주에 이어지고 출하는 대기
        from core.models import Lot, RoutingStep, WorkOrder
        from qms.models import Inspection
        self.assertEqual([s.process.name for s in RoutingStep.objects.filter(item__code='EX-F320').order_by('seq')], ['체결', '시운전'])
        self.assertTrue(WorkOrder.objects.filter(number='EX-WO-006', so_line__order__number='EX-SO-003').exists())
        done = Inspection.objects.filter(lot__number='EX-L-F320-01')
        self.assertEqual(sorted(i.spec.inspection_type for i in done if i.result == 'PASS'), ['OUTGOING', 'PROCESS'])
        self.assertEqual(Inspection.objects.filter(lot__number__in=['EX-L-R110-01', 'EX-L-R120-01', 'EX-L-R130-01'], result='PASS').count(), 3)
        self.assertFalse(Lot.objects.get(number='EX-L-F320-01').shipments.exists())
        # 예시 부적합 문구가 바뀐 뒤 다시 돌려도 같은 LOT에 부적합을 또 만들지 않는다
        from qms.models import Nonconformance
        Nonconformance.objects.filter(lot__number='EX-L-F310-02', description__startswith='[예시]').update(description='[예시] 옛 문구')
        before = Nonconformance.objects.count()
        call_command('demo_data', stdout=StringIO())
        self.assertEqual(Nonconformance.objects.count(), before)

    def test_real_personal_records_untouched(self):
        import datetime
        from personal.models import LeaveProfile, LeaveUse, Payslip
        root = get_user_model().objects.create_superuser('root', 'r@example.com', 'x')
        LeaveProfile.objects.create(owner=root, hired_on=datetime.date(2020, 1, 2))
        call_command('demo_data', stdout=StringIO())
        self.assertFalse(LeaveUse.objects.filter(owner=root).exists())
        self.assertFalse(Payslip.objects.filter(owner=root).exists())
