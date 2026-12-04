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


class DocumentContentTest(TestCase):
    """문서 종류·등급 드롭다운(기준서 추가)과 개정 내용(sections): 절·표를 앱에서 쓰고 고친다."""

    def setUp(self):
        self.doc = Document.objects.create(number='KP-01', title='부적합품 관리 절차서', level=Document.PROCEDURE)

    def rev(self, **kw):
        kw.setdefault('change_note', '제정')
        r = DocumentRevision(document=self.doc, **kw)
        r.full_clean()
        r.save()
        return r

    def test_level_has_standard(self):
        self.assertEqual([k for k, _ in Document.LEVELS], ['MANUAL', 'PROC', 'STD', 'INST', 'FORM', 'EXT'])
        self.assertIn('기준서', dict(Document.LEVELS).values())

    def test_doc_type_is_dropdown(self):
        d = Document(number='D-1', title='x', doc_type='관리계획서')
        d.full_clean()
        d.doc_type = ''
        d.full_clean()  # 비워 둘 수 있다
        d.doc_type = '아무 말'
        with self.assertRaises(ValidationError) as cm:
            d.full_clean()
        self.assertIn('doc_type', cm.exception.message_dict)
        for t in ('품질매뉴얼', '절차서', '작업표준서', '검사기준서', '관리계획서', 'FMEA'):
            self.assertIn(t, dict(Document._meta.get_field('doc_type').choices))

    def test_sections_only_revision_is_valid(self):
        r = self.rev(sections=[{'title': '1. 적용범위', 'text': '공정 전체', 'columns': [], 'rows': []}])
        self.assertEqual(r.sections[0]['title'], '1. 적용범위')
        with self.assertRaisesMessage(ValidationError, '원본 파일이나 본문'):
            DocumentRevision(document=Document.objects.create(number='KP-02', title='빈 문서'), change_note='빈 개정').full_clean()

    def test_sections_validation(self):
        def bad(sections, msg):
            with self.assertRaisesMessage(ValidationError, msg):
                DocumentRevision(document=self.doc, change_note='x', sections=sections).full_clean()
        bad({'title': 'x'}, '목록')
        bad(['x'], '형식')
        bad([{'title': ' ', 'text': 'a'}], '제목')
        bad([{'title': 'a', 'text': 3}], '글')
        bad([{'title': 'a', 'text': '', 'columns': 'x'}], '열')
        bad([{'title': 'a', 'text': '', 'columns': ['가', '나'], 'rows': [['1', '2', '3']]}], '열보다')
        bad([{'title': 'a', 'text': 'b'}] * 101, '100개')

    def test_sections_none_becomes_empty_list(self):
        r = DocumentRevision(document=self.doc, change_note='x', body='본문', sections=None)
        r.full_clean()
        self.assertEqual(r.sections, [])

    def test_new_revision_copies_previous_sections(self):
        first = self.rev(sections=[{'title': '2. 목적', 'text': '목적', 'columns': ['항목'], 'rows': [['가']]}])
        second = DocumentRevision(document=self.doc, change_note='개정')
        second.full_clean()
        second.save()
        self.assertEqual(second.sections, first.sections)
        second.sections[0]['rows'][0][0] = '나'
        self.assertEqual(first.sections[0]['rows'][0][0], '가')  # 복사본이라 직전 개정은 그대로

    def test_file_revision_does_not_copy_sections(self):
        self.rev(sections=[{'title': 'a', 'text': 'b', 'columns': [], 'rows': []}])
        r = self.rev(file=SimpleUploadedFile('a.pdf', b'x'), change_note='파일 개정')
        self.assertEqual(r.sections, [])

    def test_latest_revision(self):
        self.assertIsNone(self.doc.latest_revision)
        self.rev(body='가')
        second = self.rev(body='나', change_note='개정')
        self.assertEqual(self.doc.latest_revision, second)
