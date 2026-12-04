"""내보내기: 목록은 ?export=xlsx(파일)·?export=pdf(인쇄 화면이 그릴 문서), 회사 이름은 data/brand/name.txt."""
import tempfile
from io import BytesIO
from pathlib import Path

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from openpyxl import load_workbook

from core.export import document_xlsx, table_doc
from core.models import Item
from core.views import find_brand_name


class ExportTest(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_superuser('admin'))
        Item.objects.create(code='P-1', name='브래킷', item_type=Item.FINISHED)

    def test_list_pdf_is_print_document(self):
        doc = self.client.get('/api/core/items/?export=pdf').json()
        self.assertEqual((doc['title'], doc['landscape'], doc['draft']), ('품번', True, False))
        self.assertIn(['건수', '1건'], doc['head'])
        self.assertEqual(doc['tables'][0]['rows'][0][0], 'P-1')
        self.assertEqual(self.client.get('/api/core/items/?export=xlsx').status_code, 200)  # 같은 목록의 .xlsx

    def test_brand_name_from_data_dir(self):
        with tempfile.TemporaryDirectory() as tmp, override_settings(DATA_DIR=Path(tmp)):
            self.assertEqual(find_brand_name(), '')
            self.assertEqual(self.client.get('/api/auth/me/').json()['brand_name'], '')
            (Path(tmp) / 'brand').mkdir()
            (Path(tmp) / 'brand' / 'name.txt').write_text('\ufeff가나 주식회사\n둘째 줄', encoding='utf-8')
            self.assertEqual(find_brand_name(), '가나 주식회사')  # BOM 제거, 첫 줄만
            self.assertEqual(self.client.get('/api/auth/me/').json()['brand_name'], '가나 주식회사')
            doc = table_doc('관리대장', ['A'], [[1], [None]])
            self.assertEqual(doc['brand'], '가나 주식회사')
            self.assertEqual(doc['tables'][0]['rows'], [[1], ['']])
            ws = load_workbook(BytesIO(document_xlsx(doc))).active
            self.assertEqual(ws['A1'].value, '가나 주식회사')  # CI 띠
            self.assertEqual(ws['A2'].value, '관리대장')
