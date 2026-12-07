import io
from unittest import mock

from django.contrib.auth.models import Permission, User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from openpyxl import load_workbook
from rest_framework.test import APIClient

from core.tests_import_log import temp_imports
from core.models import (BomLine, CodeValue, Equipment, ImportProfile, Item, NumberRule, Partner, Process, Project, RoutingStep,
                         RoutingTemplate, RoutingTemplateStep)


def grant(user, *codes):
    for c in codes:
        user.user_permissions.add(Permission.objects.get(content_type__app_label='core', codename=c))


class ItemApiTest(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.boss = User.objects.create_superuser('boss', password='x')
        self.client.force_login(self.boss)
        self.raw = Item.objects.create(code='R1', name='양극재', item_type=Item.RAW)
        self.raw2 = Item.objects.create(code='R2', name='음극재', item_type=Item.RAW)
        self.fin = Item.objects.create(code='F1', name='셀', item_type=Item.FINISHED)
        self.p1 = Process.objects.create(code='P10', name='코팅')
        self.p2 = Process.objects.create(code='P20', name='조립')

    def put(self, item, **body):
        d = self.client.get(f'/api/core/items/{item.pk}/').json()
        body.setdefault('version', d['version'])
        body.setdefault('bom', [])
        body.setdefault('routing', [])
        return self.client.put(f'/api/core/items/{item.pk}/', body, format='json')

    def test_list_tabs_search_export(self):
        d = self.client.get('/api/core/items/?tab=FIN').json()
        self.assertEqual(d['count'], 1)
        self.assertEqual(d['results'][0]['code'], 'F1')
        self.assertEqual(self.client.get('/api/core/items/?tab=RAW').json()['count'], 2)
        self.assertEqual(self.client.get('/api/core/items/?q=셀').json()['count'], 1)
        r = self.client.get('/api/core/items/?export=xlsx')
        ws = load_workbook(io.BytesIO(r.content)).active
        self.assertEqual([c.value for c in ws[1]], ['품번', '품명', '구분', '프로젝트', 'BOM 수', '라우팅 수'])

    def test_create_and_duplicate(self):
        body = {'code': 'N1', 'name': '새것', 'item_type': 'SEMI'}
        r = self.client.post('/api/core/items/', body, format='json')
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.json()['code'], 'N1')
        r = self.client.post('/api/core/items/', body, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('code', r.json()['fields'])

    def test_save_bom_routing(self):
        r = self.put(self.fin, bom=[{'component': self.raw.pk, 'qty': '0.25'}, {'component': self.raw2.pk, 'qty': '2'}],
                     routing=[{'seq': 10, 'process': self.p1.pk}, {'seq': 20, 'process': self.p2.pk}])
        self.assertEqual(r.status_code, 200, r.content)
        d = r.json()
        self.assertEqual([b['qty'] for b in d['bom']], ['0.25', '2'])
        self.assertEqual(BomLine.objects.filter(parent=self.fin).count(), 2)
        self.assertEqual(RoutingStep.objects.filter(item=self.fin).count(), 2)
        gone = d['bom'][0]['id']
        r = self.put(self.fin, bom=[{'id': gone, 'delete': True}])
        self.assertEqual(r.status_code, 200, r.content)
        self.assertFalse(BomLine.objects.filter(pk=gone).exists())
        self.assertTrue(BomLine.history.filter(id=gone, history_type='-').exists())

    def test_row_error_saves_nothing(self):
        r = self.put(self.fin, name='바뀜', routing=[{'seq': 10, 'process': self.p1.pk}, {'seq': 'x', 'process': self.p2.pk}])
        self.assertEqual(r.status_code, 400)
        self.assertIn('routing.1.seq', r.json()['fields'])
        self.fin.refresh_from_db()
        self.assertEqual(self.fin.name, '셀')

    def test_routing_swap_saves(self):
        """블록을 끌어 순서를 맞바꿔도 한 번에 저장된다(임시 순서로 옮긴 뒤 제자리)."""
        a = RoutingStep.objects.create(item=self.fin, seq=10, process=self.p1)
        b = RoutingStep.objects.create(item=self.fin, seq=20, process=self.p2)
        r = self.put(self.fin, routing=[{'id': a.pk, 'seq': 20, 'process': self.p1.pk},
                                        {'id': b.pk, 'seq': 10, 'process': self.p2.pk},
                                        {'seq': 30, 'process': self.p1.pk}])
        self.assertEqual(r.status_code, 200, r.content)
        a.refresh_from_db(), b.refresh_from_db()
        self.assertEqual((a.seq, b.seq), (20, 10))
        self.assertEqual(RoutingStep.objects.filter(item=self.fin).count(), 3)
        # 같은 순서 두 번은 여전히 막는다
        r = self.put(self.fin, routing=[{'id': a.pk, 'seq': 10, 'process': self.p1.pk}])
        self.assertEqual(r.status_code, 400)

    def test_routing_equipment_time_and_checks(self):
        from qms.models import ControlPlan, ControlPlanLine
        eq = Equipment.objects.create(code='EQ1', name='코터', process=self.p1)
        r = self.put(self.fin, routing=[{'seq': 10, 'process': self.p1.pk, 'equipment': eq.pk, 'std_minutes': '1.5'},
                                        {'seq': 20, 'process': self.p2.pk, 'equipment': '', 'std_minutes': ''}])
        self.assertEqual(r.status_code, 200, r.content)
        rows = r.json()['routing']
        self.assertEqual([(x['equipment'], x['std_minutes']) for x in rows], [(eq.pk, '1.5'), (None, '')])
        self.assertEqual(r.json()['equipment_options'], [{'value': eq.pk, 'label': str(eq), 'process': self.p1.pk}])
        self.assertEqual(self.put(self.fin, routing=[{'id': rows[0]['id'], 'std_minutes': 'x'}]).status_code, 400)
        plan = ControlPlan.objects.create(item=self.fin)
        ControlPlanLine.objects.create(plan=plan, process=self.p1, characteristic='두께')
        ControlPlanLine.objects.create(plan=plan, characteristic='외관')  # 공정 없는 줄은 블록에 붙지 않는다
        d = self.client.get(f'/api/core/items/{self.fin.pk}/').json()
        self.assertEqual(d['checks'], {str(self.p1.pk): [{'plan': plan.pk, 'characteristic': '두께', 'special': ''}]})

    def test_project_template_on_create(self):
        t = RoutingTemplate.objects.create(name='라인')
        RoutingTemplateStep.objects.create(template=t, seq=10, process=self.p1)
        RoutingTemplateStep.objects.create(template=t, seq=20, process=self.p2)
        cust = Partner.objects.create(name='고객', is_customer=True)
        pj = Project.objects.create(name='PJ', customer=cust, routing_template=t)
        bare = Project.objects.create(name='빈 PJ', customer=cust)
        r = self.client.post('/api/core/items/', {'code': 'N1', 'name': '팩', 'item_type': 'FIN', 'project': pj.pk}, format='json')
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual([(x['seq'], x['process']) for x in r.json()['routing']], [(10, self.p1.pk), (20, self.p2.pk)])
        r = self.client.post('/api/core/items/', {'code': 'N2', 'name': '팩', 'item_type': 'FIN', 'project': bare.pk}, format='json')
        self.assertEqual(r.json()['routing'], [])
        r = self.client.post('/api/core/items/', {'name': '자동', 'item_type': '', 'project': pj.pk,
                                                  'auto': {'rule': NumberRule.objects.get(name='제품코드').pk, 'values': ['1', 'V', 'DC']}},
                             format='json')
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(len(r.json()['routing']), 2)
        # 라우팅 추가 권한이 없으면 품목만 만든다
        u = User.objects.create_user('e', password='x', is_staff=True)
        grant(u, 'add_item', 'view_item')
        self.client.force_login(u)
        r = self.client.post('/api/core/items/', {'code': 'N3', 'name': '팩', 'item_type': 'FIN', 'project': pj.pk}, format='json')
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(RoutingStep.objects.filter(item__code='N3').count(), 0)

    def test_stale_version(self):
        old = self.client.get(f'/api/core/items/{self.fin.pk}/').json()['version']
        self.assertEqual(self.put(self.fin, name='첫째').status_code, 200)
        r = self.put(self.fin, name='둘째', version=old)
        self.assertEqual(r.status_code, 409)

    def test_permissions(self):
        u = User.objects.create_user('v', password='x', is_staff=True)
        grant(u, 'view_item')
        self.client.force_login(u)
        self.assertEqual(self.put(self.fin, name='x').status_code, 403)
        grant(u, 'change_item')
        r = self.put(self.fin, bom=[{'component': self.raw.pk, 'qty': '1'}])
        self.assertEqual(r.status_code, 403)
        self.assertEqual(BomLine.objects.count(), 0)

    def test_project(self):
        cust = Partner.objects.create(name='현대', is_customer=True)
        pj = Project.objects.create(name='NE 배터리팩', customer=cust)
        Project.objects.create(name='끝난 것', customer=cust, active=False)
        r = self.client.post('/api/core/items/', {'code': 'N1', 'name': '팩', 'item_type': 'FIN', 'project': pj.pk},
                             format='json')
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.json()['project'], pj.pk)
        self.assertEqual([o['label'] for o in r.json()['project_options']], [f'{pj.code} NE 배터리팩 (현대)'])
        n1 = Item.objects.get(code='N1')
        self.assertEqual(self.put(self.fin, project=pj.pk).status_code, 200)
        d = self.client.get(f'/api/core/items/?f_project={pj.pk}').json()
        self.assertEqual([x['code'] for x in d['results']], ['F1', 'N1'])
        self.assertEqual(d['results'][0]['project'], 'NE 배터리팩')
        self.assertEqual(self.client.get('/api/core/items/?f_project=none').json()['count'], 2)
        self.assertEqual(self.client.get('/api/core/items/?f_project=abc').json()['count'], 4)
        self.assertEqual(self.put(n1, project=None).status_code, 200)
        n1.refresh_from_db()
        self.assertIsNone(n1.project)
        r = self.put(n1, project=99999)
        self.assertEqual(r.status_code, 400)
        self.assertIn('project', r.json()['fields'])
        r = self.put(n1, project='x')
        self.assertEqual(r.status_code, 400)
        # 목록 거르기 선택지: 품번을 볼 수 있으면 된다
        u = User.objects.create_user('v', password='x', is_staff=True)
        self.client.force_login(u)
        self.assertEqual(self.client.get('/api/core/items/projects/').status_code, 403)
        grant(u, 'view_item')
        opts = self.client.get('/api/core/items/projects/').json()
        self.assertEqual(opts[0], {'value': 'none', 'label': '프로젝트 없음'})
        self.assertEqual([o['value'] for o in opts[1:]], [str(pj.pk)])

    # ---- 규칙 기반 품번 자동 번호 ----
    def rule(self, name):
        return NumberRule.objects.get(name=name)

    def options(self):
        return self.client.get('/api/core/numbering/item-options/').json()['rules']

    def auto(self, name, values, **extra):
        body = {'name': '자동', 'item_type': '', 'code': 'IGNORED', **extra,
                'auto': {'rule': self.rule(name).pk, 'values': values}}
        return self.client.post('/api/core/items/', body, format='json')

    def test_item_options(self):
        rules = self.options()
        self.assertEqual([r['name'] for r in rules], ['제품코드', '원자재', '도면 품번', '표준품'])
        self.assertEqual([o['code'] for o in rules[0]['fields'][0]['options']], ['1', '2'])
        self.assertEqual(rules[1]['fields'][2]['label'], '자재 대분류')
        self.assertEqual(rules[1]['fields'][2]['parent'], 1)
        self.assertIsNone(rules[0]['fields'][0]['parent'])
        CodeValue.objects.filter(group='customer', code='DC').update(active=False)
        self.assertNotIn('DC', [o['code'] for o in self.options()[0]['fields'][2]['options']])
        NumberRule.objects.filter(name='표준품').update(active=False)
        self.assertNotIn('표준품', [r['name'] for r in self.options()])

    def test_item_options_skip_broken_rule(self):
        NumberRule.objects.create(name='깨짐', target='ITEM', pattern='{품번:없는규칙}{일련3}', sort=99)
        NumberRule.objects.create(name='문법', target='ITEM', pattern='{일련', sort=98)
        self.assertEqual([r['name'] for r in self.options()], ['제품코드', '원자재', '도면 품번', '표준품'])

    def test_item_preview(self):
        url = f'/api/core/numbering/item-preview/?rule={self.rule("제품코드").pk}'
        self.assertEqual(self.client.get(url + '&v=1&v=V&v=DC').json(), {'number': '1VDC001', 'item_type': 'FIN'})
        self.assertEqual(self.client.get(url + '&v=3&v=V&v=DC').status_code, 400)
        doc = self.rule('관리표준').pk
        self.assertEqual(self.client.get(f'/api/core/numbering/item-preview/?rule={doc}&v=M&v=A').status_code, 400)
        self.assertEqual(self.client.get('/api/core/numbering/item-preview/?rule=abc').status_code, 400)

    def test_auto_code_recomputed_on_save(self):
        Item.objects.create(code='1VDC001', name='먼저', item_type='FIN')
        r = self.auto('제품코드', ['1', 'V', 'DC'])
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual((r.json()['code'], r.json()['item_type']), ('1VDC002', 'FIN'))

    def test_auto_raw(self):
        r = self.auto('원자재', ['3', '1', '1', '1', '1'])
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual((r.json()['code'], r.json()['item_type']), ('31111-00001', 'RAW'))

    def test_auto_drawing_part(self):
        Item.objects.create(code='1TRT038', name='모체', item_type='FIN')
        r = self.auto('도면 품번', ['1TRT038', 'AS'])
        self.assertEqual((r.status_code, r.json()['code'], r.json()['item_type']), (201, '1TRT038-AS001', 'SEMI'))
        r = self.auto('도면 품번', ['1TRT038', 'AS'], item_type='RAW')
        self.assertEqual((r.json()['code'], r.json()['item_type']), ('1TRT038-AS002', 'RAW'))
        self.assertEqual(self.auto('도면 품번', ['1TRT038', 'BM']).status_code, 400)
        ref = next(r for r in self.options() if r['name'] == '도면 품번')['fields'][0]
        self.assertIn('1TRT038', [o['code'] for o in ref['options']])

    def test_auto_std_part(self):
        Item.objects.create(code='1TRT038', name='모체', item_type='FIN')
        r = self.auto('표준품', ['3', '1TRT038'])
        self.assertEqual((r.status_code, r.json()['code'], r.json()['item_type']), (201, '3TRT038-0001', 'RAW'))

    def test_auto_inactive_rejected(self):
        CodeValue.objects.filter(group='industry', code='V').update(active=False)
        r = self.auto('제품코드', ['1', 'V', 'DC'])
        self.assertEqual(r.status_code, 400)
        self.assertIn('사용 중지', r.json()['detail'])

    def test_auto_missing_type(self):
        Item.objects.create(code='1TRT038', name='모체', item_type='FIN')
        CodeValue.objects.filter(group='design', code='AS').update(item_type='')
        r = self.auto('도면 품번', ['1TRT038', 'AS'])
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()['detail'], '구분을 고르세요.')

    def test_auto_bad_shape(self):
        rid = self.rule('제품코드').pk
        for auto in ({'rule': 'x', 'values': []}, {'rule': rid, 'values': 'abc'}, {'rule': rid, 'values': [1, 2, 3]}, 'x'):
            r = self.client.post('/api/core/items/', {'name': 'n', 'item_type': 'FIN', 'auto': auto}, format='json')
            self.assertEqual(r.status_code, 400, auto)

    def test_auto_integrity_retry_message(self):
        before = Item.objects.count()
        with mock.patch('core.api.master.next_number', return_value='R1'):
            r = self.auto('제품코드', ['1', 'V', 'DC'])
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()['detail'], '같은 번호가 방금 사용되었습니다. 다시 시도하세요.')
        self.assertEqual(Item.objects.count(), before)

    def test_auto_too_long_is_not_retry_message(self):
        with mock.patch('core.api.master.next_number', return_value='X' * 51):
            r = self.auto('제품코드', ['1', 'V', 'DC'])
        self.assertEqual(r.status_code, 400)
        self.assertIn('code', r.json()['fields'])
        self.assertNotIn('다시 시도', r.json()['detail'])

    def test_auto_integrity_error_on_save(self):
        before = Item.objects.count()
        with mock.patch('core.api.master.next_number', return_value='R1'), mock.patch.object(Item, 'validate_unique'):
            r = self.auto('제품코드', ['1', 'V', 'DC'])
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()['detail'], '같은 번호가 방금 사용되었습니다. 다시 시도하세요.')
        self.assertEqual(Item.objects.count(), before)

    def test_manual_code_unchanged(self):
        r = self.client.post('/api/core/items/', {'code': 'ABC-1', 'name': 'n', 'item_type': 'FIN'}, format='json')
        self.assertEqual(r.status_code, 201)

    def test_code_parts(self):
        a = Item.objects.create(code='1VDC001', name='가', item_type='FIN')
        b = Item.objects.create(code='ABC-1', name='나', item_type='FIN')
        rows = {r['code']: r for r in self.client.get('/api/core/items/').json()['results']}
        self.assertTrue(rows['1VDC001']['code_parts'].startswith('1 완제품 · '))
        self.assertEqual(rows['ABC-1']['code_parts'], '')
        self.assertTrue(self.client.get(f'/api/core/items/{a.pk}/').json()['code_parts'].startswith('1 완제품 · '))
        self.assertEqual(self.client.get(f'/api/core/items/{b.pk}/').json()['code_parts'], '')

    def test_numbering_requires_add_item(self):
        u = User.objects.create_user('insp', password='x', is_staff=True)
        self.client.force_login(u)
        self.assertEqual(self.client.get('/api/core/numbering/item-options/').status_code, 403)
        self.assertEqual(self.client.get('/api/core/numbering/item-preview/?rule=1').status_code, 403)

    def test_doc_ref_rule_needs_view_document(self):
        from qms.models import Document
        Document.objects.create(number='KEN-PQ-01', title='비밀 절차서')
        rule = NumberRule.objects.create(name='문서 기반', target='ITEM', pattern='{문서:관리표준}-{일련2}', sort=99)
        preview = f'/api/core/numbering/item-preview/?rule={rule.pk}&v=KEN-PQ-01'
        u = User.objects.create_user('eng', password='x', is_staff=True)
        grant(u, 'add_item')
        self.client.force_login(u)
        self.assertNotIn('문서 기반', [r['name'] for r in self.options()])
        self.assertNotIn('비밀 절차서', self.client.get('/api/core/numbering/item-options/').content.decode())
        self.assertEqual(self.client.get(preview).status_code, 400)
        r = self.client.post('/api/core/items/', {'name': 'n', 'item_type': 'FIN',
                                                  'auto': {'rule': rule.pk, 'values': ['KEN-PQ-01']}}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertFalse(Item.objects.filter(code='KEN-PQ-01-01').exists())
        u.user_permissions.add(Permission.objects.get(content_type__app_label='qms', codename='view_document'))
        u = User.objects.get(pk=u.pk)  # 권한 캐시 비우기
        self.client.force_login(u)
        self.assertIn('문서 기반', [r['name'] for r in self.options()])
        self.assertEqual(self.client.get(preview).json()['number'], 'KEN-PQ-01-01')



class NumberingApiTest(TestCase):
    """대상별 번호 고르기(드롭다운)·미리보기, 규칙 만들기 시험 번호."""

    def setUp(self):
        self.client = APIClient()
        self.client.force_login(User.objects.create_superuser('boss', password='x'))

    def options(self, target):
        r = self.client.get(f'/api/core/numbering/options/?target={target}')
        self.assertEqual(r.status_code, 200, r.content)
        return {x['name']: x for x in r.json()['rules']}

    def test_options_by_target(self):
        self.assertIn('관리표준', self.options('DOC'))
        self.assertNotIn('관리표준', self.options('ITEM'))
        doc = self.options('DOC')['관리표준']
        self.assertEqual([f['label'] for f in doc['fields']], ['관리표준 문서구분', '부서'])
        # 번호판(자리별 칸): 글자·코드·일련
        self.assertEqual([(p['kind'], p['width']) for p in doc['parts']][-1], ('serial', 2))
        self.assertEqual(self.client.get('/api/core/numbering/options/?target=X').status_code, 400)

    def test_lot_options_and_preview(self):
        rule = NumberRule.objects.create(name='분류 LOT', target='LOT', item_type='RAW', pattern='{품목분류}{날짜}{일련3}')
        got = self.options('LOT')['분류 LOT']
        self.assertEqual(got['item_type'], 'RAW')
        self.assertEqual([p['kind'] for p in got['parts']], ['code', 'date', 'serial'])
        r = self.client.get(f'/api/core/numbering/preview/?target=LOT&rule={rule.pk}&v=3')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(r.json()['number'].startswith('3') and r.json()['number'].endswith('001'))
        # 다른 대상 규칙 번호로는 미리보기 안 됨
        self.assertEqual(self.client.get(f'/api/core/numbering/preview/?target=ITEM&rule={rule.pk}&v=3').status_code, 400)

    def test_perm_by_target(self):
        u = User.objects.create_user('lotman', password='x', is_staff=True)
        grant(u, 'add_lot')
        self.client.force_login(u)
        self.assertEqual(self.client.get('/api/core/numbering/options/?target=LOT').status_code, 200)
        self.assertEqual(self.client.get('/api/core/numbering/options/?target=DOC').status_code, 403)
        self.assertEqual(self.client.get('/api/core/numbering/options/?target=ITEM').status_code, 403)

    def test_sample_for_new_pattern(self):
        url = '/api/core/numbering/sample/'
        r = self.client.get(url, {'target': 'ITEM', 'pattern': '{품목분류}{고객사}{일련3}'})
        self.assertEqual(r.status_code, 200, r.content)
        self.assertRegex(r.json()['number'], r'^[0-9][A-Z]{2}001$')
        self.assertTrue(r.json()['parts'])
        self.assertEqual([c['kind'] for c in r.json()['plate']], ['code', 'code', 'serial'])
        r = self.client.get(url, {'target': 'ITEM', 'pattern': '{없는묶음}{일련3}'})
        self.assertEqual(r.status_code, 400)
        r = self.client.get(url, {'target': 'ITEM', 'pattern': '{날짜}{일련3}'})
        self.assertEqual(r.status_code, 400)
        u = User.objects.create_user('nope', password='x', is_staff=True)
        self.client.force_login(u)
        self.assertEqual(self.client.get(url, {'target': 'ITEM', 'pattern': 'A{일련3}'}).status_code, 403)

    def test_blocks_for_builder(self):
        r = self.client.get('/api/core/numbering/blocks/')
        self.assertEqual(r.status_code, 200, r.content)
        groups = {g['name']: g for g in r.json()['groups']}
        self.assertEqual(groups['부서']['width'], 1)
        self.assertTrue(groups['부서']['values'])
        self.assertIn(('관리표준', 'DOC'), [(x['name'], x['target']) for x in r.json()['rules']])
        self.client.force_login(User.objects.create_user('nope', password='x', is_staff=True))
        self.assertEqual(self.client.get('/api/core/numbering/blocks/').status_code, 403)


class ProcessApiTest(TestCase):
    URL = '/api/core/processes/'

    def setUp(self):
        self.client = APIClient()
        self.boss = User.objects.create_superuser('boss', password='x')
        self.user = User.objects.create_user('u', password='x', is_staff=True)
        grant(self.user, 'view_process', 'add_process', 'change_process', 'delete_process')

    def put(self, rows, version=None):
        if version is None:
            version = self.client.get(self.URL).json()['version']
        return self.client.put(self.URL, {'rows': rows, 'version': version}, format='json')

    def test_add_edit(self):
        self.client.force_login(self.user)
        r = self.put([{'code': 'P1', 'name': '코팅'}, {'code': 'P2', 'name': '조립'}])
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertEqual([x['code'] for x in d['rows']], ['P1', 'P2'])
        self.assertTrue(d['editable'])
        self.assertFalse(d['can_delete'])
        old = d['version']
        self.put([{'id': d['rows'][0]['id'], 'code': 'P1', 'name': '도포'}], old)
        self.assertEqual(Process.objects.get(code='P1').name, '도포')
        self.assertEqual(self.put([{'code': 'P3', 'name': 'x'}], old).status_code, 409)
        self.assertFalse(Process.objects.filter(code='P3').exists())

    def test_delete_superuser_only(self):
        p = Process.objects.create(code='P1', name='코팅')
        self.client.force_login(self.user)
        r = self.put([{'id': p.pk, 'delete': True}, {'code': 'P9', 'name': 'x'}])
        self.assertEqual(r.status_code, 403)
        self.assertTrue(Process.objects.filter(pk=p.pk).exists())
        self.assertFalse(Process.objects.filter(code='P9').exists())
        self.client.force_login(self.boss)
        self.assertEqual(self.put([{'id': p.pk, 'delete': True}]).status_code, 200)
        self.assertFalse(Process.objects.filter(pk=p.pk).exists())

    def test_delete_used_process(self):
        p = Process.objects.create(code='P1', name='코팅')
        item = Item.objects.create(code='F', name='셀', item_type=Item.FINISHED)
        RoutingStep.objects.create(item=item, seq=1, process=p)
        self.client.force_login(self.boss)
        self.assertEqual(self.put([{'id': p.pk, 'delete': True}]).status_code, 409)
        self.assertTrue(Process.objects.filter(pk=p.pk).exists())

    def test_permissions_and_export(self):
        Process.objects.create(code='P1', name='코팅')
        nobody = User.objects.create_user('n', password='x', is_staff=True)
        self.client.force_login(nobody)
        self.assertEqual(self.client.get(self.URL).status_code, 403)
        self.assertEqual(self.client.put(self.URL, {'rows': []}, format='json').status_code, 403)
        self.client.force_login(self.boss)
        r = self.client.get(self.URL + '?export=xlsx')
        ws = load_workbook(io.BytesIO(r.content)).active
        self.assertEqual([c.value for c in ws[1]], ['공정 코드', '공정명', '공정 담당자'])


class ImportApiTest(TestCase):
    CSV = '코드,이름,구분\nA1,가,원자재\nA2,나,완제품\n'

    def setUp(self):
        self.client = APIClient()
        self.boss = User.objects.create_superuser('boss', password='x')
        self.client.force_login(self.boss)
        temp_imports(self)
        self.profile = ImportProfile.objects.create(
            name='품번', target='item', mapping={'code': '코드', 'name': '이름', 'item_type': '구분'})

    def file(self, text=None):
        return SimpleUploadedFile('i.csv', (self.CSV if text is None else text).encode())

    def post(self, commit, text=None):
        return self.client.post('/api/core/import/', {'profile': self.profile.pk, 'file': self.file(text), 'commit': commit},
                                format='multipart')

    def test_non_ascii_digit_profile_is_400(self):
        r = self.client.post('/api/core/import/', {'profile': '²', 'file': self.file(), 'commit': '0'}, format='multipart')
        self.assertEqual(r.status_code, 400)

    def test_preview_writes_nothing(self):
        r = self.post('0')
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertEqual((d['count'], d['errors'], len(d['rows'])), (2, [], 2))
        self.assertEqual(d['rows'][0], {'line': 2, 'values': {'code': 'A1', 'name': '가', 'item_type': '원자재'}})
        self.assertEqual(Item.objects.count(), 0)

    def test_commit_writes_rows(self):
        self.assertEqual(self.post('1').json(), {'count': 2, 'errors': []})
        self.assertEqual(sorted(Item.objects.values_list('code', 'name', 'item_type')),
                         [('A1', '가', Item.RAW), ('A2', '나', Item.FINISHED)])

    def test_error_rolls_back(self):
        d = self.post('1', '코드,이름,구분\nA1,가,원자재\nA2,나,없는구분\n').json()
        self.assertTrue(d['errors'][0].startswith('3행:'))
        self.assertEqual(Item.objects.count(), 0)

    def test_permission(self):
        u = User.objects.create_user('u', password='x', is_staff=True)
        grant(u, 'add_item')
        self.client.force_login(u)
        self.assertEqual(self.post('1').status_code, 403)

    def test_bad_input(self):
        self.assertEqual(self.post('2').status_code, 400)
        r = self.client.post('/api/core/import/', {'commit': '0'}, format='multipart')
        self.assertEqual(r.status_code, 400)

    def test_profiles(self):
        d = self.client.get('/api/core/import/profiles/').json()
        self.assertEqual(d[0]['target'], 'item')


class RoutingTemplateApiTest(TestCase):
    """공정 템플릿: 자주 쓰는 공정 순서를 이름 붙여 두고 품목 라우팅에 불러 쓴다."""

    def setUp(self):
        self.p1 = Process.objects.create(code='P10', name='코팅')
        self.p2 = Process.objects.create(code='P20', name='조립')
        self.boss = User.objects.create_superuser('boss', password='x')
        self.eng = User.objects.create_user('eng', password='x', is_staff=True)
        grant(self.eng, 'view_item', 'add_routingtemplate', 'change_routingtemplate')
        self.viewer = User.objects.create_user('viewer', password='x', is_staff=True)
        grant(self.viewer, 'view_item')

    def c(self, user):
        c = APIClient()
        c.force_login(user)
        return c

    def test_save_list_overwrite_delete(self):
        url = '/api/core/routing-templates/'
        body = {'name': '코팅 라인', 'steps': [{'seq': 20, 'process': self.p2.pk}, {'seq': 10, 'process': self.p1.pk}]}
        self.assertEqual(self.c(self.eng).post(url, body, format='json').status_code, 201)
        d = self.c(self.viewer).get(url).json()
        self.assertEqual(len(d), 1)
        self.assertEqual(d[0]['name'], '코팅 라인')
        self.assertEqual([(s['seq'], s['process']) for s in d[0]['steps']], [(10, self.p1.pk), (20, self.p2.pk)])
        self.assertIn('코팅', d[0]['steps'][0]['label'])
        # 같은 이름이면 덮어쓴다
        body['steps'] = [{'seq': 10, 'process': self.p2.pk}]
        self.assertEqual(self.c(self.eng).post(url, body, format='json').status_code, 200)
        d = self.c(self.viewer).get(url).json()
        self.assertEqual([(s['seq'], s['process']) for s in d[0]['steps']], [(10, self.p2.pk)])
        # 삭제는 시스템 관리자만
        tid = d[0]['id']
        self.assertEqual(self.c(self.eng).delete(f'{url}{tid}/').status_code, 403)
        self.assertEqual(self.c(self.boss).delete(f'{url}{tid}/').status_code, 204)
        self.assertEqual(self.c(self.viewer).get(url).json(), [])

    def test_validation_and_permission(self):
        url = '/api/core/routing-templates/'
        ok = {'name': '조립', 'steps': [{'seq': 10, 'process': self.p1.pk}]}
        self.assertEqual(self.c(self.viewer).post(url, ok, format='json').status_code, 403)
        for bad in ({'name': '', 'steps': ok['steps']}, {'name': 'x', 'steps': []},
                    {'name': 'x', 'steps': [{'seq': 10, 'process': 999}]},
                    {'name': 'x', 'steps': [{'seq': 10, 'process': self.p1.pk}, {'seq': 10, 'process': self.p2.pk}]},
                    {'name': 'x', 'steps': [{'seq': 0, 'process': self.p1.pk}]}, {'name': 'x', 'steps': 'a'}):
            r = self.c(self.eng).post(url, bad, format='json')
            self.assertEqual(r.status_code, 400, bad)
