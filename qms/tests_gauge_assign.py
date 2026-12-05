"""검사 입력: 검사항목의 계측기 종류에 맞는, 교정 기한 안의 계측기를 자동으로 고른다."""
import datetime
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from core.models import Item, Lot
from qms.models import Characteristic, ControlPlan, ControlPlanLine, Gauge, Inspection, InspectionSpec
from qms.rules import new_spec_revision, save_spec, submit_inspection


def rng(lo, hi, unit='mm', param=''):
    return {'param': param, 'min': str(lo), 'max': str(hi), 'unit': unit, 'resolution': ''}


class GaugeAssignBase(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('insp', password='x', is_staff=True)
        self.user.groups.add(Group.objects.get(name='검사원'))
        lead = User.objects.create_user('lead', password='x', is_staff=True)
        item = Item.objects.create(code='D-1', name='강판', item_type=Item.RAW)
        self.spec = InspectionSpec.objects.create(item=item, inspection_type=InspectionSpec.INCOMING)
        plan = ControlPlan.objects.create(item=item)
        line = ControlPlanLine.objects.create(plan=plan, characteristic='폭', method='버니어캘리퍼스')
        self.thk = Characteristic.objects.create(spec=self.spec, name='두께', lsl=Decimal('9.9'), usl=Decimal('10.1'),
                                                 unit='mm', gauge_kind='마이크로미터')
        self.width = Characteristic.objects.create(spec=self.spec, name='폭', lsl=Decimal('99'), usl=Decimal('101'),
                                                   unit='mm', plan_line=line)  # 종류가 비면 관리계획서 측정방법
        self.hole = Characteristic.objects.create(spec=self.spec, name='구멍', lsl=Decimal('5'), usl=Decimal('6'),
                                                  unit='mm', gauge_kind='핀게이지')  # 맞는 계측기 없음
        self.look = Characteristic.objects.create(spec=self.spec, name='외관', gauge_kind='마이크로미터')  # 계수형
        self.spec.approved_by, self.spec.approved_at = lead, timezone.now()
        self.spec.save()
        today = timezone.localdate()
        Gauge.objects.create(number='G-00', name='낡은 마이크로미터', last_calibrated=today - datetime.timedelta(days=400))
        Gauge.objects.create(number='G-01', name='중지 마이크로미터', last_calibrated=today, active=False)
        self.micro = Gauge.objects.create(number='G-02', name='0-25mm', kind='외측 마이크로미터', last_calibrated=today)
        self.vernier = Gauge.objects.create(number='G-03', name='버니어캘리퍼스 150mm', last_calibrated=today)
        self.lot = Lot.objects.create(number='Q-1', item=item, supplier='성일철강', qty=Decimal('50'))

    def form(self):
        c = APIClient()
        c.force_login(self.user)
        return {x['name']: x for x in c.get(f'/api/qms/inspect/form/{self.lot.pk}/{self.spec.pk}/').json()['characteristics']}



class GaugeAssignTest(GaugeAssignBase):
    def test_form_assigns_usable_gauge_of_matching_kind(self):
        f = self.form()
        self.assertEqual(f['두께']['gauge'], self.micro.pk)  # 종류(외측 마이크로미터)에 '마이크로미터'가 들어 있다. 기한 지남·중지는 뺀다
        self.assertEqual(f['두께']['gauge_kind'], '마이크로미터')
        self.assertEqual(f['폭']['gauge'], self.vernier.pk)  # 계측기명에 들어 있어도 맞다
        self.assertEqual(f['폭']['gauge_kind'], '버니어캘리퍼스')
        self.assertIsNone(f['구멍']['gauge'])
        self.assertIsNone(f['외관']['gauge'])

    def test_form_explains_why_no_gauge_was_picked(self):
        f = self.form()
        self.assertEqual(f['두께']['gauge_note'], '')
        self.assertEqual(f['외관']['gauge_note'], '')
        self.assertEqual(f['구멍']['gauge_note'], '측정할 수 있는 계측기가 없습니다: 「핀게이지」 계측기가 대장에 없습니다.')
        self.vernier.ranges = [rng(0, 25)]
        self.vernier.save()
        self.assertIn('「버니어캘리퍼스」 계측기(G-03)의 측정 범위가 규격에 적합하지 않습니다', self.form()['폭']['gauge_note'])
        self.micro.delete()
        self.assertIn('「마이크로미터」 계측기(G-00·G-01)가 모두 교정 기한이 지났거나 사용 중지입니다', self.form()['두께']['gauge_note'])

    def test_kind_is_copied_to_new_revision_and_saved_from_grid(self):
        draft = new_spec_revision(self.spec)
        self.assertEqual(draft.characteristics.get(name='두께').gauge_kind, '마이크로미터')
        c = draft.characteristics.get(name='구멍')
        lead = User.objects.create_superuser('root', password='x')
        save_spec(draft, lead, {}, [{'id': c.pk, 'gauge_kind': '핀 게이지'}], None)
        c.refresh_from_db()
        self.assertEqual(c.gauge_kind, '핀 게이지')

    def test_range_picks_narrowest_gauge_covering_spec(self):
        """측정 범위(하한·상한)가 규격(LSL~USL)을 덮는 계측기 중 범위가 가장 좁은 것을 고른다. 범위 밖 계측기는 고르지 않는다."""
        today = timezone.localdate()
        Gauge.objects.filter(pk=self.micro.pk).update(ranges=[rng(25, 50)])  # 두께 9.9~10.1을 못 덮는다
        fit = Gauge.objects.create(number='G-04', name='마이크로미터', kind='외측 마이크로미터', last_calibrated=today, ranges=[rng(0, 25)])
        Gauge.objects.create(number='G-05', name='마이크로미터', kind='외측 마이크로미터', last_calibrated=today, ranges=[rng(0, 100)])  # 덮지만 더 넓다
        wide = Gauge.objects.create(number='G-06', name='핀게이지 세트', kind='핀게이지', last_calibrated=today,
                                    measuring_range='0-10mm')  # ranges가 비면 옛 표기(0-10mm)를 읽는다
        Gauge.objects.create(number='G-07', name='핀게이지 큰', kind='핀게이지', last_calibrated=today,
                             range_min=Decimal('10'), range_max=Decimal('20'))  # 옛 숫자 칸도 읽는다
        f = self.form()
        self.assertEqual(f['두께']['gauge'], fit.pk)
        self.assertEqual(f['구멍']['gauge'], wide.pk)
        self.assertEqual(f['폭']['gauge'], self.vernier.pk)  # 범위를 모르면 종류만으로 고른다


class GaugeRangeTest(GaugeAssignBase):
    """측정 범위(ranges): 규격을 못 덮는 계측기는 목록에서 빠지고, 판정에서도 거부된다."""

    def setUp(self):
        super().setUp()
        today = timezone.localdate()
        Gauge.objects.filter(pk=self.micro.pk).update(ranges=[rng(0, 25, param='길이')])
        self.micro.refresh_from_db()
        self.vernier.ranges = [rng(0, 150, param='길이')]
        self.vernier.save()
        self.multi = Gauge.objects.create(number='G-09', name='디지털 멀티미터', kind='멀티미터', last_calibrated=today, ranges=[
            rng(0, 1000, 'V', 'DC 전압'), rng(0, 750, 'V', 'AC 전압'), rng(0, 40, 'MΩ', '저항'), rng(0, 10, 'A', '전류')])

    def char(self, lsl, usl, unit):
        return Characteristic(name='항목', lsl=Decimal(lsl), usl=Decimal(usl), unit=unit)

    def values(self):
        return {self.thk.pk: '10.0', self.width.pk: '100', self.hole.pk: '5.5', self.look.pk: 'OK'}

    def test_micrometer_0_25_cannot_measure_99_8_to_100_2(self):
        wide = self.char('99.8', '100.2', 'mm')
        self.assertIs(Gauge.objects.get(pk=self.micro.pk).fits(wide), False)
        self.assertIs(self.vernier.fits(wide), True)
        self.assertIs(Gauge.objects.get(pk=self.micro.pk).fits(self.char('9.9', '10.1', 'mm')), True)

    def test_unit_must_match_and_unknown_range_is_not_blocked(self):
        self.assertIs(self.vernier.fits(self.char('99', '101', 'V')), False)  # 단위가 다르면 못 잰다
        self.assertIs(self.vernier.fits(self.char('99', '101', 'MM')), True)  # 대소문자·공백은 같은 단위
        self.assertIs(self.vernier.fits(self.char('9900', '10100', 'μm')), True)  # μm 규격도 mm 범위로 환산해 본다
        self.assertIs(self.vernier.fits(self.char('9.9', '10.1', 'cm')), True)
        self.assertIs(self.vernier.fits(self.char('9.9', '10.1', 'm')), False)  # 10 m는 캘리퍼스 밖
        self.assertIsNone(Gauge(number='G-X', name='범위 미등록').fits(self.char('1', '2', 'mm')))  # 점진 도입: 막지 않는다
        self.assertIsNone(self.vernier.fits(Characteristic(name='한쪽', lsl=None, usl=None, unit='mm')))  # 규격 한계가 없으면 판단 못 한다

    def test_multimeter_has_one_row_per_parameter(self):
        self.assertTrue(self.multi.fits(self.char('22', '26', 'V')))  # DC 전압 0~1000 V
        self.assertTrue(self.multi.fits(self.char('9', '11', 'MΩ')))  # 저항 0~40 MΩ
        self.assertTrue(self.multi.fits(self.char('9', '11', 'kΩ')))  # 같은 기본 단위는 SI 접두어로 환산: 9~11 kΩ은 0~40 MΩ 안
        self.assertFalse(self.multi.fits(self.char('39', '41', 'MΩ')))
        self.assertTrue(self.multi.fits(self.char('9', '11', 'mV')))  # 0.009~0.011 V도 0~1000 V 안
        self.assertTrue(self.multi.fits(self.char('9', '11', 'mA')))
        self.assertFalse(self.multi.fits(self.char('9', '11', 'kA')))  # 9000 A는 0~10 A 밖
        self.assertFalse(self.multi.fits(self.char('1', '2000', 'V')))
        self.assertEqual(self.multi.ranges_text(), 'DC 전압 0~1000 V / AC 전압 0~750 V / 저항 0~40 MΩ / 전류 0~10 A')

    def test_form_lists_only_fitting_gauges(self):
        f = self.form()
        self.assertEqual([o['value'] for o in f['폭']['gauges']], [self.vernier.pk])  # 마이크로미터 0~25는 폭 99~101을 못 덮는다
        self.assertIn(self.micro.pk, [o['value'] for o in f['두께']['gauges']])
        self.assertTrue(all('범위 미등록' not in o['label'] for o in f['폭']['gauges']))
        self.assertEqual(f['외관']['gauges'], [])

    def test_submit_rejects_gauge_that_cannot_cover_spec(self):
        with self.assertRaisesMessage(ValidationError, '잴 수 없습니다'):
            submit_inspection(self.lot, self.spec, self.user, self.vernier, self.values(), gauges={self.width.pk: self.micro})
        self.assertFalse(Inspection.objects.exists())  # 하나라도 거부되면 전부 되돌린다
        insp = submit_inspection(self.lot, self.spec, self.user, self.vernier, self.values(), gauges={self.thk.pk: self.micro})
        self.assertEqual(insp.measurements.get(characteristic=self.thk).gauge, self.micro)  # 두께 9.9~10.1은 0~25 mm가 덮는다

    def test_ranges_are_validated_and_summarised(self):
        g = Gauge(number='G-10', name='측정기', last_calibrated=timezone.localdate(), ranges=[rng(0, 25), {'param': '', 'min': '', 'max': ''}])
        g.full_clean()
        self.assertEqual(g.ranges, [rng('0', '25')])  # 빈 줄은 버린다
        g.save()
        self.assertEqual(g.measuring_range, '0~25 mm')  # 목록·검색용 요약
        for bad in ([rng(30, 10)], [rng(0, 25, 'furlong')], [rng('x', 25)], [rng(0, 'inf')], 'x'):
            with self.assertRaises(ValidationError, msg=bad):
                Gauge(number='G-11', name='측정기', last_calibrated=timezone.localdate(), ranges=bad).full_clean()
