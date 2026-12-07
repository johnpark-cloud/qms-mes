"""분석 화면 API: 품질 KPI·공급자 평가·SPC 관리도. 숫자 계산은 qms/kpi.py·qms/spc.py(옛 서버 화면과 같은 함수)."""
from urllib.parse import urlencode

from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from core.api.permissions import require_perm
from core.models import ListColumns, Partner, RoutingStep
from core.relations import record_url
from qms import kpi, process_monitor, spc
from qms.models import Characteristic, QualityObjective


def _months(request):
    try:
        return min(max(int(request.query_params.get('months', 6)), 1), 36)
    except ValueError:
        return 6


def _num(v):
    return None if v is None else float(v)


KPI_TILES = ('ppm', 'fpy', 'otd', 'copq', 'd3_on_time')  # 그래프 칸으로 고를 수 있는 월별 지표(kpi.monthly 키)
DEFAULT_TILES = ['ppm', 'fpy', 'otd', 'copq']
TILES_LABEL = 'kpi.tiles'  # 사용자 화면 설정은 ListColumns에 둔다(기록 종류 대신 이 이름)


def _tiles(user):
    saved = ListColumns.objects.filter(user=user, label=TILES_LABEL).values_list('columns', flat=True).first()
    return DEFAULT_TILES if saved is None else [t for t in saved if t in KPI_TILES]


class KpiView(APIView):
    schema = None

    def post(self, request):
        """KPI 그래프 칸 고르기(사용자마다). tiles=null이면 기본으로."""
        require_perm(request.user, 'qms.view_customerclaim')
        tiles = request.data.get('tiles')
        if tiles is None:
            ListColumns.objects.filter(user=request.user, label=TILES_LABEL).delete()
        else:
            if not isinstance(tiles, list) or any(t not in KPI_TILES for t in tiles):
                raise ValidationError(f'고를 수 있는 지표: {", ".join(KPI_TILES)}')
            ListColumns.objects.update_or_create(user=request.user, label=TILES_LABEL, defaults={'columns': list(dict.fromkeys(tiles))})
        return Response({'tiles': _tiles(request.user)})

    def get(self, request):
        # 옛 화면(qms/views.py kpi_view)과 같은 권한: PPM·COPQ는 클레임·비용 자료라 클레임 보기 권한이 있어야 한다
        require_perm(request.user, 'qms.view_customerclaim')
        months = _months(request)
        show = {area: kpi.can_see(request.user, area) for area in kpi.KPI_DEPARTMENTS}  # 소속 부서 KPI만
        rows = [{'month': r['month'].strftime('%Y-%m'), 'shipped': _num(r['shipped']), 'claims': r['claims'], 'ppm': r['ppm'],
                 'fpy': r['fpy'], 'd3_on_time': r['d3_on_time'], 'otd': r['otd'], 'copq': _num(r['copq'])}
                for r in kpi.monthly(months)] if show['quality'] else []
        costs = [{k: (v.strftime('%Y-%m') if k == 'month' else v if k == 'failure_share' else _num(v)) for k, v in r.items()}
                 for r in kpi.quality_costs(months)] if show['quality'] else []
        pareto = [{'defect_type': p['defect_type'], 'n': p['n'], 'qty': _num(p['qty']), 'share': p['share'], 'cum': p['cum']}
                  for p in kpi.pareto(months)] if show['quality'] else []
        yields = [{**y, 'input': _num(y['input']), 'good': _num(y['good']), 'defect': _num(y['defect'])}
                  for y in kpi.process_yield(months)] if show['yield'] else []
        return Response({'months': months, 'show': show, 'rows': rows, 'costs': costs, 'pareto': pareto, 'yields': yields,
                         'objectives': _objectives(request.user), 'tiles': _tiles(request.user)})


def _objectives(user):
    """올해 품질목표(대시보드 그래프): 목표값·달성 기준·월 실적·상태. 품질목표 보기 권한이 없으면 빈 목록."""
    if not user.has_perm('qms.view_qualityobjective'):
        return []
    rows = []
    for o in QualityObjective.objects.filter(year=timezone.localdate().year).prefetch_related('results').order_by('pk'):
        series = [{'month': r.month.strftime('%Y-%m'), 'actual': _num(r.actual)} for r in o.results.all()]
        rows.append({'id': o.pk, 'title': o.title, 'metric': o.metric, 'target': _num(o.target), 'direction': o.direction,
                     'unit': o.unit, 'status': o.status, 'series': series, 'url': record_url(o)})
    return rows


class SuppliersView(APIView):
    schema = None

    def get(self, request):
        require_perm(request.user, 'qms.view_scar')
        months = _months(request)
        return Response({'months': months, 'rows': [{**r, 'received': _num(r['received'])} for r in kpi.suppliers(months)],
                         'can_grade': request.user.has_perm('core.change_partner')})


class CustomersView(APIView):
    """고객 성적표(IATF 9.1.2.1): 출하·납기 준수율·특별 운송·클레임·PPM·최근 만족도."""
    schema = None

    def get(self, request):
        require_perm(request.user, 'qms.view_customersatisfaction')
        months = _months(request)
        rows = [{**r, 'shipped': _num(r['shipped']), 'satisfaction': _num(r['satisfaction']),
                 'surveyed_on': r['surveyed_on'] and r['surveyed_on'].isoformat()} for r in kpi.customers(months)]
        return Response({'months': months, 'rows': rows})


class SupplierGradeView(APIView):
    """공급자 성적표의 「등급 반영」: 거래처 평가 등급·평가일을 고친다(변경 이력은 거래처 이력에 남는다)."""
    schema = None

    def post(self, request):
        require_perm(request.user, 'core.change_partner')
        grade = str(request.data.get('grade') or '')
        if grade not in dict(Partner.GRADE_CHOICES):
            return Response({'detail': '등급은 A·B·C·D 중 하나입니다.'}, status=400)
        partner = get_object_or_404(Partner, pk=request.data.get('partner'))
        if not partner.is_supplier:
            return Response({'detail': '공급자(자재·부품)인 거래처만 등급을 반영합니다.'}, status=400)
        partner.grade, partner.evaluated_on = grade, timezone.localdate()
        partner.full_clean()
        partner.save()
        return Response({'partner': partner.pk, 'grade': partner.grade, 'evaluated_on': partner.evaluated_on.isoformat()})


class SpcView(APIView):
    schema = None

    def get(self, request, pk):
        require_perm(request.user, 'qms.view_measurement')
        char = get_object_or_404(Characteristic.objects.select_related('spec__item'), pk=pk)
        out = {'title': f'SPC · {char.spec.item.code} {char.name}', 'name': char.name, 'item': char.spec.item.code,
               'lsl': _num(char.lsl), 'usl': _num(char.usl), 'unit': char.unit, 'special': char.special}
        try:
            res = spc.control_chart(char.spc_series(limit=100), char.lsl, char.usl)
        except ValueError as e:
            return Response({**out, 'error': str(e)})
        points = []
        for p in res['points']:
            insp = p['label']
            nc = '/app/nc-new?' + urlencode({'lot': insp.lot.number, 'origin': char.spec.inspection_type, 'description':
                                             f'SPC 경보 {char.name}: {", ".join(p["alarms"])} (검사 {insp.pk})'}) if p['alarms'] else None
            points.append({'inspection': insp.pk, 'lot': str(insp.lot), 'lot_id': insp.lot_id,
                           'inspected_at': insp.inspected_at.isoformat() if insp.inspected_at else None,
                           'xbar': _num(p['xbar']), 'r': _num(p['r']), 'alarms': p['alarms'], 'nc_url': nc})
        return Response({**out, 'kind': res['kind'], 'n': res['n'], 'sigma': _num(res['sigma']), 'cpk': _num(res['cpk']),
                         'limits': {k: _num(v) for k, v in res['limits'].items()}, 'points': points})


class ProcessMonitorView(APIView):
    """공정 현황: 진행 중 품목의 공정별 실적과 공정 검사 특성 SPC 상태(qms/process_monitor.py)."""
    schema = None

    def get(self, request):
        require_perm(request.user, 'core.view_workorder')
        return Response({'items': process_monitor.board(with_spc=request.user.has_perm('qms.view_measurement'))})


class ProcessStepView(APIView):
    """공정 현황 카드 상세: 한 공정의 최근 실적·특성 측정값·검사·부적합(qms/process_monitor.py step_detail)."""
    schema = None

    def get(self, request, item_id, seq):
        require_perm(request.user, 'core.view_workorder')
        step = get_object_or_404(RoutingStep.objects.select_related('item', 'process'), item_id=item_id, seq=seq)
        return Response(process_monitor.step_detail(step.item, step, request.user))
