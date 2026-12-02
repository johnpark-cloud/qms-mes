"""공정 인계 결재: 공정 담당자가 있는 공정은 담당자가 비밀번호로 인계 결재해야 다음 공정 실적을 등록한다."""
from django.contrib.auth.models import Permission, User
from django.core.exceptions import ValidationError
from django.test import TestCase

from core.models import Item, Process, RoutingStep, WorkOrder, WorkResult


class HandoverTest(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user('owner', password='pw', is_staff=True)
        self.owner.user_permissions.add(Permission.objects.get(codename='view_workresult'))
        item = Item.objects.create(code='F1', name='브래킷', item_type=Item.FINISHED)
        self.p10 = Process.objects.create(code='P10', name='프레스')
        self.s10 = RoutingStep.objects.create(item=item, seq=10, process=self.p10)
        self.s20 = RoutingStep.objects.create(item=item, seq=20, process=Process.objects.create(code='P20', name='용접'))
        self.wo = WorkOrder.objects.create(number='WO-1', item=item, planned_qty=10)
        self.r10 = WorkResult.objects.create(work_order=self.wo, step=self.s10, input_qty=10, good_qty=10)

    def next_step(self):
        return WorkResult.objects.create(work_order=self.wo, step=self.s20, input_qty=10, good_qty=10)

    def sign(self, user, password='pw'):
        self.client.force_login(user)
        return self.client.post(f'/api/records/core.workresult/{self.r10.pk}/handover/', {'password': password},
                                content_type='application/json')

    def test_no_owner_keeps_old_rule(self):
        self.next_step()  # 담당자 없는 공정은 양품 실적만 있으면 넘어간다

    def test_owner_blocks_until_signed(self):
        Process.objects.filter(pk=self.p10.pk).update(owner=self.owner)
        with self.assertRaisesMessage(ValidationError, '인계 결재'):
            self.next_step()
        res = self.sign(self.owner)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()['handover']['by'], 'owner')
        self.r10.refresh_from_db()
        self.assertEqual(self.r10.handover_by, self.owner)
        self.next_step()

    def test_only_owner_with_password(self):
        Process.objects.filter(pk=self.p10.pk).update(owner=self.owner)
        other = User.objects.create_user('other', password='pw', is_staff=True)
        other.user_permissions.add(Permission.objects.get(codename='view_workresult'))
        self.assertEqual(self.sign(other).status_code, 403)
        self.assertEqual(self.sign(self.owner, 'bad').status_code, 400)
        self.assertEqual(self.sign(self.owner).status_code, 200)
        self.assertEqual(self.sign(self.owner).status_code, 400)  # 이미 결재

    def test_no_owner_cannot_sign(self):
        self.assertEqual(self.sign(self.owner).status_code, 400)

    def test_signed_result_locked(self):
        Process.objects.filter(pk=self.p10.pk).update(owner=self.owner)
        self.sign(self.owner)
        self.r10.refresh_from_db()
        self.r10.good_qty = 5
        with self.assertRaisesMessage(ValidationError, '인계 결재된'):
            self.r10.save()

    def test_detail_shows_handover(self):
        Process.objects.filter(pk=self.p10.pk).update(owner=self.owner)
        self.client.force_login(self.owner)
        h = self.client.get(f'/api/records/core.workresult/{self.r10.pk}/').json()['handover']
        self.assertEqual((h['owner'], h['at'], h['can_sign']), ('owner', None, True))

    def test_owner_set_in_process_table(self):
        boss = User.objects.create_superuser('boss', password='x')
        self.client.force_login(boss)
        d = self.client.get('/api/core/processes/').json()
        self.assertIn({'value': self.owner.pk, 'label': 'owner'}, d['options']['owner'])
        row = next(r for r in d['rows'] if r['code'] == 'P10')
        res = self.client.put('/api/core/processes/', {'rows': [{**row, 'owner': self.owner.pk}], 'version': d['version']},
                              content_type='application/json')
        self.assertEqual(res.status_code, 200)
        self.p10.refresh_from_db()
        self.assertEqual(self.p10.owner, self.owner)
