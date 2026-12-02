"""SRM-lite 공급자 심사(2자): 심사 구분 '공급자', 대상 공급자 필수, 성적표에 최근 심사일·미조치 지적 수."""
import datetime

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from core.models import Partner, PurchaseOrder, PurchaseOrderLine, Item
from qms import kpi
from qms.models import AuditFinding, InternalAudit


class SupplierAuditTest(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.vendor = Partner.objects.create(name='B소재', is_supplier=True)
        item = Item.objects.create(code='R1', name='원판', item_type=Item.RAW)
        PurchaseOrderLine.objects.create(order=PurchaseOrder.objects.create(supplier=self.vendor), item=item, qty=1,
                                         due_on=self.today + datetime.timedelta(days=3))  # 성적표에 공급자가 뜨게

    def audit(self, days_ago, **kw):
        d = self.today - datetime.timedelta(days=days_ago)
        return InternalAudit.objects.create(name=f'공급자 심사 {days_ago}', kind='SUPPLIER', supplier=self.vendor,
                                            planned_date=d, performed_at=d, auditor='심사원', **kw)

    def row(self):
        return next(r for r in kpi.suppliers() if r['name'] == 'B소재')

    def test_supplier_kind_needs_supplier(self):
        with self.assertRaisesMessage(ValidationError, '공급자'):
            InternalAudit.objects.create(name='대상 없음', kind='SUPPLIER', planned_date=self.today, auditor='심사원')

    def test_supplier_must_be_supplier_partner(self):
        cust = Partner.objects.create(name='고객사', is_customer=True)
        with self.assertRaisesMessage(ValidationError, '공급자'):
            InternalAudit.objects.create(name='고객사 대상', kind='SUPPLIER', supplier=cust, planned_date=self.today, auditor='심사원')

    def test_scorecard_shows_last_audit_and_open_findings(self):
        old = self.audit(200)
        AuditFinding.objects.create(audit=old, grade='MAJOR', description='옛 지적')
        last = self.audit(10)
        AuditFinding.objects.create(audit=last, grade='MINOR', description='표지 누락')
        AuditFinding.objects.create(audit=last, grade='OBS', description='관찰')     # 관찰은 세지 않음
        row = self.row()
        self.assertEqual(row['audit_on'], last.performed_at)
        self.assertEqual(row['audit_open'], 2)  # 종결 안 된 심사의 CAPA 없는 중·경부적합(옛 심사 포함)

    def test_no_audit(self):
        row = self.row()
        self.assertIsNone(row['audit_on'])
        self.assertEqual(row['audit_open'], 0)
