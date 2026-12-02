"""목록 열 설정: 사용자마다 보고 싶은 열만 고르고 순서를 정한다. 저장한 열은 목록·엑셀 내보내기에 같이 쓰인다."""
import datetime

from django.contrib.auth.models import Permission, User
from django.test import TestCase

from core.models import Item, Partner, SalesOrder, SalesOrderLine

URL = '/api/records/core.salesorder/'


class ListColumnsTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('a', password='pw', is_staff=True)
        self.user.user_permissions.add(Permission.objects.get(codename='view_salesorder'))
        self.client.force_login(self.user)
        cust = Partner.objects.create(code='C1', name='가나', is_customer=True)
        item = Item.objects.create(code='F1', name='브래킷', item_type=Item.FINISHED)
        self.so = SalesOrder.objects.create(customer=cust, ordered_on=datetime.date(2026, 11, 1))
        SalesOrderLine.objects.create(order=self.so, line_no=1, item=item, qty=10, requested_on=datetime.date(2026, 12, 20))
        SalesOrderLine.objects.create(order=self.so, line_no=2, item=item, qty=5, requested_on=datetime.date(2026, 12, 10))

    def keys(self, res):
        return [c['key'] for c in res.json()['columns']]

    def test_default_and_choices(self):
        body = self.client.get(URL).json()
        self.assertEqual([c['key'] for c in body['columns']], body['default_columns'])
        self.assertTrue({'total_qty', 'due'} <= {c['key'] for c in body['all_columns']})

    def test_save_applies_to_list_and_export(self):
        want = ['number', 'customer', 'total_qty', 'ordered_on', 'due']
        res = self.client.post(URL + 'columns/', {'columns': want}, content_type='application/json')
        self.assertEqual(res.status_code, 200)
        res = self.client.get(URL)
        self.assertEqual(self.keys(res), want)
        self.assertEqual(res.json()['results'][0]['cells']['total_qty'], '15')  # 수주 수량 합
        self.assertEqual(res.json()['results'][0]['cells']['due'], '2026-12-10')  # 가장 이른 납기
        from io import BytesIO
        from openpyxl import load_workbook
        ws = load_workbook(BytesIO(self.client.get(URL + '?export=xlsx').content)).active
        self.assertEqual([c.value for c in ws[1]][:5], ['수주 번호', '고객사', '수량', '수주일', '납기일'])

    def test_per_user(self):
        self.client.post(URL + 'columns/', {'columns': ['number', 'due']}, content_type='application/json')
        other = User.objects.create_user('b', password='pw', is_staff=True)
        other.user_permissions.add(Permission.objects.get(codename='view_salesorder'))
        self.client.force_login(other)
        body = self.client.get(URL).json()
        self.assertEqual([c['key'] for c in body['columns']], body['default_columns'])

    def test_rejects_unknown_and_resets(self):
        res = self.client.post(URL + 'columns/', {'columns': ['number', 'password']}, content_type='application/json')
        self.assertEqual(res.status_code, 400)
        self.client.post(URL + 'columns/', {'columns': ['number']}, content_type='application/json')
        self.client.post(URL + 'columns/', {'columns': []}, content_type='application/json')  # 빈 목록 = 기본으로
        body = self.client.get(URL).json()
        self.assertEqual(self.keys(self.client.get(URL)), body['default_columns'])

    def test_needs_view_perm(self):
        User.objects.create_user('c', password='pw', is_staff=True)
        self.client.login(username='c', password='pw')
        res = self.client.post(URL + 'columns/', {'columns': ['number']}, content_type='application/json')
        self.assertEqual(res.status_code, 403)
