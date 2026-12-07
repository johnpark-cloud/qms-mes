"""G1 초도품 검사(FAI, AS9102): 자동 번호, 부분 FAI 기준, 결과 계산, 승인 조건·잠금, 계측기 교정, 불합격 → 부적합·LOT 보류, 검사기준 특성 불러오기."""
import datetime
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from core import rules
from core.models import Item, Lot, Nonconformance, WorkOrder
from qms.models import Characteristic, FaiCharacteristic, FaiMaterial, FaiReport, Gauge, InspectionSpec


class FaiTest(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.root = User.objects.create_superuser('root', password='pw')
        self.item = Item.objects.create(code='F1', name='브래킷', item_type=Item.FINISHED)
        self.lot = Lot.objects.create(number='FL-1', item=self.item,
                                      work_order=WorkOrder.objects.create(number='WO-1', item=self.item, planned_qty=10))
        self.gauge = Gauge.objects.create(number='G-1', name='캘리퍼스', last_calibrated=self.today)

    def report(self, **kw):
        return FaiReport.objects.create(**{'item': self.item, 'lot': self.lot, 'reason': 'NEW', 'kind': 'FULL'} | kw)

    def char(self, fai, no=1, **kw):
        return FaiCharacteristic.objects.create(**{'fai': fai, 'char_no': no, 'requirement': '길이 10±0.1'} | kw)

    def approved(self, fai):
        self.char(fai, result_value='10.0', lsl=Decimal('9.9'), usl=Decimal('10.1'))
        rules.approve(fai, self.root, 'pw')
        return fai

    def test_number_auto(self):
        a, b = self.report(), self.report()
        prefix = timezone.localtime().strftime('FAI-%y%m%d-')
        self.assertEqual((a.number, b.number), (f'{prefix}001', f'{prefix}002'))

    def test_partial_needs_approved_baseline_of_same_item(self):
        with self.assertRaisesMessage(ValidationError, '기준 FAI'):
            self.report(kind='PARTIAL')
        draft = self.report()
        with self.assertRaisesMessage(ValidationError, '승인된'):
            self.report(kind='PARTIAL', baseline=draft)
        other = Item.objects.create(code='F2', name='다른 품목', item_type=Item.FINISHED)
        foreign = self.approved(FaiReport.objects.create(item=other, lot=self.lot, reason='NEW', kind='FULL'))
        with self.assertRaisesMessage(ValidationError, '같은 품목'):
            self.report(kind='PARTIAL', baseline=foreign)
        base = self.approved(self.report())
        self.assertEqual(self.report(kind='PARTIAL', baseline=base).baseline, base)

    def test_result_computed(self):
        fai = self.report()
        self.assertEqual(fai.result, '')
        c = self.char(fai, result_value='10.05', lsl=Decimal('9.9'), usl=Decimal('10.1'))
        self.assertTrue(c.ok)  # 규격과 숫자 측정값이 있으면 자동 판정
        self.assertEqual(fai.result, 'PASS')
        self.char(fai, 2, requirement='외관 찍힘 없음')  # 판정 없음 → 아직 결과 없음
        self.assertEqual(fai.result, '')
        self.char(fai, 3, result_value='10.3', lsl=Decimal('9.9'), usl=Decimal('10.1'))
        self.assertEqual(fai.result, 'FAIL')

    def test_approval_needs_all_characteristics_judged(self):
        fai = self.report()
        with self.assertRaisesMessage(ValidationError, '특성'):
            rules.approve(fai, self.root, 'pw')
        self.char(fai, requirement='외관')
        with self.assertRaisesMessage(ValidationError, '판정'):
            rules.approve(fai, self.root, 'pw')
        fai.refresh_from_db()
        self.assertIsNone(fai.approved_at)

    def test_locked_after_approval_including_children(self):
        fai = self.approved(self.report())
        fai.note = '고침'
        with self.assertRaises(ValidationError):
            fai.save()
        with self.assertRaisesMessage(ValidationError, '승인'):
            self.char(fai, 2)
        c = fai.characteristics.get()
        c.location = 'A1'
        with self.assertRaisesMessage(ValidationError, '승인'):
            c.save()
        with self.assertRaisesMessage(ValidationError, '승인'):
            c.delete()
        with self.assertRaisesMessage(ValidationError, '승인'):
            FaiMaterial.objects.create(fai=fai, kind='MATERIAL', name='알루미늄 6061')

    def test_expired_gauge_refused(self):
        self.gauge.last_calibrated = self.today - datetime.timedelta(days=400)
        self.gauge.save()
        fai = self.report()
        with self.assertRaisesMessage(ValidationError, '교정 기한'):
            self.char(fai, gauge=self.gauge, result_value='10')

    def test_failed_characteristic_creates_one_nc_and_holds_lot(self):
        fai = self.report()
        c = self.char(fai, result_value='10.3', lsl=Decimal('9.9'), usl=Decimal('10.1'))
        self.assertFalse(c.ok)
        self.assertIsNotNone(c.nonconformance)
        self.assertEqual(c.nonconformance.lot, self.lot)
        self.assertTrue(self.lot.on_hold)
        c.location = 'B2'
        c.save()  # 다시 저장해도 부적합은 하나
        self.assertEqual(Nonconformance.objects.count(), 1)

    def test_load_from_spec(self):
        spec = InspectionSpec.objects.create(item=self.item, inspection_type=InspectionSpec.OUTGOING)
        Characteristic.objects.create(spec=spec, name='길이', lsl=Decimal('9.9'), usl=Decimal('10.1'), unit='mm', special='CC')
        Characteristic.objects.create(spec=spec, name='외관')
        spec.approved_at = timezone.now()
        spec.save()
        fai = self.report()
        fai.load_spec_characteristics()
        rows = list(fai.characteristics.order_by('char_no'))
        self.assertEqual([r.char_no for r in rows], [1, 2])
        self.assertEqual((rows[0].requirement, rows[0].lsl, rows[0].designator), ('길이 9.9 ~ 10.1 mm', Decimal('9.9'), 'KC'))
        self.assertEqual((rows[1].requirement, rows[1].designator, rows[1].characteristic.name), ('외관 OK/NG', '', '외관'))
        with self.assertRaisesMessage(ValidationError, '이미'):
            fai.load_spec_characteristics()
        # 기록 화면 버튼(서버 동작)
        api = APIClient()
        api.force_authenticate(self.root)
        fresh = self.report()
        r = api.post(f'/api/records/qms.faireport/{fresh.pk}/action/load_spec_characteristics/', {}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(fresh.characteristics.count(), 2)
        self.assertEqual(api.post(f'/api/records/qms.faireport/{fresh.pk}/action/delete/', {}, format='json').status_code, 404)


class FaiInlineTest(TestCase):
    """양식 3 표 바로 입력: 측정 결과·판정·계측기를 여러 줄 한 번에 저장(모두 저장되거나 하나도 안 됨)."""
    report, char = FaiTest.report, FaiTest.char

    def setUp(self):
        FaiTest.setUp(self)
        self.api = APIClient()
        self.api.force_authenticate(self.root)
        self.fai = self.report()
        self.c1 = self.char(self.fai, 1, lsl=Decimal('9.9'), usl=Decimal('10.1'))
        self.c2 = self.char(self.fai, 2, requirement='외관 찍힘 없음')

    def url(self):
        return f'/api/records/qms.faireport/{self.fai.pk}/children/characteristics/'

    def table(self):
        d = self.api.get(f'/api/records/qms.faireport/{self.fai.pk}/').json()
        return next(c for c in d['children'] if c['key'] == 'characteristics')

    def rows(self, *changes):
        by = {r['id']: r for r in self.table()['rows']}
        return {'rows': [{'id': pk, 'version': by[pk]['version'], 'values': v} for pk, v in changes]}

    def test_detail_offers_inline_fields(self):
        t = self.table()
        self.assertEqual([e['key'] for e in t['inline']], ['result_value', 'ok', 'gauge'])
        self.assertIn(str(self.gauge.pk), [c['value'] for c in t['inline'][2]['choices']])
        self.assertEqual(t['rows'][0]['values'], {'result_value': '', 'ok': None, 'gauge': None})

    def test_save_many_rows_at_once(self):
        r = self.api.post(self.url(), self.rows((self.c1.pk, {'result_value': '10.0', 'gauge': str(self.gauge.pk)}),
                                                (self.c2.pk, {'ok': True})), format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.c1.refresh_from_db()
        self.c2.refresh_from_db()
        self.assertEqual((self.c1.result_value, self.c1.ok, self.c1.gauge), ('10.0', True, self.gauge))
        self.assertTrue(self.c2.ok)
        self.assertEqual(self.fai.result, 'PASS')

    def test_one_bad_row_saves_nothing(self):
        self.gauge.last_calibrated = self.today - datetime.timedelta(days=400)
        self.gauge.save()
        r = self.api.post(self.url(), self.rows((self.c2.pk, {'ok': True}),
                                                (self.c1.pk, {'result_value': '10.5', 'gauge': str(self.gauge.pk)})), format='json')
        self.assertEqual(r.status_code, 400, r.content)
        self.assertIn(str(self.c1.pk), r.json()['rows'])
        self.c2.refresh_from_db()
        self.assertIsNone(self.c2.ok)
        self.assertFalse(Nonconformance.objects.exists())

    def test_fail_creates_nc(self):
        r = self.api.post(self.url(), self.rows((self.c1.pk, {'result_value': '10.5'})), format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.c1.refresh_from_db()
        self.assertIs(self.c1.ok, False)
        self.assertIsNotNone(self.c1.nonconformance)

    def test_only_inline_fields(self):
        r = self.api.post(self.url(), self.rows((self.c1.pk, {'requirement': '바꿈'})), format='json')
        self.assertEqual(r.status_code, 400)

    def test_stale_version_refused(self):
        body = self.rows((self.c2.pk, {'ok': True}), (self.c1.pk, {'result_value': '10.0'}))
        self.char(self.fai, 3)  # 다른 줄 추가는 상관없다
        FaiCharacteristic.objects.get(pk=self.c1.pk).save()  # 이 줄을 누가 먼저 고침
        self.assertEqual(self.api.post(self.url(), body, format='json').status_code, 409)
        self.c2.refresh_from_db()
        self.assertIsNone(self.c2.ok)  # 앞줄도 저장 안 됨

    def test_row_of_other_report_refused(self):
        other = self.char(self.report(), 1)
        r = self.api.post(self.url(), {'rows': [{'id': other.pk, 'version': 0, 'values': {'ok': True}}]}, format='json')
        self.assertEqual(r.status_code, 404)

    def test_locked_parent_refused(self):
        self.c1.result_value = '10.0'
        self.c1.save()
        self.c2.ok = True
        self.c2.save()
        rules.approve(self.fai, self.root, 'pw')
        self.assertNotIn('inline', self.table())
        r = self.api.post(self.url(), {'rows': [{'id': self.c2.pk, 'version': 0, 'values': {'ok': False}}]}, format='json')
        self.assertEqual(r.status_code, 409)

    def test_needs_change_permission(self):
        viewer = User.objects.create_user('v', password='pw', is_staff=True)
        from django.contrib.auth.models import Permission
        viewer.user_permissions.add(*Permission.objects.filter(codename__in=['view_faireport', 'view_faicharacteristic']))
        api = APIClient()
        api.force_authenticate(viewer)
        r = api.get(f'/api/records/qms.faireport/{self.fai.pk}/')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertNotIn('inline', r.json()['children'][1])
        body = self.rows((self.c2.pk, {'ok': True}))
        self.assertEqual(api.post(self.url(), body, format='json').status_code, 403)
