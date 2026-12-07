"""공정 현황: 생산 중인 품목의 공정별 실적과 그 공정 검사 특성의 SPC 상태를 한 화면에 모은다."""
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase

from core.models import Process, RoutingStep, WorkOrder, WorkResult
from qms.models import ControlPlan, ControlPlanLine
from qms import tests as base  # 모듈로 가져와 QmsTest가 여기서 다시 돌지 않게

URL = '/api/qms/process-monitor/'


class ProcessMonitorTest(TestCase):
    setUp_base = base.QmsTest.setUp
    new_lot = base.QmsTest.new_lot
    inspect = base.QmsTest.inspect

    def setUp(self):
        self.setUp_base()
        self.p10 = Process.objects.create(code='P10', name='코팅')
        self.p20 = Process.objects.create(code='P20', name='건조')
        self.s10 = RoutingStep.objects.create(item=self.raw_item, seq=10, process=self.p10)
        RoutingStep.objects.create(item=self.raw_item, seq=20, process=self.p20)
        plan = ControlPlan.objects.create(item=self.raw_item)
        line = ControlPlanLine.objects.create(plan=plan, process=self.p10, characteristic='두께')
        type(self.thk).objects.filter(pk=self.thk.pk).update(plan_line=line)  # 승인 잠금을 피해 연결만 한다
        self.wo = WorkOrder.objects.create(number='WO-1', item=self.raw_item, planned_qty=100, status=WorkOrder.RUNNING)
        WorkResult.objects.create(work_order=self.wo, step=self.s10, lot=self.raw, input_qty=10, good_qty=9, defect_qty=1)
        self.client.force_login(self.lead)

    def board(self):
        r = self.client.get(URL)
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()['items']

    def test_steps_in_order_with_results_and_chars(self):
        for v in ('10.0', '10.02') * 7:
            self.inspect(v, lot=self.new_lot())
        [item] = self.board()
        self.assertEqual(item['code'], 'R1')
        self.assertEqual([o['number'] for o in item['orders']], ['WO-1'])
        s10, s20 = item['steps']
        self.assertEqual((s10['seq'], s10['process'], s10['input'], s10['good'], s10['defect']), (10, 'P10 코팅', 10, 9, 1))
        self.assertEqual(s10['defect_rate'], 10.0)
        self.assertEqual(s10['last']['lot'], 'RAW-1')
        self.assertEqual(s20['input'], 0)
        self.assertIsNone(s20['last'])
        [thk] = s10['chars']
        self.assertEqual((thk['id'], thk['status']), (self.thk.pk, 'stable'))
        self.assertEqual(len(thk['points']), 14)
        self.assertEqual(thk['last'], 10.02)
        self.assertEqual([c['name'] for c in item['other_chars']], ['외관'])  # 공정 미지정·계량값 없는 특성도 보인다
        self.assertEqual(item['other_chars'][0]['status'], 'nodata')

    def test_alarm_status_and_too_few_points(self):
        self.assertEqual(self.board()[0]['steps'][0]['chars'][0]['status'], 'nodata')  # 측정 없음
        for v in ('10.0', '10.02') * 7:
            self.inspect(v, lot=self.new_lot())
        self.inspect('10.45', lot=self.new_lot())  # 관리한계 이탈(규격 안)
        thk = self.board()[0]['steps'][0]['chars'][0]
        self.assertEqual(thk['status'], 'alarm')
        self.assertTrue(thk['alarms'])

    def test_only_running_orders_and_permission(self):
        self.wo.status = WorkOrder.DONE
        self.wo.save()
        self.assertEqual(self.board(), [])
        self.client.force_login(User.objects.create_user('plain', is_staff=True))
        self.assertEqual(self.client.get(URL).status_code, 403)


class ProcessStepDetailTest(TestCase):
    """공정 카드를 누르면 그 공정의 최근 실적·특성별 측정값·검사·부적합을 본다."""
    setUp_base, new_lot, inspect, setUp = (ProcessMonitorTest.setUp_base, ProcessMonitorTest.new_lot,
                                           ProcessMonitorTest.inspect, ProcessMonitorTest.setUp)

    def url(self, seq=10):
        return f'{URL}{self.raw_item.pk}/{seq}/'

    def test_results_chars_inspections_ncs_of_step(self):
        from core.models import Nonconformance
        for v in ('10.0', '10.02') * 7:
            self.inspect(v, lot=self.new_lot())
        fail = self.inspect('11.0')  # RAW-1(이 공정 실적 LOT) 불합격 → 부적합 자동 등록
        other = Nonconformance.objects.create(lot=self.new_lot(), process=self.p10, description='코팅 들뜸')
        r = self.client.get(self.url())
        self.assertEqual(r.status_code, 200, r.content)
        d = r.json()
        self.assertEqual((d['seq'], d['process'], d['item']['code']), (10, 'P10 코팅', 'R1'))
        [res] = d['results']
        self.assertEqual((res['wo'], res['lot'], res['input'], res['good'], res['defect']), ('WO-1', 'RAW-1', 10, 9, 1))
        [thk] = d['chars']
        self.assertEqual(thk['name'], '두께')
        self.assertEqual(thk['recent'][0]['values'], [11.0])  # 최근 측정이 먼저
        self.assertEqual(thk['recent'][0]['lot'], 'RAW-1')
        self.assertEqual([i['id'] for i in d['inspections']], [fail.pk])  # 이 공정을 거친 LOT의 검사만
        self.assertEqual({n['id'] for n in d['ncs']}, {fail.nonconformance_id, other.pk})

    def test_unknown_step_404_and_permission(self):
        self.assertEqual(self.client.get(self.url(99)).status_code, 404)
        self.client.force_login(User.objects.create_user('plain', is_staff=True))
        self.assertEqual(self.client.get(self.url()).status_code, 403)
