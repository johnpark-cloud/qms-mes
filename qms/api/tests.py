import datetime
from decimal import Decimal
from io import BytesIO
from dataclasses import replace
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth.models import Group, Permission, User
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase
from django.utils import timezone
from openpyxl import load_workbook
from rest_framework.test import APIClient

from core.export import XLSX
from core.models import BomLine, EditRequest, Hold, Item, Lot, LotLink, Nonconformance, Partner, Process, Project, RoutingStep, WorkOrder
from qms.models import (AuditFinding, Capa, ChangeRequest, Characteristic, CustomerClaim, CustomerRule, Gauge, Inspection, InspectionSpec,
                        InternalAudit, Measurement, PpapSubmission, Scar)
from qms.overview import sections
from qms.rules import RECEIVE_MSG, new_spec_revision, submit_inspection
from qms.widgets import WIDGETS, layout_for


class OverviewApiTest(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.qe = User.objects.create_user('qe', password='x', is_staff=True)
        self.qe.groups.add(Group.objects.get(name='품질엔지니어'))
        self.insp = User.objects.create_user('insp', password='x', is_staff=True)
        self.insp.groups.add(Group.objects.get(name='검사원'))
        item = Item.objects.create(code='P1', name='부품', item_type=Item.RAW)
        lot = Lot.objects.create(number='L-1', item=item, supplier='가협력')
        WorkOrder.objects.create(number='WO-1', item=item, planned_qty=10, status=WorkOrder.RUNNING, due_date=timezone.localdate())
        Nonconformance.objects.create(lot=lot, description='찍힘')  # 보류도 함께 생긴다
        Capa.objects.create(title='재발 방지', source='OTHER', action='x', owner=self.qe, due_date=timezone.localdate())

    def test_same_numbers_as_page(self):
        self.client.force_login(self.qe)
        api = self.client.get('/api/qms/overview/').json()
        page = sections(self.qe)
        self.assertTrue(any(c['title'] == '진행 중 CAPA' for _, cards in page for c in cards))
        self.assertEqual([(s['name'], [(c['title'], c['value']) for c in s['cards']]) for s in api['sections']],
                         [(name, [(c['title'], c['value']) for c in cards]) for name, cards in page])

    def test_inspector_has_no_capa_card(self):
        self.client.force_login(self.insp)
        titles = [c['title'] for s in self.client.get('/api/qms/overview/').json()['sections'] for c in s['cards']]
        self.assertIn('열린 부적합', titles)
        self.assertNotIn('진행 중 CAPA', titles)

    def test_anonymous_forbidden(self):
        self.assertEqual(self.client.get('/api/qms/overview/').status_code, 403)


class TodoApiTest(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.qe = User.objects.create_user('qe', password='x', is_staff=True)
        self.qe.groups.add(Group.objects.get(name='품질엔지니어'))
        self.insp = User.objects.create_user('insp', password='x', is_staff=True)
        self.insp.groups.add(Group.objects.get(name='검사원'))
        self.boss = User.objects.create_superuser('boss', password='x')
        item = Item.objects.create(code='P1', name='부품', item_type=Item.RAW)
        lot = Lot.objects.create(number='L-1', item=item, supplier='가협력')
        Nonconformance.objects.create(lot=lot, description='찍힘')  # 보류도 함께 생긴다
        Capa.objects.create(title='재발 방지', source='OTHER', action='x', owner=self.qe, due_date=timezone.localdate())
        today = timezone.localdate()
        Scar.objects.create(number='S-1', supplier='가협력', lot=lot, request='x', response_due=today - datetime.timedelta(days=1))
        Gauge.objects.create(number='G-1', name='마이크로미터', last_calibrated=today - datetime.timedelta(days=400))
        audit = InternalAudit.objects.create(name='공정심사', planned_date=today, auditor='김')
        AuditFinding.objects.create(audit=audit, grade='MAJOR', description='x')

    def test_widgets_match_layout(self):
        self.client.force_login(self.qe)
        data = self.client.get('/api/qms/todo/').json()
        self.assertEqual([w['key'] for w in data['widgets']], [w['key'] for w in layout_for(self.qe)])
        held = next(w for w in data['widgets'] if w['key'] == 'held_lots')
        self.assertEqual(held['data']['value'], Hold.objects.filter(released_at__isnull=True).values('lot').distinct().count())

    def test_inspector_no_kpi_widgets(self):
        self.client.force_login(self.insp)
        keys = [w['key'] for w in self.client.get('/api/qms/todo/').json()['available']]
        self.assertNotIn('kpi_ppm', keys)

    def test_broken_widget_isolated(self):
        with (mock.patch.dict(WIDGETS, {'leave': replace(WIDGETS['leave'], context=lambda *a: 1 / 0)}),
              self.assertLogs('qms', 'ERROR') as logs):
            self.client.force_login(self.qe)
            r = self.client.get('/api/qms/todo/')
        self.assertIn('위젯 불러오기 실패: leave', logs.output[0])
        self.assertEqual(r.status_code, 200)
        leave = next(w for w in r.json()['widgets'] if w['key'] == 'leave')
        self.assertTrue(leave['error'])
        self.assertIsNone(leave['data'])

    def test_save_layout_rejects_forbidden_widget(self):
        self.client.force_login(self.insp)
        r = self.client.post('/api/qms/dashboard/', [{'key': 'kpi_ppm', 'size': 'normal'}], format='json')
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json(), {'detail': '저장할 수 없는 위젯 배치입니다.'})

    def test_save_layout_roundtrip(self):
        self.client.force_login(self.qe)
        items = [{'key': 'gauges', 'size': 'wide', 'x': 0, 'y': 0}, {'key': 'held_lots', 'size': 'normal', 'x': 3, 'y': 0}]
        r = self.client.post('/api/qms/dashboard/', items, format='json')
        self.assertEqual((r.status_code, r.json()), (200, {'ok': True}))
        got = self.client.get('/api/qms/todo/').json()['widgets']
        self.assertEqual([(w['key'], w['size'], w['x'], w['y']) for w in got], [('gauges', 'wide', 0, 0), ('held_lots', 'normal', 3, 0)])
        self.assertEqual(self.client.post('/api/qms/dashboard/', [], format='json').status_code, 200)  # 빈 배열: 기본 배치로
        self.assertEqual([w['key'] for w in self.client.get('/api/qms/todo/').json()['widgets']], [w['key'] for w in layout_for(self.qe)])

    def test_save_layout_rejects_bad_shapes(self):
        self.client.force_login(self.qe)
        for body in ({'key': 'leave'}, [{'key': 'leave', 'size': 'huge'}], [{'key': 'leave', 'size': 'normal', 'x': 9}],
                     [{'key': 'leave', 'size': 'normal'}, {'key': 'leave', 'size': 'wide'}]):
            self.assertEqual(self.client.post('/api/qms/dashboard/', body, format='json').status_code, 400, body)

    def test_anonymous_forbidden(self):
        self.assertEqual(self.client.get('/api/qms/todo/').status_code, 403)
        self.assertEqual(self.client.post('/api/qms/dashboard/', [], format='json').status_code, 403)

    def test_every_allowed_widget_serializes(self):
        char = SimpleNamespace(pk=1, name='두께', spec=SimpleNamespace(item=SimpleNamespace(code='P-1')))
        alarm = {'char': char, 'lot': 'LOT-X', 'alarms': ['규칙1']}
        with mock.patch('qms.due.recent_spc_alarms', return_value=[alarm]):
            self._every_widget()

    def _every_widget(self):
        for user in (self.qe, self.boss):
            self.client.force_login(user)
            keys = [w['key'] for w in self.client.get('/api/qms/todo/').json()['available']]
            for size, chunks in (('normal', [keys]), ('wide', [keys[:8], keys[8:]])):  # 넓게(2x2)는 한 화면에 최대 10개
                for part in chunks:
                    r = self.client.post('/api/qms/dashboard/', [{'key': k, 'size': size} for k in part], format='json')
                    self.assertEqual(r.status_code, 200)
                    r = self.client.get('/api/qms/todo/')
                    self.assertEqual(r.status_code, 200)
                    got = r.json()['widgets']
                    self.assertEqual(sorted(w['key'] for w in got), sorted(part), (user.username, size))
                    self.assertEqual([w['key'] for w in got if w['error']], [], (user.username, size))

    def test_dedicated_widget_data(self):
        self.client.force_login(self.qe)
        self.client.post('/api/qms/dashboard/', [{'key': 'todo_lists', 'size': 'wide'}, {'key': 'audits', 'size': 'wide'}], format='json')
        from qms.models import Qualification
        q = Qualification.objects.create(user=self.qe, inspection_type=InspectionSpec.INCOMING, valid_until=timezone.localdate(), basis='교육')
        data = {w['key']: w['data'] for w in self.client.get('/api/qms/todo/').json()['widgets']}
        self.assertEqual(data['todo_lists']['qualifications'],
                         [{'label': f'{self.qe} 수입검사', 'href': f'/app/r/qms/qualification/{q.pk}',
                           'valid_until': str(q.valid_until), 'overdue': False}])
        self.assertEqual(data['todo_lists']['scars'][0]['label'], 'S-1')
        self.assertTrue(data['todo_lists']['scars'][0]['overdue'])
        self.assertEqual(data['todo_lists']['gauges'][0]['label'], 'G-1 마이크로미터')
        self.assertEqual(data['audits']['audits'][0]['label'], '공정심사')
        self.assertEqual(len(data['audits']['findings']), 1)

    def test_todo_lists_wide_rows(self):
        now, item = timezone.now(), Item.objects.get(code='P1')
        lot = Lot.objects.get(number='L-1')
        nc = Nonconformance.objects.get()
        Nonconformance.objects.filter(pk=nc.pk).update(approved_at=now, customer_notify=True)  # 승인 후 미발송 + 고객 통보 대기
        claim = CustomerClaim.objects.create(number='CL-1', customer='A사', lot=lot, description='x', received_at=now - datetime.timedelta(days=10))
        er = EditRequest.objects.create(kind='EDIT', content_type=ContentType.objects.get_for_model(Nonconformance), object_id=nc.pk,
                                        object_repr='a', reason='r', requested_by=self.qe)
        EditRequest.objects.create(kind='EDIT', content_type=er.content_type, object_id=nc.pk, object_repr='b', reason='r',
                                   requested_by=self.boss, status=EditRequest.REJECTED, decided_at=now, reject_reason='안 됨')
        cr = ChangeRequest.objects.create(number='4M-1', item=item, category='MAN', description='x', customer_notice=False)
        fa = ChangeRequest.objects.create(number='4M-2', item=item, category='MAN', description='x', customer_notice=False)
        ChangeRequest.objects.filter(pk=fa.pk).update(approved_at=now - datetime.timedelta(hours=1))  # 승인됐고 초품 합격 전
        ppap = PpapSubmission.objects.create(item=item, customer='A사', reason='신규', due_date=timezone.localdate() - datetime.timedelta(days=1))
        self.client.force_login(self.boss)
        self.client.post('/api/qms/dashboard/', [{'key': 'todo_lists', 'size': 'wide'}], format='json')
        w = self.client.get('/api/qms/todo/').json()['widgets'][0]
        self.assertFalse(w['error'])
        t = w['data']
        self.assertEqual((t['claims'][0]['label'], t['claims'][0]['lot'], t['claims'][0]['overdue'], t['claims'][0]['due_label']),
                         (str(claim), str(lot), True, '봉쇄'))
        self.assertEqual(t['claims'][0]['href'], f'/app/r/qms/customerclaim/{claim.pk}')  # 새 기록 화면
        self.assertEqual(t['nc_mail_pending'][0]['href'], f'/app/nc-mail/{nc.pk}')
        self.assertEqual(t['nc_notify_pending'][0]['label'], str(nc))
        self.assertEqual((t['edit_requests'][0]['requested_by'], t['edit_requests'][0]['href']), ('qe', f'/app/requests/{er.pk}'))
        self.assertEqual(t['my_rejected'], [{'label': str(EditRequest.objects.get(status='REJECTED')), 'reject_reason': '안 됨'}])
        self.assertEqual(t['first_articles'][0]['label'], str(fa))
        self.assertEqual((t['ppaps'][0]['label'], t['ppaps'][0]['overdue']), (str(ppap), True))
        self.assertEqual(sorted((a['kind'], a['label']) for a in t['approvals']), sorted([('4M 변경', str(cr)), ('PSW', str(ppap))]))


class SpecApiTest(TestCase):
    def setUp(self):
        def mk(name, group, pw='x'):
            u = User.objects.create_user(name, password=pw, is_staff=True)
            u.groups.add(Group.objects.get(name=group))
            return u
        self.eng, self.lead, self.insp = mk('eng', '품질엔지니어'), mk('lead', '품질팀장', 'pw-lead-123'), mk('insp', '검사원')
        self.item = Item.objects.create(code='R1', name='양극재', item_type=Item.RAW)
        self.spec = InspectionSpec.objects.create(item=self.item, inspection_type='INCOMING')
        for n in ('두께', '폭'):
            Characteristic.objects.create(spec=self.spec, name=n)
        self.spec.approved_by, self.spec.approved_at = self.lead, timezone.now()
        self.spec.save()
        item2 = Item.objects.create(code='R2', name='음극재', item_type=Item.RAW)
        InspectionSpec.objects.create(item=item2, inspection_type='INCOMING')

    def c(self, user):
        c = APIClient()
        c.force_login(user)
        return c

    def new_draft(self):
        return new_spec_revision(self.spec)

    def test_list_tabs_and_current(self):
        r = self.c(self.eng).get('/api/qms/specs/?tab=current')
        self.assertEqual([x['id'] for x in r.json()['results']], [self.spec.pk])
        self.assertEqual(self.c(self.eng).get('/api/qms/specs/?tab=draft').json()['count'], 1)

    def test_list_latest_hides_old_revisions(self):
        # 목록 기본은 품목·구분마다 한 줄: 최신 승인본(새 개정 초안은 표시만), 승인본이 없으면 초안
        draft = self.new_draft()
        r = self.c(self.eng).get('/api/qms/specs/?tab=latest').json()
        self.assertEqual([(x['item_code'], x['revision'], x['draft_id']) for x in r['results']], [('R1', 1, draft.pk), ('R2', 1, None)])
        d = self.c(self.eng).get(f'/api/qms/specs/{draft.pk}/').json()
        self.assertEqual([(v['revision'], v['status'], v['is_current']) for v in d['revisions']], [(2, '초안', False), (1, '승인됨', True)])

    def test_list_project_filter(self):
        pj = Project.objects.create(name='NE', customer=Partner.objects.create(name='현대', is_customer=True))
        Item.objects.filter(pk=self.item.pk).update(project=pj)
        r = self.c(self.eng).get(f'/api/qms/specs/?f_project={pj.pk}').json()
        self.assertEqual([x['id'] for x in r['results']], [self.spec.pk])
        self.assertEqual(r['results'][0]['project'], 'NE')
        self.assertEqual(self.c(self.eng).get('/api/qms/specs/?f_project=none').json()['count'], 1)

    def test_list_export_xlsx(self):
        r = self.c(self.eng).get('/api/qms/specs/?tab=all&export=xlsx')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r['Content-Type'], XLSX)
        ws = load_workbook(BytesIO(r.content)).active
        self.assertEqual(ws['A1'].value, '품번')
        self.assertEqual(ws.max_row, 3)

    def test_create_conflict_points_to_existing(self):
        r = self.c(self.eng).post('/api/qms/specs/', {'item': self.item.pk, 'inspection_type': 'INCOMING'}, format='json')
        self.assertEqual((r.status_code, r.json()['existing']), (409, self.spec.pk))

    def test_put_on_approved_rejected(self):  # 스펙 9장
        c = self.spec.characteristics.first()
        body = {'characteristics': [{'id': c.pk, 'name': '바꿈', 'lsl': '1', 'usl': '2'}], 'version': None}
        r = self.c(self.eng).put(f'/api/qms/specs/{self.spec.pk}/', body, format='json')
        self.assertEqual(r.status_code, 409)
        self.assertEqual(Characteristic.objects.get(pk=c.pk).name, c.name)

    def test_edit_request_on_spec(self):  # 승인·잠긴 검사기준의 「수정 요청」은 새 화면 창에서 요청 API로 간다
        r = self.c(self.eng).post(f'/api/records/qms.inspectionspec/{self.spec.pk}/request/',
                                  {'kind': 'EDIT', 'reason': '오타', 'password': 'x'}, format='json')
        self.assertEqual(r.status_code, 201, r.content)

    def test_put_field_errors_by_row(self):
        draft = self.new_draft()
        body = {'characteristics': [{'id': None, 'name': '가', 'lsl': 'abc'}], 'version': None}
        r = self.c(self.eng).put(f'/api/qms/specs/{draft.pk}/', body, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('characteristics.0.lsl', r.json()['fields'])

    def test_put_stale_409(self):
        draft = self.new_draft()
        old = self.c(self.eng).get(f'/api/qms/specs/{draft.pk}/').json()['version']
        self.c(self.lead).put(f'/api/qms/specs/{draft.pk}/', {'note': 'a', 'characteristics': [], 'version': old}, format='json')
        r = self.c(self.eng).put(f'/api/qms/specs/{draft.pk}/', {'note': 'b', 'characteristics': [], 'version': old}, format='json')
        self.assertEqual((r.status_code, r.json()['detail']), (409, '다른 사람이 먼저 고쳤습니다. 다시 불러오세요.'))

    def test_inspector_cannot_edit(self):
        draft = self.new_draft()
        r = self.c(self.insp).put(f'/api/qms/specs/{draft.pk}/', {'characteristics': [], 'version': None}, format='json')
        self.assertEqual(r.status_code, 403)

    def test_new_revision_then_approve_with_log(self):
        r = self.c(self.eng).post(f'/api/qms/specs/{self.spec.pk}/new-revision/')
        new_id = r.json()['id']
        self.assertEqual(InspectionSpec.objects.get(pk=new_id).revision, 2)
        self.assertEqual(self.c(self.eng).post(f'/api/qms/specs/{new_id}/approve/', {'password': 'x'}, format='json').status_code, 403)
        r = self.c(self.lead).post(f'/api/qms/specs/{new_id}/approve/',
                                   {'password': 'pw-lead-123', 'log': {'changes': '두께 상한 변경', 'reason': '고객 요청'}}, format='json')
        self.assertEqual(r.json()['status'], '승인됨')
        logs = self.c(self.eng).get(f'/api/qms/specs/{new_id}/revision-log/').json()['results']
        self.assertEqual([(l['label'], l['status']) for l in logs][-1], ('Rev.2', 'CONFIRMED'))

    def test_approve_stale_version_409(self):
        draft = self.new_draft()
        v = self.c(self.eng).get(f'/api/qms/specs/{draft.pk}/').json()['version']
        Characteristic.objects.create(spec=draft, name='새').save()
        r = self.c(self.lead).post(f'/api/qms/specs/{draft.pk}/approve/', {'password': 'pw-lead-123', 'version': v}, format='json')
        self.assertEqual((r.status_code, r.json()['detail']), (409, '다른 사람이 먼저 고쳤습니다. 다시 불러오세요.'))
        draft.refresh_from_db()
        self.assertIsNone(draft.approved_at)

    def test_crafted_bodies_400_not_500(self):
        draft = self.new_draft()
        for url in (f'/api/qms/specs/{draft.pk}/approve/', f'/api/qms/specs/{draft.pk}/revision-log/'):
            r = self.c(self.lead).post(url, [1], format='json')
            self.assertEqual((r.status_code, r.json()['detail']), (400, '요청 형식이 잘못되었습니다.'), url)
        r = self.c(self.eng).post(f'/api/qms/specs/{draft.pk}/revision-log/', {'changes': 1, 'reason': {}}, format='json')
        self.assertEqual(r.status_code, 400)

    def test_huge_page_is_ok(self):
        self.assertEqual(self.c(self.eng).get('/api/qms/specs/?page=' + '9' * 30).status_code, 200)

    def test_spec_404_is_korean(self):
        r = self.c(self.eng).get('/api/qms/specs/99999/')
        self.assertEqual((r.status_code, r.json()['detail']), (404, '찾을 수 없습니다.'))

    def test_create_picks_type_by_item_type(self):
        # 검사 구분을 비우면 품목 구분으로 정한다: 원자재(부품)=수입, 반제품=공정, 완제품=출하
        semi = Item.objects.create(code='S1', name='브래킷', item_type=Item.SEMI)
        fin = Item.objects.create(code='F1', name='도어', item_type=Item.FINISHED)
        for item, want in ((semi, 'PROCESS'), (fin, 'OUTGOING')):
            r = self.c(self.eng).post('/api/qms/specs/', {'item': item.pk}, format='json')
            self.assertEqual((r.status_code, r.json()['inspection_type']), (201, want))
        r = self.c(self.eng).post('/api/qms/specs/', {'item': self.item.pk}, format='json')
        self.assertEqual((r.status_code, r.json()['existing']), (409, self.spec.pk))  # 원자재 → 수입(이미 있음)

    def test_create_race_returns_409(self):
        # 확인 단계는 "없다"고 보고, 만들 때 uniq_spec_rev에 걸리는 경쟁 상황
        calls = []
        real = InspectionSpec.objects.filter

        def racing(*a, **kw):
            calls.append(1)
            return real(*a, **kw) if len(calls) > 1 else InspectionSpec.objects.none()
        with mock.patch.object(InspectionSpec.objects, 'filter', side_effect=racing):
            r = self.c(self.eng).post('/api/qms/specs/', {'item': self.item.pk, 'inspection_type': 'INCOMING'}, format='json')
        self.assertEqual((r.status_code, r.json()['existing']), (409, self.spec.pk))

    def test_document_xlsx_endpoint(self):
        r = self.c(self.insp).get(f'/api/qms/specs/{self.spec.pk}/document/?export=xlsx')
        self.assertEqual((r.status_code, r['Content-Type']), (200, XLSX))

    def test_detail_fields_and_revision_log_post(self):
        d = self.c(self.eng).get(f'/api/qms/specs/{self.spec.pk}/').json()
        self.assertEqual((d['status'], d['editable'], d['can_approve'], d['can_delete_rows']), ('승인됨', False, False, False))
        draft = self.new_draft()
        r = self.c(self.eng).post(f'/api/qms/specs/{draft.pk}/revision-log/', {'label': 'X', 'changes': '가', 'reason': '나'}, format='json')
        self.assertEqual((r.status_code, r.json()['label'], r.json()['status']), (201, 'Rev.2', 'PENDING'))
        r = self.c(self.insp).post(f'/api/qms/specs/{draft.pk}/revision-log/', {'changes': '가', 'reason': '나'}, format='json')
        self.assertEqual(r.status_code, 403)

    def test_malformed_bodies_are_400(self):
        draft = self.new_draft()
        url = f'/api/qms/specs/{draft.pk}/'
        for body in ('x', [1], {'characteristics': 'x'}, {'characteristics': {'a': 1}}, {'characteristics': [1]}):
            r = self.c(self.eng).put(url, body, format='json')
            self.assertEqual(r.status_code, 400, body)
        self.assertIn('characteristics', self.c(self.eng).put(url, {'characteristics': 'x'}, format='json').json()['fields'])
        for body in ('x', [1], {'item': self.item.pk, 'inspection_type': ['a']}, {'item': self.item.pk, 'inspection_type': {'a': 1}}):
            self.assertEqual(self.c(self.eng).post('/api/qms/specs/', body, format='json').status_code, 400, body)
        new_id = self.c(self.eng).post(f'/api/qms/specs/{self.spec.pk}/new-revision/').json()['id']
        ap = f'/api/qms/specs/{new_id}/approve/'
        for log in ('x', ['a'], {'changes': '가'}, {'reason': '나'}):
            r = self.c(self.lead).post(ap, {'password': 'pw-lead-123', 'log': log}, format='json')
            self.assertEqual(r.status_code, 400, log)
        self.assertIsNone(InspectionSpec.objects.get(pk=new_id).approved_at)

    def test_no_perm_staff_and_anonymous(self):
        nobody = User.objects.create_user('nobody', password='x', is_staff=True)
        c, pk = self.c(nobody), self.spec.pk
        for path in ('/api/qms/specs/', f'/api/qms/specs/{pk}/', f'/api/qms/specs/{pk}/revision-log/', f'/api/qms/specs/{pk}/document/'):
            self.assertEqual(c.get(path).status_code, 403, path)
        self.assertEqual(APIClient().get('/api/qms/specs/').status_code, 403)

    def test_new_revision_from_old_revision_uses_latest_approved(self):
        r2 = self.new_draft()
        r2.characteristics.filter(name='두께').update(name='두께B')
        r2.approved_by, r2.approved_at = self.lead, timezone.now()
        r2.save()
        new_id = self.c(self.eng).post(f'/api/qms/specs/{self.spec.pk}/new-revision/').json()['id']
        new = InspectionSpec.objects.get(pk=new_id)
        self.assertEqual(new.revision, 3)
        self.assertEqual(sorted(new.characteristics.values_list('name', flat=True)), ['두께B', '폭'])

    def test_special_options_shape(self):
        d = self.c(self.eng).get(f'/api/qms/specs/{self.spec.pk}/').json()
        self.assertEqual(d['special_options'][0], {'value': '', 'label': '없음'})


class InspectApiTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('insp', password='x', is_staff=True)
        self.user.groups.add(Group.objects.get(name='검사원'))
        self.lead = User.objects.create_user('lead', password='x', is_staff=True)
        self.item = Item.objects.create(code='D-1', name='강판', item_type=Item.RAW)
        self.spec = InspectionSpec.objects.create(item=self.item, inspection_type=InspectionSpec.INCOMING, sampling='n=5')
        self.thk = Characteristic.objects.create(spec=self.spec, name='두께', lsl=Decimal('9.9'), usl=Decimal('10.1'), unit='mm')
        self.look = Characteristic.objects.create(spec=self.spec, name='외관')
        self.spec.approved_by, self.spec.approved_at = self.lead, timezone.now()
        self.spec.save()
        self.gauge = Gauge.objects.create(number='G-01', name='마이크로미터', last_calibrated=timezone.localdate())
        self.q1 = Lot.objects.create(number='Q-1', item=self.item, supplier='성일철강', qty=Decimal('50'))
        self.q2 = Lot.objects.create(number='Q-2', item=self.item, supplier='성일철강', qty=Decimal('20'))
        submit_inspection(self.q2, self.spec, self.user, self.gauge, {self.thk.pk: '10.0', self.look.pk: 'OK'})
        self.only_inspect = User.objects.create_user('only', password='x', is_staff=True)
        self.only_inspect.user_permissions.add(Permission.objects.get(codename='add_inspection', content_type__app_label='qms'))

    def c(self, user=None):
        c = APIClient()
        c.force_login(user or self.user)
        return c

    def submit(self, lot=None, values=None, **kw):
        body = {'lot': getattr(lot, 'pk', lot) if lot is not None else self.q1.pk, 'spec': self.spec.pk, 'gauge': self.gauge.pk,
                'values': values if values is not None else {str(self.thk.pk): '10.0', str(self.look.pk): 'OK'},
                'defect_type': '', 'defect_qty': None, **kw}
        return self.c().post('/api/qms/inspect/submit/', body, format='json')

    def counts(self):
        return Inspection.objects.count(), Measurement.objects.count()

    def test_guide_counts_and_lots_without_spec(self):
        # 기준 없는 원자재 LOT은 대기에 안 뜬다 → 안내가 그 LOT과 품목을 알려 준다
        bare = Item.objects.create(code='D-2', name='볼트', item_type=Item.RAW)
        Lot.objects.create(number='N-1', item=bare, qty=1)
        InspectionSpec.objects.create(item=bare, inspection_type=InspectionSpec.INCOMING)  # 승인 전 초안
        r = self.c().get('/api/qms/inspect/guide/').json()['tabs']
        self.assertEqual(r['INCOMING']['waiting'], 1)
        self.assertEqual(r['INCOMING']['spec_items'], 1)
        self.assertEqual(r['INCOMING']['draft_specs'], 1)
        self.assertEqual(r['INCOMING']['no_spec_lots'], 1)
        self.assertEqual(r['INCOMING']['no_spec_items'], [{'id': bare.pk, 'code': 'D-2', 'name': '볼트'}])
        self.assertEqual((r['PROCESS']['waiting'], r['PROCESS']['no_spec_lots']), (0, 0))  # 작업지시 LOT만 공정검사 대상
        self.assertEqual(r['OUTGOING']['no_spec_lots'], 0)  # 완제품 LOT만 출하검사 대상
        self.assertEqual(self.c(self.lead).get('/api/qms/inspect/guide/').status_code, 403)

    def test_inspection_type_follows_item_type(self):
        # 걸리는 검사는 품목 구분으로 정한다(작업지시 유무가 아니다): 반제품 LOT은 작업지시가 없어도 공정검사,
        # 완제품 LOT은 출하검사만. 그 밖의 구분은 그 품목에 기준서가 있을 때만 붙는다.
        semi = Item.objects.create(code='S-1', name='브래킷', item_type=Item.SEMI)
        fin = Item.objects.create(code='F-1', name='도어', item_type=Item.FINISHED)
        ps = InspectionSpec.objects.create(item=semi, inspection_type=InspectionSpec.PROCESS, approved_at=timezone.now())
        Lot.objects.create(number='S-L1', item=semi, qty=3)
        Lot.objects.create(number='F-L1', item=fin, qty=2)
        g = self.c().get('/api/qms/inspect/guide/').json()['tabs']
        self.assertEqual((g['INCOMING']['waiting'], g['INCOMING']['no_spec_lots']), (1, 0))  # Q-1만. 반제품·완제품 LOT은 수입검사 대상 아님
        self.assertEqual((g['PROCESS']['waiting'], g['OUTGOING']['no_spec_lots']), (1, 1))
        q = self.c().get('/api/qms/inspect/queue/?tab=PROCESS').json()
        self.assertEqual([(x['number'], x['spec_id']) for x in q['results']], [('S-L1', ps.pk)])
        rows = {x['number']: [c['type'] for c in x['checks']] for x in self.c().get('/api/qms/inspect/stock/').json()['rows']}
        self.assertEqual((rows['S-L1'], rows['F-L1'], rows['Q-1']), (['PROCESS'], ['OUTGOING'], ['INCOMING']))
        InspectionSpec.objects.create(item=fin, inspection_type=InspectionSpec.INCOMING)  # 상품처럼 사 온 완제품이면 수입 기준서를 따로 만든다
        rows = {x['number']: [c['type'] for c in x['checks']] for x in self.c().get('/api/qms/inspect/stock/').json()['rows']}
        self.assertEqual(rows['F-L1'], ['INCOMING', 'OUTGOING'])

    def test_stock_lots_with_inspection_stage(self):
        # 재고 LOT마다 걸리는 검사와 단계: 대기(기준 승인·검사 없음)·완료·기준 없음, 다 쓴 LOT은 빠진다
        bare = Item.objects.create(code='D-2', name='볼트', item_type=Item.RAW)
        Lot.objects.create(number='N-1', item=bare, qty=1)
        used = Lot.objects.create(number='Q-3', item=self.item, qty=5)
        LotLink.objects.create(parent=used, child=Lot.objects.create(number='N-2', item=bare, qty=5), qty=5)
        r = self.c().get('/api/qms/inspect/stock/').json()['rows']
        by = {x['number']: x for x in r}
        self.assertNotIn('Q-3', by)  # 잔량 0
        self.assertEqual(by['Q-1']['checks'], [{'type': 'INCOMING', 'type_display': '수입검사', 'state': 'wait', 'spec_id': self.spec.pk}])
        self.assertEqual((by['Q-1']['next'], by['Q-1']['todo'], by['Q-1']['on_hand']), ('수입검사 대기', True, '50'))
        self.assertEqual((by['Q-2']['checks'][0]['state'], by['Q-2']['next'], by['Q-2']['todo']), ('done', '검사 완료', False))
        self.assertEqual((by['N-1']['checks'][0]['state'], by['N-1']['next'], by['N-1']['todo']), ('nospec', '검사기준 없음', True))
        self.assertEqual(r[0]['number'], 'Q-1')  # 할 일(대기)이 먼저
        self.assertEqual(self.c(self.lead).get('/api/qms/inspect/stock/').status_code, 403)

    def test_stock_lots_by_process_and_held_apart(self):
        # 공정별로 나누고(마지막 작업 실적 공정 → 작업지시 공정 → 입고), 보류 LOT은 본 목록에서 빼서 사유와 함께 따로 준다
        from core.models import WorkResult
        press, weld = Process.objects.create(code='P-10', name='프레스'), Process.objects.create(code='P-20', name='용접')
        semi = Item.objects.create(code='S-1', name='브래킷', item_type=Item.SEMI)
        s10, s20 = (RoutingStep.objects.create(item=semi, seq=n, process=p) for n, p in ((10, press), (20, weld)))
        wo = WorkOrder.objects.create(number='WO-1', item=semi, planned_qty=5, process=press)
        a = Lot.objects.create(number='W-1', item=semi, qty=5, work_order=wo)
        Lot.objects.create(number='W-2', item=semi, qty=5, work_order=wo)
        WorkResult.objects.create(work_order=wo, step=s10, lot=a, input_qty=5, good_qty=5, started_at=timezone.now() - datetime.timedelta(hours=2))
        WorkResult.objects.create(work_order=wo, step=s20, lot=a, input_qty=5, good_qty=5)
        nc = Nonconformance.objects.create(lot=self.q1, description='찍힘 발견, 선별 필요')
        r = self.c().get('/api/qms/inspect/stock/').json()
        by = {x['number']: x['stage'] for x in r['rows']}
        self.assertEqual(by, {'Q-2': '입고', 'W-1': '용접', 'W-2': '프레스'})  # Q-1은 보류라 빠짐
        self.assertEqual(r['stages'], ['입고', '프레스', '용접'])  # 입고 → 라우팅 순
        held = r['held']
        self.assertEqual([(h['number'], h['stage'], h['on_hand']) for h in held], [('Q-1', '입고', '50')])
        self.assertEqual(held[0]['holds'][0]['nc_id'], nc.pk)
        self.assertEqual((held[0]['holds'][0]['nc_number'], held[0]['holds'][0]['reason']), (nc.number, '찍힘 발견, 선별 필요'))

    def test_item_flow_tree(self):
        fin = Item.objects.create(code='F-1', name='브래킷', item_type=Item.FINISHED)
        BomLine.objects.create(parent=fin, component=self.item, qty=2)
        BomLine.objects.create(parent=self.item, component=fin, qty=1)  # 순환이어도 멈춘다
        RoutingStep.objects.create(item=fin, seq=10, process=Process.objects.create(code='P-1', name='프레스'))
        OutSpec = InspectionSpec.objects.create(item=fin, inspection_type=InspectionSpec.OUTGOING)
        self.user.user_permissions.add(Permission.objects.get(codename='view_item', content_type__app_label='core'))
        r = self.c().get(f'/api/qms/inspect/flow/{fin.pk}/').json()
        self.assertEqual((r['code'], r['routing']), ('F-1', [{'seq': 10, 'process': '프레스'}]))
        checks = {c['type']: (c['state'], c['spec_id']) for c in r['checks']}
        self.assertEqual(checks, {'OUTGOING': ('draft', OutSpec.pk)})  # 완제품 → 출하(라우팅이 있어도 공정검사는 기준서가 있을 때만)
        child = r['children'][0]
        self.assertEqual((child['code'], child['qty']), ('D-1', '2'))
        self.assertEqual([(c['type'], c['state'], c['waiting']) for c in child['checks']], [('INCOMING', 'approved', 1)])
        self.assertEqual(child['children'][0]['children'], [])  # 순환은 한 번만 보이고 끊는다
        self.assertTrue(child['children'][0]['cycle'])
        self.assertEqual(self.c(self.lead).get(f'/api/qms/inspect/flow/{fin.pk}/').status_code, 403)
        self.assertEqual(self.c().get('/api/qms/inspect/flow/999999/').status_code, 404)

    def test_queue_lists_uninspected_oldest_first(self):
        q0 = Lot.objects.create(number='Q-0', item=self.item, qty=1, created_at=timezone.now() - datetime.timedelta(days=3))
        r = self.c().get('/api/qms/inspect/queue/?tab=INCOMING').json()
        self.assertEqual([x['number'] for x in r['results']], ['Q-0', 'Q-1'])
        row = r['results'][1]
        self.assertEqual((row['item_code'], row['qty'], row['spec_id'], row['on_hold']), ('D-1', '50', self.spec.pk, False))
        q0.delete()
        self.assertEqual(self.c().get('/api/qms/inspect/queue/?tab=PROCESS').json()['count'], 0)
        self.assertEqual(self.c().get('/api/qms/inspect/queue/?q=nope').json()['count'], 0)
        self.assertEqual(self.c().get('/api/qms/inspect/queue/?q=성일').json()['count'], 1)
        # 정상 대기품만: 보류 LOT·다 쓴 LOT·반제품 LOT(수입 대상 아님)은 빠진다(보류는 재고 현황 「보류」에서)
        LotLink.objects.create(parent=Lot.objects.create(number='Q-9', item=self.item, qty=3),
                               child=Lot.objects.create(number='X-1', item=Item.objects.create(code='X', name='x', item_type=Item.SEMI), qty=3), qty=3)
        Nonconformance.objects.create(lot=self.q1, description='찍힘')
        r = self.c().get('/api/qms/inspect/queue/?tab=bad').json()
        self.assertEqual(r['results'], [])
        self.assertEqual(self.c().get('/api/qms/inspect/guide/').json()['tabs']['INCOMING']['waiting'], 0)
        Hold.objects.filter(lot=self.q1).update(released_at=timezone.now())
        r = self.c().get('/api/qms/inspect/queue/').json()
        self.assertEqual([x['number'] for x in r['results']], ['Q-1'])
        self.assertFalse(r['results'][0]['on_hold'])
        r = self.c().get('/api/qms/inspect/queue/?export=xlsx')
        self.assertEqual(r.status_code, 200)
        self.assertIn('spreadsheetml', r['Content-Type'])
        ws = load_workbook(BytesIO(r.content)).active
        self.assertEqual([c.value for c in ws[1]][:7], ['LOT', '품번', '품명', '공급자', '수량', '생성일', '보류'])

    def test_lot_lookup(self):
        d = self.c().get('/api/qms/inspect/lot/?number=Q-2').json()
        self.assertEqual(d['lot']['number'], 'Q-2')
        self.assertEqual([(s['id'], s['inspection_type'], s['done']) for s in d['specs']], [(self.spec.pk, 'INCOMING', True)])
        self.assertFalse(self.c().get('/api/qms/inspect/lot/?number=Q-1').json()['specs'][0]['done'])
        self.assertEqual(self.c().get('/api/qms/inspect/lot/?number=+').status_code, 400)
        r = self.c().get('/api/qms/inspect/lot/?number=NEW')
        self.assertEqual(r.status_code, 404)
        self.assertEqual((r.json()['detail'], r.json()['can_receive']), ('등록되지 않은 LOT입니다.', True))
        self.assertEqual(r.json()['items'], [{'value': self.item.pk, 'label': 'D-1 강판'}])
        self.assertEqual(r.json()['suppliers'], ['성일철강'])

    def test_unknown_lot_without_add_lot(self):
        r = self.c(self.only_inspect).get('/api/qms/inspect/lot/?number=NEW')
        self.assertEqual(r.status_code, 404)
        self.assertFalse(r.json()['can_receive'])
        self.assertNotIn('items', r.json())
        r = self.c(self.only_inspect).post('/api/qms/inspect/receive/', {'number': 'NEW', 'item': self.item.pk, 'qty': '5'}, format='json')
        self.assertEqual(r.status_code, 403)
        self.assertFalse(Lot.objects.filter(number='NEW').exists())

    def test_receive_creates_or_reuses(self):
        url, body = '/api/qms/inspect/receive/', {'number': 'NEW-1', 'item': self.item.pk, 'qty': '50', 'supplier': '대한'}
        r = self.c().post(url, body, format='json')
        self.assertEqual((r.status_code, r.json()['created'], r.json()['lot']['supplier']), (201, True, '대한'))
        self.assertEqual(r.json()['specs'][0]['id'], self.spec.pk)
        r = self.c().post(url, body, format='json')
        self.assertEqual((r.status_code, r.json()['created']), (200, False))
        r = self.c().post(url, {**body, 'number': 'NEW-2', 'qty': '0'}, format='json')
        self.assertEqual((r.status_code, r.json()['detail']), (400, RECEIVE_MSG))
        for bad in ([], {**body, 'number': 'NEW-3', 'item': 'x'}, {**body, 'number': ['a']}, {**body, 'number': 'NEW-4', 'qty': [1]}):
            self.assertEqual(self.c().post(url, bad, format='json').status_code, 400, bad)
        self.assertFalse(Lot.objects.filter(number__in=['NEW-2', 'NEW-3', 'NEW-4']).exists())

    def test_receive_without_number_takes_auto_number_and_supplier_lot(self):
        r = self.c().post('/api/qms/inspect/receive/', {'number': '', 'supplier_lot': 'SUP-77', 'item': self.item.pk, 'qty': '5'}, format='json')
        self.assertEqual((r.status_code, r.json()['created']), (201, True), r.content)
        lot = Lot.objects.get(pk=r.json()['lot']['id'])
        self.assertRegex(lot.number, r'^L-\d{6}-001$')
        self.assertEqual((lot.supplier_lot, r.json()['lot']['supplier_lot']), ('SUP-77', 'SUP-77'))
        d = self.c().get('/api/qms/inspect/lot/?number=SUP-77').json()  # 공급자 라벨을 찍어도 찾는다
        self.assertEqual(d['lot']['number'], lot.number)

    def test_form_only_usable_gauges(self):
        Gauge.objects.create(number='G-OLD', name='낡은', last_calibrated=timezone.localdate() - datetime.timedelta(days=400))
        Gauge.objects.create(number='G-OFF', name='중지', last_calibrated=timezone.localdate(), active=False)
        d = self.c().get(f'/api/qms/inspect/form/{self.q1.pk}/{self.spec.pk}/').json()
        self.assertEqual(d['characteristics'][0]['gauges'], [{'value': self.gauge.pk, 'label': 'G-01 마이크로미터 · 범위 미등록'}])  # 교정 지난·중지 계측기는 없다
        self.assertEqual(d['spec'], {'id': self.spec.pk, 'title': str(self.spec), 'sampling': 'n=5'})
        self.assertEqual(d['lot']['number'], 'Q-1')
        self.assertEqual(d['characteristics'][0], {'id': self.thk.pk, 'name': '두께', 'spec_text': '9.9 ~ 10.1 mm', 'unit': 'mm',
                                                   'is_variable': True, 'special': '', 'gauge_kind': '', 'gauge': None,
                                                   'gauges': [{'value': self.gauge.pk, 'label': 'G-01 마이크로미터 · 범위 미등록'}],
                                                   'gauge_note': '검사항목에 계측기 종류가 없어 자동으로 고르지 못했습니다. 목록에서 고르세요.'})
        self.assertEqual(d['characteristics'][1]['spec_text'], 'OK/NG')
        self.assertEqual(d['characteristics'][1]['gauges'], [])
        self.assertIn('치수', d['defect_types'])
        self.assertFalse(d['done'])
        r = self.c().get(f'/api/qms/inspect/form/{self.q2.pk}/{self.spec.pk}/')  # 합격한 LOT은 재검사 화면을 열지 않는다
        self.assertEqual(r.status_code, 400)
        self.assertIn('재검사는 처분 전인 부적합이 있을 때', r.json()['detail'])
        submit_inspection(self.q1, self.spec, self.user, self.gauge, {self.thk.pk: '12', self.look.pk: 'OK'}, '치수', '1')
        self.assertTrue(self.c().get(f'/api/qms/inspect/form/{self.q1.pk}/{self.spec.pk}/').json()['done'])
        draft = new_spec_revision(self.spec)
        self.assertEqual(self.c().get(f'/api/qms/inspect/form/{self.q1.pk}/{draft.pk}/').status_code, 404)

    def test_form_rejects_old_revision_and_other_item(self):
        rev2 = new_spec_revision(self.spec)
        InspectionSpec.objects.filter(pk=rev2.pk).update(approved_by=self.lead, approved_at=timezone.now())
        r = self.c().get(f'/api/qms/inspect/form/{self.q1.pk}/{self.spec.pk}/')
        self.assertEqual(r.status_code, 400)
        self.assertIn('최신 승인본이 아닙니다', r.json()['detail'])
        self.assertEqual(self.c().get(f'/api/qms/inspect/form/{self.q1.pk}/{rev2.pk}/').status_code, 200)
        other = Lot.objects.create(number='Q-X', item=Item.objects.create(code='X-1', name='다른', item_type=Item.RAW))
        r = self.c().get(f'/api/qms/inspect/form/{other.pk}/{rev2.pk}/')
        self.assertEqual((r.status_code, r.json()['detail']), (400, '검사기준의 품번과 LOT의 품번이 다릅니다.'))

    def test_check_and_submit_value_forms(self):
        url = '/api/qms/inspect/check/'
        for char, cases in ((self.thk, {' 10.0 ': True, '10,0': None, 'abc': None, 'NaN': None, '11': False}),
                            (self.look, {'OK': True, 'NG': False, 'ok': None})):
            for raw, want in cases.items():
                r = self.c().post(url, {'spec': self.spec.pk, 'values': {str(char.pk): raw}}, format='json')
                self.assertEqual(r.json()['results'], {str(char.pk): want}, raw)
        other = InspectionSpec.objects.create(item=Item.objects.create(code='X', name='x', item_type=Item.RAW), inspection_type='INCOMING')
        oc = Characteristic.objects.create(spec=other, name='남의 항목')
        r = self.c().post(url, {'spec': self.spec.pk, 'values': {str(oc.pk): 'OK', str(self.look.pk): 5}}, format='json')
        self.assertEqual(r.json()['results'], {str(self.look.pk): None})
        for bad in ([], {'spec': self.spec.pk, 'values': []}, {'spec': 'a', 'values': {}}, {'spec': '²', 'values': {}},
                    {'spec': 10**30, 'values': {}}):
            self.assertEqual(self.c().post(url, bad, format='json').status_code, 400, bad)
        before = self.counts()
        r = self.submit(values={str(self.thk.pk): '10,0', str(self.look.pk): 'OK'})
        self.assertEqual(r.status_code, 400)
        self.assertIn('값을 입력하세요', r.json()['detail'])
        self.assertEqual(self.counts(), before)

    def test_submit_pass_and_fail(self):
        r = self.submit()
        self.assertEqual(r.status_code, 201)
        self.assertEqual((r.json()['result'], r.json()['result_display'], r.json()['nonconformance']), ('PASS', '합격', None))
        q3 = Lot.objects.create(number='Q-3', item=self.item, qty=10)
        r = self.submit(q3, {str(self.thk.pk): '11', str(self.look.pk): 'OK'}, defect_type='치수', defect_qty=3)
        self.assertEqual(r.status_code, 201)
        nc = Nonconformance.objects.get(pk=r.json()['nonconformance']['id'])
        self.assertEqual(r.json()['nonconformance']['number'], nc.number)
        self.assertEqual((nc.defect_type, nc.defect_qty, nc.detected_by), ('치수', 3, self.user))
        self.assertTrue(self.c().get('/api/qms/inspect/lot/?number=Q-3').json()['lot']['on_hold'])

    def test_submit_rejects_stale_spec_and_expired_gauge(self):
        self.assertEqual(self.c().get(f'/api/qms/inspect/form/{self.q1.pk}/{self.spec.pk}/').status_code, 200)
        r2 = new_spec_revision(self.spec)
        r2.approved_by, r2.approved_at = self.lead, timezone.now()
        r2.save()
        before = self.counts()
        r = self.submit()
        self.assertEqual(r.status_code, 400)
        self.assertIn('최신 승인본이 아닙니다', r.json()['detail'])
        self.assertEqual(self.counts(), before)
        self.gauge.last_calibrated = timezone.localdate() - datetime.timedelta(days=400)  # 기본 주기 12개월 지남
        self.gauge.save()
        chars = {c.name: c.pk for c in r2.characteristics.all()}
        r = self.submit(spec=r2.pk, values={str(chars['두께']): '10.0', str(chars['외관']): 'OK'})
        self.assertEqual(r.status_code, 400)
        self.assertIn('교정 기한', r.json()['detail'])
        self.assertEqual(self.counts(), before)

    def test_submit_per_item_gauges(self):
        g2 = Gauge.objects.create(number='G-02', name='버니어', last_calibrated=timezone.localdate())
        before = self.counts()
        r = self.submit(gauge=None)  # 항목별도 기본도 없으면 항목 이름으로 거부
        self.assertEqual(r.status_code, 400)
        self.assertIn('두께', r.json()['detail'])
        for bad in ([1], {'x': g2.pk}, {str(self.thk.pk): 'a'}):
            self.assertEqual(self.submit(gauges=bad).status_code, 400, bad)
        r = self.submit(gauges={str(self.thk.pk): 10**9})
        self.assertEqual((r.status_code, r.json()['detail']), (400, '계측기를 찾을 수 없습니다.'))
        g2.last_calibrated = timezone.localdate() - datetime.timedelta(days=400)
        g2.save()
        r = self.submit(gauges={str(self.thk.pk): g2.pk})  # 항목별 계측기도 교정 기한을 본다
        self.assertEqual(r.status_code, 400)
        self.assertIn('교정 기한', r.json()['detail'])
        self.assertEqual(self.counts(), before)
        g2.last_calibrated = timezone.localdate()
        g2.save()
        r = self.submit(gauge=None, gauges={str(self.thk.pk): g2.pk})
        self.assertEqual(r.status_code, 201)
        ms = {m.characteristic_id: m.gauge_id for m in Measurement.objects.filter(inspection_id=r.json()['id'])}
        self.assertEqual(ms, {self.thk.pk: g2.pk, self.look.pk: None})

    def test_submit_bad_body_400(self):
        before = self.counts()
        self.assertEqual(self.c().post('/api/qms/inspect/submit/', [], format='json').status_code, 400)
        for kw in ({'values': []}, {'values': {'x': '1'}}, {'values': {str(self.thk.pk): 10.0, str(self.look.pk): 'OK'}},
                   {'lot': 'a'}, {'spec': None}, {'gauge': 'a'}, {'gauge': True},
                   {'lot': '²'}, {'values': {'²': '1'}}, {'gauge': '²'}, {'lot': 10**30}, {'spec': '1' + '0' * 30},
                   {'gauge': 10**30}, {'values': {'1' + '0' * 30: '1'}}):
            self.assertEqual(self.submit(**kw).status_code, 400, kw)
        r = self.submit(gauge=99999)
        self.assertEqual((r.status_code, r.json()['detail']), (400, '계측기를 찾을 수 없습니다.'))
        self.assertIn('값을 입력하세요', self.submit(values={'x': '1'}).json()['detail'])
        self.assertEqual(self.counts(), before)
        self.assertEqual(self.submit(lot=99999).status_code, 404)
        self.assertEqual(self.submit(spec=99999).status_code, 404)
        self.assertEqual(self.submit(defect_type=['x'], defect_qty=[1]).status_code, 201)  # 형식이 틀린 불량 정보는 빈 값으로

    def test_permission(self):
        nobody = self.c(User.objects.create_user('nobody', password='x', is_staff=True))
        base = '/api/qms/inspect/'
        for path in ('queue/', 'lot/?number=Q-1', f'form/{self.q1.pk}/{self.spec.pk}/'):
            self.assertEqual(nobody.get(base + path).status_code, 403, path)
        for path in ('check/', 'submit/', 'receive/'):
            self.assertEqual(nobody.post(base + path, {}, format='json').status_code, 403, path)
        self.assertEqual(APIClient().get(base + 'queue/').status_code, 403)

    def test_submit_fail_snapshot(self):
        """불합격 제출: 판정·측정값(계측기 포함)·부적합 자동 등록 값이 한꺼번에 맞는다."""
        q3 = Lot.objects.create(number='Q-3', item=self.item, supplier='성일철강', qty=50)
        self.assertEqual(self.submit(q3, {str(self.thk.pk): '11.0', str(self.look.pk): 'OK'},
                                     defect_type='치수', defect_qty='3').status_code, 201)
        i = Inspection.objects.get(lot=q3)
        nc = i.nonconformance
        self.assertEqual(i.result, Inspection.FAIL)
        self.assertEqual(list(i.measurements.order_by('characteristic_id').values_list('characteristic_id', 'value', 'ok', 'gauge_id')),
                         [(self.thk.pk, Decimal('11.0'), None, self.gauge.pk), (self.look.pk, None, True, None)])  # ok는 계수형만
        self.assertEqual((nc.defect_type, nc.defect_qty, nc.detected_by_id, nc.origin), ('치수', 3, self.user.pk, 'INCOMING'))


class InspectionApiTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('insp', password='x', is_staff=True)
        self.user.groups.add(Group.objects.get(name='검사원'))
        self.lead = User.objects.create_user('lead', password='x', is_staff=True)
        self.item = Item.objects.create(code='D-1', name='강판', item_type=Item.RAW)
        self.specs = {}
        for t in (InspectionSpec.INCOMING, InspectionSpec.OUTGOING):
            s = InspectionSpec.objects.create(item=self.item, inspection_type=t)
            Characteristic.objects.create(spec=s, name='두께', lsl=Decimal('9.9'), usl=Decimal('10.1'), unit='mm')
            s.approved_by, s.approved_at = self.lead, timezone.now()
            s.save()
            self.specs[t] = s
        self.gauge = Gauge.objects.create(number='G-01', name='마이크로미터', last_calibrated=timezone.localdate())
        self.lots = [Lot.objects.create(number=f'L-{i}', item=self.item, supplier='성일철강' if i < 3 else '한빛', qty=10) for i in (1, 2, 3, 4)]

    def make(self, lot, t, value):
        c = self.specs[t].characteristics.get()
        return submit_inspection(lot, self.specs[t], self.user, self.gauge, {c.pk: value})

    def c(self, user=None):
        c = APIClient()
        c.force_login(user or self.user)
        return c

    def test_list_tabs_and_search(self):
        self.make(self.lots[0], 'INCOMING', '10.0')
        self.make(self.lots[3], 'INCOMING', '10.0')
        self.make(self.lots[1], 'OUTGOING', '10.0')
        r = self.c().get('/api/qms/inspections/?tab=INCOMING').json()
        self.assertEqual([x['lot_number'] for x in r['results']], ['L-4', 'L-1'])
        self.assertEqual(r['results'][0]['result_display'], '합격')
        self.assertEqual(self.c().get('/api/qms/inspections/?tab=OUTGOING').json()['count'], 1)
        self.assertEqual(self.c().get('/api/qms/inspections/?tab=PROCESS').json()['count'], 0)
        self.assertEqual(self.c().get('/api/qms/inspections/?tab=INCOMING&q=성일').json()['count'], 1)
        r = self.c().get('/api/qms/inspections/?tab=INCOMING&export=xlsx')
        self.assertEqual(r.status_code, 200)
        ws = load_workbook(BytesIO(r.content)).active
        self.assertEqual([c.value for c in ws[1]], ['검사 일시', 'LOT', '품번', '품명', '공급자', '검사기준', '검사자', '판정', '부적합'])

    def test_list_sort_and_filter(self):
        self.make(self.lots[0], 'INCOMING', '10.0')
        self.make(self.lots[1], 'INCOMING', '11.0')
        self.make(self.lots[3], 'INCOMING', '10.0')
        r = self.c().get('/api/qms/inspections/?tab=INCOMING&sort=lot_number').json()
        self.assertEqual([x['lot_number'] for x in r['results']], ['L-1', 'L-2', 'L-4'])
        self.assertEqual({x['key'] for x in r['filters']}, {'inspected_at', 'result', 'inspector'})
        r = self.c().get('/api/qms/inspections/?tab=INCOMING&f_result=FAIL').json()
        self.assertEqual([x['lot_number'] for x in r['results']], ['L-2'])
        self.assertEqual(r['summary']['total'], 1)
        r = self.c().get('/api/qms/inspections/?tab=INCOMING&f_inspected_at_to=2000-01-01').json()
        self.assertEqual(r['count'], 0)
        r = self.c().get('/api/qms/inspections/?tab=INCOMING&f_result=PASS&sort=-lot_number&export=xlsx')
        ws = load_workbook(BytesIO(r.content)).active
        self.assertEqual([ws.cell(i, 2).value for i in range(2, ws.max_row + 1)], ['L-4', 'L-1'])

    def test_list_summary_follows_tab_and_search(self):
        self.make(self.lots[0], 'INCOMING', '10.0')
        self.make(self.lots[1], 'INCOMING', '11.0')
        Inspection.objects.create(lot=self.lots[2], spec=self.specs['INCOMING'])  # 미판정
        self.make(self.lots[3], 'OUTGOING', '11.0')
        r = self.c().get('/api/qms/inspections/?tab=INCOMING').json()
        self.assertEqual(r['summary'], {'total': 3, 'passed': 1, 'failed': 1, 'pending': 1})
        self.assertEqual(r['count'], 3)
        r = self.c().get('/api/qms/inspections/?tab=INCOMING&q=L-1').json()
        self.assertEqual(r['summary'], {'total': 1, 'passed': 1, 'failed': 0, 'pending': 0})
        r = self.c().get('/api/qms/inspections/?tab=OUTGOING').json()
        self.assertEqual(r['summary'], {'total': 1, 'passed': 0, 'failed': 1, 'pending': 0})

    def test_list_paging(self):
        for lot in self.lots[:3]:
            self.make(lot, 'INCOMING', '10.0')
        with mock.patch('qms.api.inspections.PAGE_SIZE', 2):
            a = self.c().get('/api/qms/inspections/?tab=INCOMING&page=1').json()
            b = self.c().get('/api/qms/inspections/?tab=INCOMING&page=2').json()
            z = self.c().get('/api/qms/inspections/?tab=INCOMING&page=x').json()
        self.assertEqual(([x['lot_number'] for x in a['results']], a['has_more']), (['L-3', 'L-2'], True))
        self.assertEqual(([x['lot_number'] for x in b['results']], b['has_more'], b['summary']['total']), (['L-1'], False, 3))
        self.assertEqual(z['page'], 1)

    def test_detail_and_document(self):
        ok = self.make(self.lots[0], 'INCOMING', '10.0')
        bad = self.make(self.lots[1], 'INCOMING', '11.0')
        d = self.c().get(f'/api/qms/inspections/{ok.pk}/').json()
        self.assertEqual((d['status'], d['nonconformance'], d['lot']['trace_url']), ('합격', None, '/app/trace?lot=L-1'))
        d = self.c().get(f'/api/qms/inspections/{bad.pk}/').json()
        self.assertEqual(d['status'], '불합격')
        self.assertEqual(d['nonconformance']['number'], bad.nonconformance.number)
        self.assertEqual(d['measurements'][0]['passed'], False)
        self.assertEqual(d['measurements'][0]['spec_text'], '9.9 ~ 10.1 mm')
        r = self.c().get(f'/api/qms/inspections/{bad.pk}/document/')
        self.assertEqual(r.json()['title'], '수입검사 성적서')
        r = self.c().get(f'/api/qms/inspections/{bad.pk}/document/?export=xlsx')
        self.assertEqual(r.status_code, 200)
        self.assertIn('.xlsx', r['Content-Disposition'])

    def test_detail_read_only_keys(self):
        """B0: 공급사·수량·샘플링·승인자·항목 규격·CAPA를 더하고 기존 키는 그대로 둔다."""
        self.lead.first_name = '김팀장'
        self.lead.save()
        self.user.first_name = '이검사'
        self.user.save()
        spec = self.specs['INCOMING']
        InspectionSpec.objects.filter(pk=spec.pk).update(sampling='n=5')
        bad = self.make(self.lots[1], 'INCOMING', '11.0')
        capa = Capa.objects.create(title='두께 재발 방지', source='NC', action='x', owner=self.lead, due_date=timezone.localdate(),
                                   source_type=ContentType.objects.get_for_model(Nonconformance), source_id=bad.nonconformance.pk)
        c = self.c()
        with self.assertNumQueries(9):  # 모듈 문 1 + 항목·CAPA 수와 상관없이 같다
            d = c.get(f'/api/qms/inspections/{bad.pk}/').json()
        self.assertEqual(set(d) >= {'id', 'title', 'status', 'lot', 'item', 'spec', 'inspector', 'inspected_at',
                                    'nonconformance', 'measurements', 'templates', 'capa'}, True)
        self.assertEqual((d['lot']['supplier'], d['lot']['qty'], d['lot']['number']), ('성일철강', '10', 'L-2'))
        self.assertEqual(d['inspector'], '이검사')
        self.assertEqual((d['spec']['sampling'], d['spec']['revision'], d['spec']['approved_by']), ('n=5', spec.revision, '김팀장'))
        self.assertTrue(d['spec']['approved_at'])
        m = d['measurements'][0]
        self.assertEqual((m['value'], m['gauge'], m['spec_text'], m['passed']), ('11', 'G-01', '9.9 ~ 10.1 mm', False))
        self.assertEqual((m['lsl'], m['usl'], m['unit'], m['is_variable'], m['special'], m['decimals'], m['gauge_name']),
                         ('9.9', '10.1', 'mm', True, '', 1, '마이크로미터'))
        self.assertEqual(d['capa'], [{'id': capa.pk, 'number': capa.number, 'url': f'/app/r/qms/capa/{capa.pk}'}])
        ok = self.make(self.lots[0], 'INCOMING', '10.0')
        self.assertEqual(self.c().get(f'/api/qms/inspections/{ok.pk}/').json()['capa'], [])

    def test_detail_attribute_item_has_no_limits(self):
        spec = InspectionSpec.objects.create(item=self.item, inspection_type=InspectionSpec.PROCESS)
        c = Characteristic.objects.create(spec=spec, name='외관', special='CC')
        spec.approved_by, spec.approved_at = self.lead, timezone.now()
        spec.save()
        i = submit_inspection(self.lots[2], spec, self.user, None, {c.pk: 'OK'})
        m = self.c().get(f'/api/qms/inspections/{i.pk}/').json()['measurements'][0]
        self.assertEqual((m['value'], m['lsl'], m['usl'], m['is_variable'], m['special'], m['decimals'], m['gauge_name']),
                         ('OK', None, None, False, 'CC', None, ''))

    def test_permission(self):
        i = self.make(self.lots[0], 'INCOMING', '10.0')
        nobody = User.objects.create_user('nobody', password='x', is_staff=True)
        for url in ('/api/qms/inspections/', f'/api/qms/inspections/{i.pk}/', f'/api/qms/inspections/{i.pk}/document/'):
            self.assertEqual(self.c(nobody).get(url).status_code, 403, url)
        r = self.c().get('/api/qms/inspections/999999/')
        self.assertEqual((r.status_code, r.json()['detail']), (404, '찾을 수 없습니다.'))
        self.assertEqual(self.c().get('/api/qms/inspections/999999/document/').status_code, 404)

    def test_ledger_columns_follow_item_spec(self):
        """검사 관리대장: 품목을 고르면 그 품목 승인 기준의 검사항목이 열로 붙고 측정값이 칸에 들어간다."""
        self.make(self.lots[0], 'INCOMING', '10.0')
        self.make(self.lots[1], 'INCOMING', '11.0')
        self.make(self.lots[2], 'OUTGOING', '10.0')
        r = self.c().get('/api/qms/inspections/ledger/?type=INCOMING').json()
        self.assertEqual((r['type'], r['item'], r['columns'], r['count']), ('INCOMING', None, [], 2))
        self.assertEqual(r['items'], [{'value': self.item.pk, 'label': str(self.item)}])
        self.assertEqual([x['lot_number'] for x in r['rows']], ['L-2', 'L-1'])
        r = self.c().get(f'/api/qms/inspections/ledger/?type=INCOMING&item={self.item.pk}').json()
        self.assertEqual(r['columns'], [{'name': '두께', 'spec_text': '9.9 ~ 10.1 mm', 'is_variable': True}])
        row = r['rows'][0]
        self.assertEqual((row['lot_number'], row['source'], row['result_display'], row['values']),
                         ('L-2', '성일철강', '불합격', {'두께': {'value': '11', 'passed': False}}))
        self.assertTrue(row['nc_number'])
        self.assertEqual(r['spec_id'], self.specs['INCOMING'].pk)
        r = self.c().get(f'/api/qms/inspections/ledger/?type=INCOMING&item={self.item.pk}&q=L-1').json()
        self.assertEqual([x['lot_number'] for x in r['rows']], ['L-1'])
        r = self.c().get('/api/qms/inspections/ledger/?type=OUTGOING').json()
        self.assertEqual([x['lot_number'] for x in r['rows']], ['L-3'])

    def test_ledger_export_and_permission(self):
        self.make(self.lots[0], 'INCOMING', '10.0')
        r = self.c().get(f'/api/qms/inspections/ledger/?type=INCOMING&item={self.item.pk}&export=xlsx')
        ws = load_workbook(BytesIO(r.content)).active
        rows = [[c.value for c in row] for row in ws.iter_rows()]
        self.assertIn('수입검사 관리대장', [x[0] for x in rows[:2]])  # CI 양식: 제목(회사 이름 띠가 있으면 그 밑)
        h = next(i for i, x in enumerate(rows) if x[0] == '검사 일시')  # 표 머리 줄
        self.assertEqual(rows[h][:9], ['검사 일시', 'LOT', '품번', '품명', '공급자', '검사자', '두께 (9.9 ~ 10.1 mm)', '판정', '부적합'])
        self.assertEqual(rows[h + 1][1:9], ['L-1', 'D-1', '강판', '성일철강', 'insp', '10', '합격', None])  # 빈 칸은 None
        self.assertIn(['작성', None, None], [x[:3] for x in rows])  # 작성·승인 서명 칸
        r = self.c().get('/api/qms/inspections/ledger/?type=OUTGOING&export=xlsx')
        rows = [[c.value for c in row] for row in load_workbook(BytesIO(r.content)).active.iter_rows()]
        self.assertEqual(next(x for x in rows if x[0] == '검사 일시')[4], '작업지시')
        r = self.c().get(f'/api/qms/inspections/ledger/?type=INCOMING&item={self.item.pk}&export=pdf').json()  # 인쇄·PDF 화면이 그릴 문서
        self.assertEqual((r['title'], r['landscape'], r['tables'][0]['columns'][1]), ('수입검사 관리대장', True, 'LOT'))
        self.assertIn(['품목', str(self.item)], r['head'])
        self.assertEqual(r['tables'][0]['rows'][0][1], 'L-1')
        nobody = User.objects.create_user('nobody', password='x', is_staff=True)
        self.assertEqual(self.c(nobody).get('/api/qms/inspections/ledger/?type=INCOMING').status_code, 403)
        self.assertEqual(self.c().get('/api/qms/inspections/ledger/?type=INCOMING&item=x').json()['item'], None)



    def test_trace_timeline_links_new_inspection_page(self):
        insp = self.make(self.lots[0], InspectionSpec.INCOMING, '10.0')
        d = self.c().get('/api/core/trace/?lot=L-1').json()
        self.assertIn(f'/app/inspections/{insp.pk}', [e['url'] for e in d['timeline']])

class CustomerRuleApiTest(TestCase):
    URL = '/api/qms/customer-rules/'

    def test_save_and_export(self):
        c = APIClient()
        c.force_login(User.objects.create_superuser('boss', password='x'))
        v = c.get(self.URL).json()['version']
        r = c.put(self.URL, {'version': v, 'rows': [{'customer': 'A사', 'containment_hours': '하루', 'corrective_days': 10}]}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('rows.0.containment_hours', r.json()['fields'])
        r = c.put(self.URL, {'version': v, 'rows': [{'customer': 'A사', 'containment_hours': 12, 'corrective_days': 7}]}, format='json')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()['rows'][0]['containment_hours'], 12)
        ws = load_workbook(BytesIO(c.get(self.URL + '?export=xlsx').content)).active
        self.assertEqual([x.value for x in ws[1]], ['고객사', '봉쇄(D3) 기한(시간)', '원인(D4) 기한(일)', '대책(D5) 기한(일)', '종결(D8) 기한(일)'])
        v = c.get(self.URL).json()['version']
        rid = CustomerRule.objects.get().pk
        r = c.put(self.URL, {'version': v, 'rows': [{'id': rid, 'customer': 'A사', 'containment_hours': 12, 'root_cause_days': 9,
                                                     'corrective_days': 7, 'closure_days': 60}]}, format='json')
        self.assertEqual(r.status_code, 400)  # 원인(D4)이 대책(D5)보다 늦으면 저장하지 않는다
        self.assertIn('rows.0.root_cause_days', r.json()['fields'])


class MemoApiTest(TestCase):
    URL = '/api/qms/memos/'

    def setUp(self):
        self.insp = User.objects.create_user('insp', password='x', is_staff=True)
        self.insp.groups.add(Group.objects.get(name='검사원'))
        self.other = User.objects.create_user('other', password='x', is_staff=True)
        self.other.groups.add(Group.objects.get(name='검사원'))
        self.eng = User.objects.create_user('eng', password='x', is_staff=True)
        self.eng.groups.add(Group.objects.get(name='품질엔지니어'))
        self.item = Item.objects.create(code='P1', name='부품', item_type=Item.RAW)
        self.lot = Lot.objects.create(number='L-1', item=self.item, supplier='가협력')

    def c(self, user):
        c = APIClient()
        c.force_login(user)
        return c

    def test_add_to_record_and_list(self):
        c = self.c(self.insp)
        r = c.post(self.URL + f'?ct=core.lot&id={self.lot.pk}', {'body': '포장 찢김', 'speaker_kind': 'CUSTOMER'})
        self.assertEqual(r.status_code, 201)
        self.assertEqual((r.json()['speaker'], r.json()['can_edit']), ('고객', True))
        d = c.get(self.URL + f'?ct=core.lot&id={self.lot.pk}').json()
        self.assertEqual([m['body'] for m in d['results']], ['포장 찢김'])
        self.assertTrue(d['can_add'])
        self.assertEqual(c.get(self.URL).json()['results'], [])  # 미분류 아님

    def test_empty_body_400(self):
        r = self.c(self.insp).post(self.URL, {'body': '', 'speaker_kind': 'AUDITOR'})
        self.assertEqual(r.status_code, 400)
        self.assertIn('body', r.json()['fields'])

    def test_photo_upload(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        with self.settings(MEDIA_ROOT=self._tmp()):
            r = self.c(self.insp).post(self.URL, {'body': '사진', 'speaker_kind': 'AUDITOR',
                                                  'photos': SimpleUploadedFile('a.png', b'0' * 50, 'image/png')})
            self.assertEqual(r.status_code, 201, r.content)
            self.assertEqual(len(r.json()['photos']), 1)

    def _tmp(self):
        import shutil
        import tempfile
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        return d

    def test_edit_author_only(self):
        mid = self.c(self.insp).post(self.URL, {'body': 'a', 'speaker_kind': 'AUDITOR'}).json()['id']
        self.assertEqual(self.c(self.other).post(f'{self.URL}{mid}/', {'body': 'b', 'speaker_kind': 'AUDITOR'}).status_code, 403)
        r = self.c(self.insp).post(f'{self.URL}{mid}/', {'body': 'b', 'speaker_kind': 'AUDITOR'})
        self.assertEqual((r.status_code, r.json()['body']), (200, 'b'))

    def test_link_unsorted(self):
        mid = self.c(self.insp).post(self.URL, {'body': 'a', 'speaker_kind': 'AUDITOR'}).json()['id']
        url = f'{self.URL}{mid}/link/'
        self.assertEqual(self.c(self.other).post(url, {'kind': 'LOT', 'number': 'L-1'}, format='json').status_code, 403)
        r = self.c(self.insp).post(url, {'kind': 'LOT', 'number': 'NOPE'}, format='json')
        self.assertEqual((r.status_code, list(r.json()['fields'])), (400, ['number']))
        self.assertEqual(self.c(self.eng).post(url, {'kind': 'LOT', 'number': ' L-1 '}, format='json').status_code, 200)
        from qms.models import Memo
        self.assertEqual(Memo.objects.get(pk=mid).target, self.lot)
        self.assertEqual(self.c(self.insp).get(self.URL).json()['results'], [])

    def test_target_rules(self):
        c = self.c(self.insp)
        self.assertEqual(c.get(self.URL + '?ct=auth.user&id=1').status_code, 404)
        self.assertEqual(c.get(self.URL + '?ct=qms.capa&id=1').status_code, 403)  # 검사원은 CAPA를 못 본다
        plain = User.objects.create_user('plain', password='x', is_staff=True)
        self.assertEqual(self.c(plain).get(self.URL).status_code, 403)
        self.assertEqual(self.c(plain).post(self.URL, {'body': 'a', 'speaker_kind': 'AUDITOR'}).status_code, 403)


OLD = ('/admin/', '/approve/', '/memo/', '/me/', '/nc/', '/todo/', '/overview/', '/trace/', '/inspect/')


def old_links(data):
    """응답 안의 주소 중 옛 서버 화면(관리 화면·승인·메모함 등)으로 가는 것."""
    if isinstance(data, dict):
        return [u for v in data.values() for u in old_links(v)]
    if isinstance(data, list):
        return [u for v in data for u in old_links(v)]
    return [data] if isinstance(data, str) and data.startswith(OLD) else []


class NewScreenLinksTest(TestCase):
    """종합현황·내 할 일 카드와 줄은 새 화면(/app/...)으로 연다."""

    def setUp(self):
        self.client = APIClient()
        self.boss = User.objects.create_superuser('boss', password='x')
        today = timezone.localdate()
        item = Item.objects.create(code='P1', name='부품', item_type=Item.RAW)
        lot = Lot.objects.create(number='L-1', item=item, supplier='가협력')
        WorkOrder.objects.create(number='WO-1', item=item, planned_qty=10, status=WorkOrder.RUNNING, due_date=today)
        Nonconformance.objects.create(lot=lot, description='찍힘')
        Capa.objects.create(title='재발 방지', source='OTHER', action='x', owner=self.boss, due_date=today)
        Gauge.objects.create(number='G-1', name='마이크로미터', last_calibrated=today - datetime.timedelta(days=400))
        InspectionSpec.objects.create(item=item, inspection_type=InspectionSpec.INCOMING, revision=1)
        ChangeRequest.objects.create(number='CR-1', item=item, category='MAN', description='교대')
        self.client.force_login(self.boss)

    def test_overview_links_open_new_screens(self):
        data = self.client.get('/api/qms/overview/').json()
        self.assertEqual(old_links(data), [])
        cards = {c['title']: c for s in data['sections'] for c in s['cards']}
        self.assertEqual(cards['열린 부적합']['href'], '/app/r/core/nonconformance?tab=open')

    def test_todo_links_open_new_screens(self):
        keys = [w['key'] for w in self.client.get('/api/qms/todo/').json()['available']]
        self.client.post('/api/qms/dashboard/', [{'key': k, 'size': 'normal'} for k in keys], format='json')
        data = self.client.get('/api/qms/todo/').json()
        self.assertEqual(len(data['widgets']), len(keys))
        self.assertEqual(old_links(data), [])
