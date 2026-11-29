"""급여명세 PDF 읽기(personal/pdftext.py, /api/personal/payslip/read/)."""
import hashlib
import re
import zlib
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase

from . import pdftext
from .models import Payslip
from .pdftext import PdfError, read_payslip

User = get_user_model()
ROWS_PDF = Path(__file__).parent / 'testdata' / 'payslip_rows.pdf'  # 크롬 인쇄로 만든 「지급 | 금액 | 공제 | 금액」 표


def make_pdf(cells, size=10):
    """[(x, y, 글자)]를 글자 하나씩 2바이트 코드(=유니코드)로 그린 PDF. 글꼴은 ToUnicode 표로만 읽힌다."""
    chars = sorted({ch for _, _, t in cells for ch in t})
    cmap = ('begincmap\n1 begincodespacerange <0000> <FFFF> endcodespacerange\n'
            f'{len(chars)} beginbfchar\n' + ''.join(f'<{ord(c):04X}> <{ord(c):04X}>\n' for c in chars) +
            'endbfchar\nendcmap').encode()
    body = b'BT\n' + b''.join(
        f'/F1 {size} Tf 1 0 0 1 {x} {y} Tm <{"".join(f"{ord(c):04X}" for c in t)}> Tj\n'.encode() for x, y, t in cells) + b'ET'
    content = zlib.compress(body)
    objs = [b'<< /Type /Catalog /Pages 2 0 R >>',
            b'<< /Type /Pages /Kids [3 0 R] /Count 1 /Resources << /Font << /F1 5 0 R >> >> >>',
            b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Contents 4 0 R >>',
            b'<< /Length %d /Filter /FlateDecode >>\nstream\n' % len(content) + content + b'\nendstream',
            b'<< /Type /Font /Subtype /Type0 /BaseFont /X /Encoding /Identity-H /ToUnicode 6 0 R >>',
            b'<< /Length %d >>\nstream\n' % len(cmap) + cmap + b'\nendstream']
    return b'%PDF-1.4\n' + b''.join(b'%d 0 obj\n' % (i + 1) + o + b'\nendobj\n' for i, o in enumerate(objs)) + b'%%EOF'


def rc4(key, data):
    S, j = list(range(256)), 0
    for i in range(256):
        j = (j + S[i] + key[i % len(key)]) % 256
        S[i], S[j] = S[j], S[i]
    i = j = 0
    out = bytearray()
    for c in data:
        i = (i + 1) % 256
        j = (j + S[i]) % 256
        S[i], S[j] = S[j], S[i]
        out.append(c ^ S[(S[i] + S[j]) % 256])
    return bytes(out)


def encrypt_pdf(pdf, user=b''):
    """make_pdf 결과를 RC4 128비트(V2·R3)로 잠근다. 사용자 암호가 비면 뷰어는 암호 없이 열지만 스트림은 암호문이다."""
    pad = bytes.fromhex('28BF4E5E4E758A4164004E56FFFA01082E2E00B6D0683E802F0CA9FE6453697A')
    owner, fid, perm = bytes(range(32)), b'0123456789abcdef', -4
    key = hashlib.md5((user + pad)[:32] + owner + (perm & 0xffffffff).to_bytes(4, 'little') + fid).digest()
    for _ in range(50):
        key = hashlib.md5(key).digest()
    u = hashlib.md5(pad + fid).digest()
    for i in range(20):
        u = rc4(bytes(b ^ i for b in key), u)

    def lock(m):
        num = int(m.group(1))
        k = hashlib.md5(key + num.to_bytes(3, 'little') + bytes(2)).digest()
        return m.group(1) + b' 0 obj\n' + m.group(2) + b'stream\n' + rc4(k, m.group(3)) + b'\nendstream'
    pdf = re.sub(rb'(\d+) 0 obj\n(<<[^\n]*>>\n)stream\n(.*?)\nendstream', lock, pdf, flags=re.S)
    enc = b'7 0 obj\n<< /Filter /Standard /V 2 /R 3 /Length 128 /P -4 /O <%s> /U <%s> >>\nendobj\n' % (
        owner.hex().encode(), (u + bytes(16)).hex().encode())
    trailer = b'trailer\n<< /Root 1 0 R /Encrypt 7 0 R /ID [<%s> <%s>] >>\n' % (fid.hex().encode(), fid.hex().encode())
    return pdf.replace(b'%%EOF', enc + trailer + b'%%EOF')


class ReadPayslipTest(TestCase):
    def test_rows_table_from_chrome_pdf(self):
        # 금액이 오른쪽 정렬이라 바로 옆 공제 항목과 붙어 있어도 나눈다. 합계·근무일수는 항목이 아니다.
        d = read_payslip(ROWS_PDF.read_bytes())
        self.assertEqual((d['month'], d['base_pay']), ('2026-03', '2800000'))  # 입사일(2019.03)이 아니라 머리말의 월
        self.assertEqual([(l['kind'], l['name'], l['amount']) for l in d['lines']], [
            ('PLUS', '식대', '200000'), ('PLUS', '연장근로수당', '312500'),
            ('MINUS', '국민연금', '126000'), ('MINUS', '건강보험', '99260'),
            ('MINUS', '소득세', '84850'), ('MINUS', '지방소득세', '8480')])

    def test_header_row_with_amounts_below(self):
        d = read_payslip(make_pdf([
            (50, 760, '귀속 2026년 5월 급여'),
            (50, 700, '기본급'), (150, 700, '식대'), (250, 700, '지급총액'),
            (40, 680, '3,000,000'), (150, 680, '200,000'), (240, 680, '3,200,000'),
            (50, 640, '국민연금'), (150, 640, '고용보험'),
            (50, 620, '135,000'), (150, 620, '27,000'),
            (50, 580, '상여금 500,000원'),  # 한 칸에 적힌 항목·금액
        ]))
        self.assertEqual((d['month'], d['base_pay']), ('2026-05', '3000000'))
        self.assertEqual([(l['kind'], l['name'], l['amount']) for l in d['lines']], [
            ('PLUS', '식대', '200000'), ('PLUS', '상여금', '500000'),
            ('MINUS', '국민연금', '135000'), ('MINUS', '고용보험', '27000')])

    def test_reads_rc4_pdf_with_empty_user_password(self):  # 급여 프로그램이 소유자 암호만 걸어 내보내는 명세서
        pdf = make_pdf([(50, 760, '귀속 2026년 10월 급여'),(50, 700, '기본급 3,000,000'), (50, 680, '식대 200,000')])
        d = read_payslip(encrypt_pdf(pdf))
        self.assertEqual((d['month'], d['base_pay'], d['lines'][0]['name']), ('2026-10', '3000000', '식대'))
        with self.assertRaisesMessage(PdfError, '암호를 입력해야 열리는 PDF'):
            read_payslip(encrypt_pdf(pdf, user=b'1234'))

    def test_rejects_non_pdf_encrypted_and_image_only(self):
        with self.assertRaisesMessage(PdfError, 'PDF 파일이 아닙니다'):
            read_payslip(b'hello')
        with self.assertRaisesMessage(PdfError, '암호가 걸린 PDF'):
            read_payslip(make_pdf([(1, 1, '식대')]).replace(b'/Count 1', b'/Count 1 /Encrypt 9 0 R'))
        with self.assertRaisesMessage(PdfError, '글자를 찾지 못했습니다'):
            read_payslip(make_pdf([]))

    def test_stream_size_limit(self):  # 압축 폭탄: 정해진 크기를 넘게 풀리면 멈춘다
        with mock.patch.object(pdftext, 'MAX_STREAM', 10), self.assertRaisesMessage(PdfError, '너무 큽니다'):
            read_payslip(make_pdf([(1, 1, '기본급 3,000,000')]))


class PayslipReadApiTest(TestCase):
    url = '/api/personal/payslip/read/'

    def test_reads_without_saving_and_needs_login(self):
        pdf = SimpleUploadedFile('명세.pdf', ROWS_PDF.read_bytes(), content_type='application/pdf')
        self.assertEqual(self.client.post(self.url, {'file': pdf}).status_code, 403)
        u = User.objects.create_user('a', is_staff=True)
        self.client.force_login(u)
        pdf.seek(0)
        r = self.client.post(self.url, {'file': pdf})
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()['base_pay'], '2800000')
        self.assertFalse(Payslip.objects.exists())

    def test_bad_file_is_400_with_message(self):
        self.client.force_login(User.objects.create_user('a', is_staff=True))
        r = self.client.post(self.url, {'file': SimpleUploadedFile('a.pdf', b'%PDF-1.4 garbage')})
        self.assertEqual(r.status_code, 400)
        self.assertIn('글자를 찾지 못했습니다', r.content.decode())
        self.assertEqual(self.client.post(self.url, {}).status_code, 400)
