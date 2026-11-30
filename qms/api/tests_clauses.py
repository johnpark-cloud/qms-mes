import datetime

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import TestCase
from rest_framework.test import APIClient

from core.importer import RESOLVE, targets
from core.models import Department, Partner
from qms.models import (AuditChecklist, AuditFinding, AuditItem, Capa, Clause, ClauseDocument, Document, Evidence, InternalAudit,
                        Standard)

URL = '/api/qms/clauses/matrix/'


class ClauseMatrixTest(TestCase):
    """심사 대응(C): 규격 조항마다 근거 문서·증적·열린 지적을 세어 빈칸·근거 부족·지적 있음·충족을 보인다."""

    def setUp(self):
        self.qa = Department.objects.create(code='QA', name='품질보증팀', sort=1)
        self.iso = Standard.objects.create(code='ISO9001:2015', name='ISO 9001', kind=Standard.CERT)
        self.c1 = Clause.objects.create(standard=self.iso, number='7.1.5', title='모니터링 및 측정 자원', owner_dept=self.qa)
        self.c2 = Clause.objects.create(standard=self.iso, number='8.4', title='외부 제공 프로세스 관리')
        self.c3 = Clause.objects.create(standard=self.iso, number='8.5.1', title='생산 관리')
        self.c4 = Clause.objects.create(standard=self.iso, number='8.6', title='제품 출시')
        self.c5 = Clause.objects.create(standard=self.iso, number='8.3', title='설계', applicable=False, exclusion_reason='설계 책임 없음')
        doc = Document.objects.create(number='QP-71', title='계측기 관리 절차')
        for c in (self.c1, self.c3, self.c4):
            ClauseDocument.objects.create(clause=c, document=doc)
        ck = AuditChecklist.objects.create(name='2026 내부심사')
        for c in (self.c1, self.c3):
            item = AuditItem.objects.create(checklist=ck, clause=c.number, requirement='증적 확인', clause_ref=c)
            Evidence.objects.create(item=item, document=doc)
        item4 = AuditItem.objects.create(checklist=ck, clause='8.6', requirement='출하 승인', clause_ref=self.c4)
        Evidence.objects.create(item=item4, document=doc)
        audit = InternalAudit.objects.create(name='상반기', planned_date=datetime.date(2026, 6, 1), auditor='심사원')
        AuditFinding.objects.create(audit=audit, clause='8.5.1', grade='MINOR', description='작업표준 미게시', clause_ref=self.c3)
        boss = User.objects.create_superuser('boss', password='x')
        done = Capa.objects.create(title='종결된 조치', source='AUDIT', action='a', owner=boss, due_date=datetime.date(2026, 7, 1),
                                   done_at=datetime.date(2026, 7, 1), effective=True, verified_at=datetime.date(2026, 7, 2),
                                   verified_by=boss, closed_at=datetime.date(2026, 7, 3))
        AuditFinding.objects.create(audit=audit, clause='8.6', grade='MAJOR', description='종결됨', clause_ref=self.c4, capa=done)
        AuditFinding.objects.create(audit=audit, clause='7.1.5', grade='OBS', description='관찰', clause_ref=self.c1)
        self.c = APIClient()
        self.c.force_login(boss)

    def test_matrix_status_per_clause(self):
        d = self.c.get(URL).json()
        self.assertEqual(d['standards'], [{'id': self.iso.pk, 'code': 'ISO9001:2015', 'name': 'ISO 9001', 'kind': 'CERT'}])
        rows = {r['number']: r for r in d['clauses']}
        self.assertEqual(list(rows), ['7.1.5', '8.3', '8.4', '8.5.1', '8.6'])  # 조항 번호 순(숫자 기준)
        self.assertEqual(rows['7.1.5']['status'], '충족')  # 관찰(OBS)은 열린 지적으로 세지 않는다
        self.assertEqual(rows['7.1.5']['owner_dept'], '품질보증팀')
        self.assertEqual(rows['7.1.5']['documents'][0]['number'], 'QP-71')
        self.assertEqual(rows['8.4']['status'], '빈칸')
        self.assertEqual(rows['8.5.1']['status'], '지적 있음')
        self.assertEqual(rows['8.5.1']['open_findings'], 1)
        self.assertEqual(rows['8.6']['status'], '충족')  # CAPA가 종결된 지적은 닫힘
        self.assertEqual(rows['8.3']['status'], '적용 제외')
        self.assertEqual(d['counts'], {'빈칸': 1, '근거 부족': 0, '지적 있음': 1, '충족': 2, '적용 제외': 1})

    def test_document_without_evidence_is_weak(self):
        ClauseDocument.objects.create(clause=self.c2, document=Document.objects.get(number='QP-71'))
        rows = {r['number']: r for r in self.c.get(URL).json()['clauses']}
        self.assertEqual((rows['8.4']['status'], rows['8.4']['evidences']), ('근거 부족', 0))

    def test_filter_by_standard(self):
        iatf = Standard.objects.create(code='IATF16949:2016', name='IATF 16949', kind=Standard.CERT)
        Clause.objects.create(standard=iatf, number='8.5.1.1', title='관리계획서')
        d = self.c.get(URL + f'?standard={iatf.pk}').json()
        self.assertEqual([r['number'] for r in d['clauses']], ['8.5.1.1'])
        self.assertEqual(len(d['standards']), 2)

    def test_needs_view_permission(self):
        c = APIClient()
        c.force_login(User.objects.create_user('nobody', password='x', is_staff=True))
        self.assertEqual(c.get(URL).status_code, 403)


class ClauseRulesTest(TestCase):
    def test_excluded_clause_needs_reason(self):
        iso = Standard.objects.create(code='ISO9001:2015', name='ISO 9001', kind=Standard.CERT)
        with self.assertRaises(ValidationError):
            Clause(standard=iso, number='8.3', title='설계', applicable=False).full_clean()
        with self.assertRaises(ValidationError):  # 규격 안에서 조항 번호는 하나
            Clause.objects.create(standard=iso, number='8.4', title='a')
            Clause(standard=iso, number='8.4', title='b').full_clean()

    def test_csr_needs_customer(self):
        with self.assertRaises(ValidationError):
            Standard(code='CSR-A', name='고객 A 요구사항', kind=Standard.CSR).full_clean()
        cust = Partner.objects.create(code='C1', name='고객사', is_customer=True)
        Standard(code='CSR-A', name='고객 A 요구사항', kind=Standard.CSR, partner=cust).full_clean()

    def test_clauses_importable_by_standard_code(self):
        t = targets()['qms.clause']
        self.assertEqual(t.match, ('standard', 'number'))
        self.assertIn('clause', targets()['qms.clausedocument'].columns)
        iso = Standard.objects.create(code='ISO9001:2015', name='ISO 9001', kind=Standard.CERT)
        c = Clause.objects.create(standard=iso, number='8.4', title='외부 제공')
        find = RESOLVE[('qms.audititem', 'clause_ref')]
        self.assertEqual(find('ISO9001:2015 / 8.4', {}), c.pk)
        with self.assertRaises(ValidationError):
            find('8.4', {})  # 규격 코드 없이는 못 찾는다


class CertificateTest(TestCase):
    """심사 대응(C2): 회사 인증서. 만료 90일 전부터 할 일에 띄우고, 같은 규격에 갱신 인증서가 있으면 뺀다."""

    def setUp(self):
        self.today = datetime.date.today()
        self.iso = Standard.objects.create(code='ISO9001:2015', name='ISO 9001', kind=Standard.CERT)
        self.iatf = Standard.objects.create(code='IATF16949:2016', name='IATF 16949', kind=Standard.CERT)

    def cert(self, std, days, no):
        from qms.models import Certificate
        return Certificate.objects.create(standard=std, certifier='인증기관', cert_no=no, scope='자동차 부품 제조',
                                          issued_on=self.today - datetime.timedelta(days=1000),
                                          valid_until=self.today + datetime.timedelta(days=days))

    def test_rules(self):
        from qms.models import Certificate
        with self.assertRaises(ValidationError):  # 유효기간이 발행일보다 앞일 수 없다
            Certificate(standard=self.iso, certifier='a', cert_no='1', issued_on=self.today,
                        valid_until=self.today - datetime.timedelta(days=1)).full_clean()
        law = Standard.objects.create(code='산안법', name='산업안전보건법', kind=Standard.LAW)
        with self.assertRaises(ValidationError):  # 인증서는 인증 규격에만
            Certificate(standard=law, certifier='a', cert_no='1', issued_on=self.today, valid_until=self.today).full_clean()

    def test_expiring_in_due_items(self):
        from qms.due import digest, due_items
        near = self.cert(self.iso, 89, 'ISO-1')
        self.cert(self.iatf, 91, 'IATF-1')
        self.cert(self.iatf, -10, 'IATF-0')  # 만료됐지만 갱신본(IATF-1)이 있으면 뺀다
        d = due_items()
        self.assertEqual(d['certificates'], [near])
        self.assertIn('회사 인증서 만료', [t for t, _ in digest(d)])

    def test_matrix_shows_current_certificate(self):
        self.cert(self.iso, -400, 'OLD')
        cur = self.cert(self.iso, 100, 'ISO-2')
        boss = User.objects.create_superuser('boss', password='x')
        c = APIClient()
        c.force_login(boss)
        got = c.get(URL, {'standard': self.iso.pk}).json()['certificate']
        self.assertEqual(got, {'id': cur.pk, 'cert_no': 'ISO-2', 'certifier': '인증기관', 'valid_until': str(cur.valid_until),
                               'days': 100, 'url': f'/app/r/qms/certificate/{cur.pk}'})


class CertificateReadTest(TestCase):
    """인증서 PDF를 읽어 인증 규격·번호·기관·범위·발행일·유효기한을 돌려준다. 아무것도 저장하지 않는다."""
    url = '/api/qms/clauses/certificate-read/'

    def setUp(self):
        self.iso = Standard.objects.create(code='ISO9001:2015', name='ISO 9001', kind=Standard.CERT)
        self.iatf = Standard.objects.create(code='IATF16949:2016', name='IATF 16949', kind=Standard.CERT)
        Standard.objects.create(code='KSQISO9001', name='KS 해설', kind=Standard.LAW)  # 인증 규격이 아니면 고르지 않는다
        self.c = APIClient()
        self.c.force_login(User.objects.create_superuser('boss', password='x'))

    def post(self, data, client=None):
        from django.core.files.uploadedfile import SimpleUploadedFile
        return (client or self.c).post(self.url, {'file': SimpleUploadedFile('cert.pdf', data, 'application/pdf')}, format='multipart')

    def test_reads_korean_certificate(self):
        from personal.tests_pdf import make_pdf
        from qms.models import Certificate
        pdf = make_pdf([(200, 760, '인 증 서'),
                        (50, 700, '인증번호'), (160, 700, ': KSA-QMS-2024-0123'),
                        (50, 680, '인증규격'), (160, 680, ': ISO 9001:2015'),
                        (50, 660, '인증범위'), (160, 660, ': 자동차 부품(브레이크 패드)의 생산'),
                        (50, 640, '발행일'), (160, 640, ': 2024년 3월 15일'),
                        (50, 620, '유효기간'), (160, 620, ': 2024.03.15 ~ 2027.03.14'),
                        (50, 600, '인증기관'), (160, 600, ': 한국표준협회')])
        r = self.post(pdf)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json(), {'standard': str(self.iso.pk), 'cert_no': 'KSA-QMS-2024-0123', 'certifier': '한국표준협회',
                                    'scope': '자동차 부품(브레이크 패드)의 생산', 'issued_on': '2024-03-15', 'valid_until': '2027-03-14'})
        self.assertFalse(Certificate.objects.exists())

    def test_reads_english_certificate_value_on_next_line(self):
        from personal.tests_pdf import make_pdf
        pdf = make_pdf([(200, 760, 'CERTIFICATE'),
                        (50, 720, 'Certificate No.'), (50, 705, 'IATF0412345'),
                        (50, 680, 'This is to certify that the quality management system of'),
                        (50, 665, 'Sample Parts Co., Ltd. complies with IATF 16949:2016'),
                        (50, 640, 'Scope of certification:'), (220, 640, 'Manufacture of brake pads'),
                        (50, 620, 'Issue Date: 15 January 2025'),
                        (50, 600, 'Expiry Date: 14 January 2028'),
                        (50, 560, 'DNV Business Assurance')])
        d = self.post(pdf).json()
        self.assertEqual(d, {'standard': str(self.iatf.pk), 'cert_no': 'IATF0412345', 'certifier': 'DNV Business Assurance',
                             'scope': 'Manufacture of brake pads', 'issued_on': '2025-01-15', 'valid_until': '2028-01-14'})

    def test_reads_column_layout_labels_above_values(self):
        """DNV식: 한 줄에 라벨 여러 개, 아랫줄에 같은 x로 값. 「Place and date」는 발행일, 「For the issuing office」는 기관."""
        from personal.tests_pdf import make_pdf
        pdf = make_pdf([(200, 760, 'CERTIFICATE'),
                        (59, 720, 'Certificate no'), (110, 720, '.'), (112, 720, ':'),
                        (209, 720, 'Initial certification date:'), (368, 720, 'Valid:'),
                        (59, 705, 'C123456'), (209, 705, '29 September 2025'),
                        (368, 705, '09 October 2026 – 28 September 2028'),
                        (60, 680, 'has been found to conform to the Quality Management System standard:'),
                        (60, 665, 'ISO 9001:2015'),
                        (60, 640, 'This certificate is valid for the following scope:'),
                        (60, 625, 'Design and Manufacture of Battery Pack .'),
                        (60, 600, 'Place and date:'), (376, 600, 'For the issuing office:'),
                        (60, 585, 'Barendrecht, 09 October 2026'), (376, 585, 'DNV - Business Assurance')])
        d = self.post(pdf).json()
        self.assertEqual(d, {'standard': str(self.iso.pk), 'cert_no': 'C123456', 'certifier': 'DNV - Business Assurance',
                             'scope': 'Design and Manufacture of Battery Pack.', 'issued_on': '2026-10-09',
                             'valid_until': '2028-09-28'})

    def test_reads_lrqa_style_korean_and_english(self):
        """LRQA식: 만기일자·Approval number, 띄어 쓴 번호(AS9 100 – 000…), 「적용범위는 다음과 같습니다:」 뒤 여러 줄 범위."""
        from personal.tests_pdf import make_pdf
        as9100 = Standard.objects.create(code='AS9100:2016', name='AS 9100', kind=Standard.CERT)
        ko = make_pdf([(50, 760, '현재 발행일자: 2025 년 12 월 16 일'), (300, 760, '최초 승인일자:'),
                       (300, 745, 'AS9100 -2022 년 12 월 16 일'),
                       (50, 730, '인증 만기일자: 2028 년 12 월 15 일'),
                       (50, 715, '인증서 식별번호: 10700001'),
                       (50, 690, 'AS9100D ( EN 910 0:2018 과 기술적으로 동등함)'),
                       (50, 670, '인증 번호: AS9 100 – 00012345'),
                       (50, 650, '이 경영시스템의 적용범위는 다음과 같습니다:'),
                       (50, 635, 'CNC , MCT 를 이용한 항공우주 및 산업용 저합금강 , 구조 부품'),
                       (50, 620, '제작 . 배터리 팩 및 배터리 관리 시스템 설계 및 제작 .'),
                       (50, 590, 'Signer Name'),
                       (50, 560, 'Issued by: LRQA Korea Limited')])
        self.assertEqual(self.post(ko).json(), {
            'standard': str(as9100.pk), 'cert_no': 'AS9100-00012345', 'certifier': 'LRQA Korea Limited',
            'scope': 'CNC, MCT 를 이용한 항공우주 및 산업용 저합금강, 구조 부품 제작. 배터리 팩 및 배터리 관리 시스템 설계 및 제작.',
            'issued_on': '2025-12-16', 'valid_until': '2028-12-15'})
        en = make_pdf([(50, 760, 'Issue date: 16 December 2025'), (300, 760, 'Original approval(s):'),
                       (50, 745, 'Expiry date: 15 December 2028'),
                       (50, 730, 'Certificate identity number: 10700002'),
                       (50, 700, 'AS9100D (technically equivalent to EN 9100:2018)'),
                       (50, 680, 'Approval number(s): AS9 100 – 00012345'),
                       (50, 660, 'The scope of this approval is applicable to:'),
                       (50, 645, 'Manufacture of actuator, structure parts by CNC, MCT in low alloy steel'),
                       (50, 630, 'for aerospace and industries. Design of battery pack.'),
                       (50, 600, 'Signer Name'),
                       (50, 570, 'Issued by: LRQA Limited')])
        d = self.post(en).json()
        self.assertEqual((d['cert_no'], d['certifier'], d['issued_on'], d['valid_until']),
                         ('AS9100-00012345', 'LRQA Limited', '2025-12-16', '2028-12-15'))
        self.assertEqual(d['scope'], 'Manufacture of actuator, structure parts by CNC, MCT in low alloy steel '
                                     'for aerospace and industries. Design of battery pack.')

    def test_missing_fields_are_null(self):
        from personal.tests_pdf import make_pdf
        d = self.post(make_pdf([(50, 700, '회의록 2026-01-05')])).json()
        self.assertEqual(d['cert_no'], None)
        self.assertEqual(d['standard'], None)

    def test_scanned_pdf_and_permission(self):
        from personal.tests_pdf import make_pdf
        r = self.post(make_pdf([]))
        self.assertEqual(r.status_code, 400)
        self.assertIn('글자를 찾지 못했습니다', r.json()['file'][0])
        c = APIClient()
        c.force_login(User.objects.create_user('nobody', password='x', is_staff=True))
        self.assertEqual(self.post(make_pdf([(50, 700, 'x')]), c).status_code, 403)


class ClauseEvidenceZipTest(TestCase):
    """C3: 규격(또는 조항 하나)의 근거 문서 최신 승인본·증적 첨부·인증서를 조항 폴더별 zip과 목록.csv로 받는다."""

    def setUp(self):
        import io
        import zipfile

        from django.contrib.contenttypes.models import ContentType
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.utils import timezone

        from core.models import Attachment, Item, Lot
        from qms.models import Certificate, DocumentRevision
        self.zipfile, self.io = zipfile, io
        self.iso = Standard.objects.create(code='ISO9001:2015', name='ISO 9001', kind=Standard.CERT)
        self.c1 = Clause.objects.create(standard=self.iso, number='7.1.5', title='모니터링 및 측정 자원')
        self.c2 = Clause.objects.create(standard=self.iso, number='8.5.1', title='생산 관리')
        Clause.objects.create(standard=self.iso, number='8.3', title='설계', applicable=False, exclusion_reason='설계 책임 없음')
        doc = Document.objects.create(number='QP-71', title='계측기 관리 절차')
        rev = DocumentRevision.objects.create(document=doc, revision='2', file=SimpleUploadedFile('qp.pdf', b'%PDF-doc'),
                                              change_note='개정')
        DocumentRevision.objects.filter(pk=rev.pk).update(approved_at=timezone.now())
        ClauseDocument.objects.create(clause=self.c1, document=doc)
        draft = Document.objects.create(number='QP-85', title='생산 관리 절차')  # 승인본 없음
        ClauseDocument.objects.create(clause=self.c2, document=draft)
        lot = Lot.objects.create(number='L-77', item=Item.objects.create(code='R1', name='양극재', item_type=Item.RAW))
        Attachment.objects.create(content_type=ContentType.objects.get_for_model(Lot), object_id=lot.pk,
                                  file=SimpleUploadedFile('m.jpg', b'jpg'), title='측정 사진.jpg')
        item = AuditItem.objects.create(checklist=AuditChecklist.objects.create(name='2026 내부심사'), clause='7.1.5',
                                        requirement='교정 기록', clause_ref=self.c1)
        Evidence.objects.create(item=item, record_type=ContentType.objects.get_for_model(Lot), record_id=lot.pk, note='교정 후 측정')
        Evidence.objects.create(item=item, note='현장 확인함')
        Certificate.objects.create(standard=self.iso, certifier='인증원', cert_no='C-1', issued_on=datetime.date(2026, 1, 1),
                                   valid_until=datetime.date(2029, 1, 1), file=SimpleUploadedFile('cert.pdf', b'%PDF-cert'))
        self.c = APIClient()
        self.c.force_login(User.objects.create_superuser('boss', password='x'))

    def get(self, client=None, **params):
        r = (client or self.c).get('/api/qms/clauses/evidence-zip/', {'standard': self.iso.pk, **params})
        if r.status_code != 200:
            return r, None, ''
        z = self.zipfile.ZipFile(self.io.BytesIO(r.content))
        return r, z, z.read('목록.csv').decode('utf-8-sig')

    def test_zip_has_clause_folders_documents_evidence_and_index(self):
        r, z, index = self.get()
        self.assertEqual(r['Content-Type'], 'application/zip')
        self.assertIn('ISO9001', r['Content-Disposition'])
        names = z.namelist()
        self.assertIn('7.1.5 모니터링 및 측정 자원/근거문서/QP-71_Rev2.pdf', names)
        self.assertEqual(z.read('7.1.5 모니터링 및 측정 자원/근거문서/QP-71_Rev2.pdf'), b'%PDF-doc')
        self.assertIn('7.1.5 모니터링 및 측정 자원/증적/L-77_1_측정 사진.jpg', names)
        self.assertIn('인증서/C-1.pdf', names)
        self.assertFalse(any(n.startswith('8.3') for n in names))  # 적용 제외 조항은 폴더 없음
        self.assertIn('QP-85', index)
        self.assertIn('승인본 없음', index)
        self.assertIn('현장 확인함', index)
        self.assertIn('적용 제외', index)
        from qms.api.clauses import _safe
        self.assertEqual(_safe('a/b\\c:d'), 'a_b_c_d')  # zip 경로 밖으로 못 나간다

    def test_one_clause(self):
        _, z, index = self.get(clause=self.c2.pk)
        self.assertFalse(any(n.startswith('7.1.5') for n in z.namelist()))
        self.assertNotIn('QP-71', index)
        self.assertIn('QP-85', index)

    def test_permissions(self):
        from django.contrib.auth.models import Permission
        staff = User.objects.create_user('qa', password='x', is_staff=True)
        cl = APIClient()
        cl.force_login(staff)
        r, _, _ = self.get(cl)
        self.assertEqual(r.status_code, 403)
        staff.user_permissions.add(Permission.objects.get(codename='view_clause'))
        staff = User.objects.get(pk=staff.pk)
        cl.force_login(staff)
        r, z, index = self.get(cl)
        self.assertEqual(z.namelist(), ['목록.csv'])  # 문서·첨부·인증서 보기 권한이 없으면 파일은 넣지 않고 목록에만 적는다
        self.assertIn('권한 없음', index)
