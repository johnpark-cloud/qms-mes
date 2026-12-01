"""문서 체계(로드맵 B, ISO 9001 7.5): 문서 등급·상태·정기 검토, 배포·회수, 기록 보존 기간."""
import datetime

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.utils import timezone

from core.models import Department
from qms.due import due_items
from qms.models import Document, DocumentDistribution, DocumentRevision, RetentionRule, add_months


class DocumentSystemTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('qe', password='pw')
        self.dept = Department.objects.create(name='생산팀', code='PRD')
        self.today = timezone.localdate()

    def doc(self, number='QP-01', **kw):
        return Document.objects.create(number=number, title='문서 관리 절차서', level=Document.PROCEDURE, **kw)

    def rev(self, doc, approved_days_ago=None, **kw):
        r = DocumentRevision.objects.create(document=doc, change_note='제정', file=SimpleUploadedFile('a.pdf', b'x'), **kw)
        if approved_days_ago is not None:
            DocumentRevision.objects.filter(pk=r.pk).update(
                approved_by=self.user, approved_at=timezone.now() - datetime.timedelta(days=approved_days_ago))
            r.refresh_from_db()
        return r

    def test_status(self):
        d = self.doc()
        self.assertEqual(d.status, '작성 중')
        self.rev(d, approved_days_ago=1)
        self.assertEqual(d.status, '시행')
        self.rev(d)
        self.assertEqual(d.status, '개정 중')
        d.obsoleted_on = self.today
        self.assertEqual(d.status, '폐기')

    def test_external_needs_issuer(self):
        d = Document(number='EXT-1', title='IATF 16949', level=Document.EXTERNAL)
        with self.assertRaisesMessage(ValidationError, '발행처'):
            d.full_clean()
        d.issuer = 'IATF'
        d.full_clean()

    def test_form_needs_retention(self):
        d = Document(number='F-1', title='수입검사 의뢰서', level=Document.FORM)
        with self.assertRaisesMessage(ValidationError, '보존'):
            d.full_clean()
        d.retention_years = 3
        d.full_clean()

    def test_parent_cycle(self):
        a, b = self.doc('QM-01'), self.doc('QP-02')
        b.parent = a
        b.save()
        a.parent = b
        with self.assertRaisesMessage(ValidationError, '상위 문서'):
            a.full_clean()

    def test_next_review(self):
        d = self.doc(review_months=6)
        self.assertIsNone(d.next_review_on)
        r = self.rev(d, approved_days_ago=10)
        self.assertEqual(d.next_review_on, add_months(timezone.localdate(r.approved_at), 6))
        DocumentRevision.objects.filter(pk=r.pk).update(effective_on=self.today + datetime.timedelta(days=5))
        self.assertEqual(d.next_review_on, add_months(self.today + datetime.timedelta(days=5), 6))
        d.obsoleted_on = self.today
        self.assertIsNone(d.next_review_on)

    def test_effective_not_before_approval(self):
        r = self.rev(self.doc(), approved_days_ago=0)
        r.effective_on = self.today - datetime.timedelta(days=3)
        with self.assertRaisesMessage(ValidationError, '시행일'):
            r.clean()

    def test_review_due(self):
        due = self.doc('QP-01', review_months=12)
        self.rev(due, approved_days_ago=360)  # 검토일까지 약 5일
        later = self.doc('QP-02', review_months=12)
        self.rev(later, approved_days_ago=10)
        gone = self.doc('QP-03', review_months=12, obsoleted_on=self.today)
        self.rev(gone, approved_days_ago=400)
        self.assertEqual(due_items()['doc_reviews'], [due])

    def test_distribution_needs_holder(self):
        r = self.rev(self.doc(), approved_days_ago=1)
        with self.assertRaisesMessage(ValidationError, '부서나 사람'):
            DocumentDistribution(revision=r).full_clean()

    def test_recall_due(self):
        d = self.doc()
        old = self.rev(d, approved_days_ago=30)
        copy = DocumentDistribution.objects.create(revision=old, department=self.dept, copy_no='C-01')
        self.assertEqual(due_items()['doc_recalls'], [])  # 최신본 배포는 회수 대상 아님
        new = self.rev(d)
        self.assertEqual(due_items()['doc_recalls'], [])  # 새 개정이 승인 전이면 아직 아님
        DocumentRevision.objects.filter(pk=new.pk).update(approved_by=self.user, approved_at=timezone.now())
        self.assertEqual(due_items()['doc_recalls'], [copy])
        copy.withdrawn_on = self.today
        copy.save()
        self.assertEqual(due_items()['doc_recalls'], [])

    def test_recall_obsolete(self):
        d = self.doc()
        copy = DocumentDistribution.objects.create(revision=self.rev(d, approved_days_ago=30), user=self.user)
        d.obsoleted_on = self.today
        d.save()
        self.assertEqual(due_items()['doc_recalls'], [copy])

    def test_retention_rule(self):
        r = RetentionRule(target='core.nonconformance', years=0)
        with self.assertRaises(ValidationError):
            r.full_clean()
        r.years = 5
        r.full_clean()
        self.assertIn('core.nonconformance', dict(RetentionRule._meta.get_field('target').choices))
