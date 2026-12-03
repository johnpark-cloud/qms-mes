"""품질 KPI와 공급자·고객 성적표 계산. 화면(views.kpi, views.suppliers)과 테스트가 함께 쓴다."""
import datetime
from collections import defaultdict
from decimal import Decimal

from django.db.models import Count, Max, Sum
from django.utils import timezone

from core.models import Lot, Nonconformance, Partner, PurchaseOrderLine, Shipment, WorkResult, is_approver

from .models import AuditFinding, CustomerClaim, CustomerSatisfaction, Inspection, InspectionSpec, InternalAudit, QualityCost, Scar

# 부서 = 역할 그룹 묶음. 부서를 늘릴 때 여기에 그룹을 더한다(예: '생산': ('생산팀',)).
DEPARTMENTS = {'품질': ('품질엔지니어', '품질팀장', '검사원')}
# KPI 영역 → 볼 수 있는 부서. quality = PPM·1회 합격률(FPY)·8D·실패비용·부적합 유형 파레토, yield = 공정별 수율
KPI_DEPARTMENTS = {'quality': ('품질',), 'yield': ('품질', '생산')}


def can_see(user, area):
    """소속 부서의 KPI만 본다. 품질팀장·시스템 관리자는 모든 부서 KPI를 본다(작은 조직은 타부서 품질 업무도 품질이 맡는다)."""
    if is_approver(user):
        return True
    groups = {g for dept in KPI_DEPARTMENTS[area] for g in DEPARTMENTS.get(dept, ())}
    return user.groups.filter(name__in=groups).exists()


def month_starts(months, today=None):
    """최근 months개월의 월초(현지 시각, 오래된 달부터)."""
    today = today or timezone.localdate()
    y, m = today.year, today.month
    out = []
    for _ in range(months):
        out.append(datetime.date(y, m, 1))
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    return out[::-1]


def _aware(d):
    return timezone.make_aware(datetime.datetime.combine(d, datetime.time()))


def _ppm(bad, total):
    return float(bad) / float(total) * 1e6 if total else None


def _first_pass():
    """(LOT, 검사구분)별 첫 판정 검사 → {월초: [합격 여부...]}."""
    # shortcut: 전체 판정 이력을 한 번에 읽는다, 검사가 수십만 건을 넘으면 기간으로 잘라 집계
    seen, by_month = set(), defaultdict(list)
    for lot_id, itype, at, result in (Inspection.objects.exclude(result='')
                                      .order_by('inspected_at', 'pk')
                                      .values_list('lot_id', 'spec__inspection_type', 'inspected_at', 'result')):
        if (lot_id, itype) in seen:
            continue
        seen.add((lot_id, itype))
        by_month[timezone.localtime(at).date().replace(day=1)].append(result == Inspection.PASS)
    return by_month


def _containment_on_time(claim):
    """D3 봉쇄 조치가 기한 안에 처음 기록됐는가. 기한 전이고 아직 미기록이면 None(집계 제외)."""
    first = (claim.history.exclude(d3_containment='').order_by('history_date').values_list('history_date', flat=True).first())
    if first:
        return first <= claim.containment_due
    return False if timezone.now() > claim.containment_due else None


def otd(shipments):
    """납기 준수율(%) = 납기 안에 나간 출하 ÷ 납기를 아는 출하. (준수율, 집계 건수). 집계할 출하가 없으면 (None, 0)."""
    judged = [s.on_time for s in shipments if s.on_time is not None]
    return (100 * sum(judged) / len(judged) if judged else None), len(judged)


def monthly(months=6, today=None):
    starts = month_starts(months, today)
    fpy = _first_pass()
    rows = []
    for i, start in enumerate(starts):
        end = starts[i + 1] if i + 1 < len(starts) else (start + datetime.timedelta(days=32)).replace(day=1)
        lo, hi = _aware(start), _aware(end)
        ships = Shipment.objects.filter(shipped_at__gte=lo, shipped_at__lt=hi).select_related('lot__work_order')
        shipped = ships.aggregate(s=Sum('qty'))['s'] or 0
        claims = list(CustomerClaim.objects.filter(received_at__gte=lo, received_at__lt=hi))
        claim_qty = sum((c.defect_qty for c in claims), Decimal(0))
        on_time = [x for x in map(_containment_on_time, claims) if x is not None]
        passes = fpy.get(start, [])
        rows.append({
            'month': start,
            'shipped': shipped,
            'claims': len(claims),
            'ppm': _ppm(claim_qty, shipped),
            'fpy': 100 * sum(passes) / len(passes) if passes else None,
            'copq': Nonconformance.objects.filter(detected_at__gte=lo, detected_at__lt=hi).aggregate(s=Sum('cost'))['s'] or 0,
            'd3_on_time': 100 * sum(on_time) / len(on_time) if on_time else None,
            'otd': otd(ships)[0],
        })
    return rows


def quality_costs(months=6, today=None):
    """월별 품질비용(PAF). 내부 실패 = 부적합 실패비용 + 기타 내부 실패. 실패비용 비율 = 실패 ÷ 합계(%)."""
    starts = month_starts(months, today)
    rows = []
    for i, start in enumerate(starts):
        end = starts[i + 1] if i + 1 < len(starts) else (start + datetime.timedelta(days=32)).replace(day=1)
        by = dict(QualityCost.objects.filter(occurred_on__gte=start, occurred_on__lt=end).values_list('kind').annotate(s=Sum('amount')))
        g = lambda k: by.get(k) or Decimal(0)
        nc = Nonconformance.objects.filter(detected_at__gte=_aware(start), detected_at__lt=_aware(end)).aggregate(s=Sum('cost'))['s'] or Decimal(0)
        internal = nc + g(QualityCost.INTERNAL)
        external = g(QualityCost.CLAIM) + g(QualityCost.FREIGHT) + g(QualityCost.EXTERNAL)
        total = g(QualityCost.PREVENTION) + g(QualityCost.APPRAISAL) + internal + external
        rows.append({'month': start, 'prevention': g(QualityCost.PREVENTION), 'appraisal': g(QualityCost.APPRAISAL),
                     'internal_nc': nc, 'internal': internal, 'claim': g(QualityCost.CLAIM), 'freight': g(QualityCost.FREIGHT),
                     'external': external, 'total': total,
                     'failure_share': float(internal + external) / float(total) * 100 if total else None})
    return rows


def value(key, month):
    """그 달(월초) KPI 한 값(monthly 행 키). 값이 없으면 None."""
    return monthly(1, month)[0][key]


def pareto(months=6):
    since = _aware(month_starts(months)[0])
    data = (Nonconformance.objects.filter(detected_at__gte=since).exclude(defect_type='')
            .values('defect_type').annotate(qty=Sum('defect_qty'), n=Count('id')).order_by('-qty', '-n'))
    total = sum(d['qty'] for d in data) or 0
    cum, out = 0, []
    for d in data:
        cum += d['qty']
        out.append({**d, 'share': float(d['qty']) / float(total) * 100 if total else 0,
                    'cum': float(cum) / float(total) * 100 if total else 0})
    return out


def process_yield(months=6):
    """공정별 수율 = 양품 ÷ 투입 (작업 실적 기준)."""
    since = _aware(month_starts(months)[0])
    data = (WorkResult.objects.filter(started_at__gte=since)
            .values('step__process__code', 'step__process__name')
            .annotate(inp=Sum('input_qty'), good=Sum('good_qty'), bad=Sum('defect_qty'), n=Count('id'))
            .order_by('step__process__code'))
    return [{'process': f"{d['step__process__code']} {d['step__process__name']}", 'n': d['n'], 'input': d['inp'],
             'good': d['good'], 'defect': d['bad'], 'yield': 100 * float(d['good']) / float(d['inp']) if d['inp'] else None}
            for d in data]


# 제안 등급: 위에서부터 모든 조건을 만족하는 첫 등급(값이 없는 지표는 통과로 본다), 아무것도 못 맞추면 D.
# (등급, 수입검사 불합격률 % 이하, PPM 이하, SCAR 기한 내 회신율 % 이상, 납기 준수율 % 이상)
GRADE_BANDS = (('A', 1, 100, 90, 95), ('B', 3, 500, 80, 90), ('C', 10, 2000, 0, 80))


def suggest_grade(row):
    """공급자 성적표 한 줄 → 제안 등급(A~D). 수입검사·PPM·SCAR·납기 자료가 하나도 없으면 None."""
    fail, ppm, on_time, otd_rate = row['fail_rate'], row['ppm'], row['scar_on_time'], row.get('otd')
    if not row['inspections'] and ppm is None and on_time is None and otd_rate is None:
        return None
    for grade, max_fail, max_ppm, min_on_time, min_otd in GRADE_BANDS:
        if ((fail is None or fail <= max_fail) and (ppm is None or ppm <= max_ppm)
                and (on_time is None or on_time >= min_on_time) and (otd_rate is None or otd_rate >= min_otd)):
            return grade
    return 'D'


def supplier_delivery(name, since, today):
    """공급자 납기 준수(SCM): 기간 안 납기인 발주 줄(취소 제외) 중 다 받았거나 납기가 지난 줄을 판정한다.
    준수 = 납기일까지 발주 수량을 다 받음(마지막 입고 LOT 날짜 ≤ 납기). (준수율, 판정 줄 수, 지금 납기 지난 미입고 줄 수)."""
    lines = (PurchaseOrderLine.objects.filter(order__supplier__name=name, order__cancelled_on__isnull=True,
                                              due_on__gte=since.date())
             .annotate(got=Sum('lots__qty'), last=Max('lots__created_at')))
    full = lambda ln: (ln.got or 0) >= ln.qty
    judged = [ln for ln in lines if full(ln) or ln.due_on < today]
    on_time = [ln for ln in judged if full(ln) and timezone.localdate(ln.last) <= ln.due_on]
    late_open = PurchaseOrderLine.open_lines().filter(order__supplier__name=name, due_on__lt=today).count()
    return (100 * len(on_time) / len(judged) if judged else None), len(judged), late_open


def suppliers(months=6):
    since = _aware(month_starts(months)[0])
    names = set(Lot.objects.exclude(supplier='').values_list('supplier', flat=True))
    names |= set(Scar.objects.values_list('supplier', flat=True))
    names |= set(PurchaseOrderLine.objects.filter(order__cancelled_on__isnull=True, due_on__gte=since.date())
                 .values_list('order__supplier__name', flat=True))
    today = timezone.localdate()
    out = []
    for name in sorted(names):
        lots = Lot.objects.filter(supplier=name, created_at__gte=since)
        insp = Inspection.objects.filter(lot__supplier=name, spec__inspection_type=InspectionSpec.INCOMING,
                                         inspected_at__gte=since).exclude(result='')
        n_insp, n_fail = insp.count(), insp.filter(result=Inspection.FAIL).count()
        received = lots.aggregate(s=Sum('qty'))['s'] or 0
        bad = Nonconformance.objects.filter(lot__supplier=name, detected_at__gte=since).aggregate(s=Sum('defect_qty'))['s'] or 0
        scars = Scar.objects.filter(supplier=name, issued_at__gte=since.date())
        judged = [s for s in scars if s.responded_at or s.response_due < today]
        on_time = [s for s in judged if s.responded_at and s.responded_at <= s.response_due]
        out.append({
            'name': name, 'lots': lots.count(), 'received': received,
            'inspections': n_insp, 'fail_rate': 100 * n_fail / n_insp if n_insp else None,
            'ppm': _ppm(bad, received), 'scars': scars.count(),
            'scar_on_time': 100 * len(on_time) / len(judged) if judged else None,
        })
        out[-1]['otd'], out[-1]['otd_n'], out[-1]['po_late'] = supplier_delivery(name, since, today)
        partner = Partner.objects.filter(name=name, is_supplier=True).first()
        audits = InternalAudit.objects.filter(kind='SUPPLIER', supplier__name=name)
        out[-1]['audit_on'] = audits.filter(performed_at__isnull=False).aggregate(m=Max('performed_at'))['m']
        out[-1]['audit_open'] = AuditFinding.objects.filter(audit__in=audits.filter(closed_at__isnull=True),
                                                             grade__in=AuditFinding.NEEDS_CAPA, capa__isnull=True).count()
        out[-1].update(partner=partner and partner.pk, grade=partner.grade if partner else '',
                       status=partner.get_status_display() if partner else '', suggested=suggest_grade(out[-1]))
    return out


def customers(months=6):
    """고객 성적표(IATF 9.1.2.1): 고객사 이름별 출하·납기 준수율·특별 운송·클레임·PPM·최근 만족도 점수."""
    since = _aware(month_starts(months)[0])
    ships = Shipment.objects.filter(shipped_at__gte=since).select_related('lot__work_order')
    claims = CustomerClaim.objects.filter(received_at__gte=since)
    by_ship, by_claim = defaultdict(list), defaultdict(list)
    for s in ships:
        by_ship[s.customer].append(s)
    for c in claims:
        by_claim[c.customer].append(c)
    out = []
    for name in sorted(set(by_ship) | set(by_claim)):
        rows = by_ship[name]
        shipped = sum((s.qty for s in rows), Decimal(0))
        rate, n = otd(rows)
        partner = Partner.objects.filter(name=name, is_customer=True).first()
        latest = CustomerSatisfaction.objects.filter(partner=partner).first() if partner else None
        out.append({
            'name': name, 'partner': partner and partner.pk, 'shipments': len(rows), 'shipped': shipped,
            'otd': rate, 'otd_n': n, 'premium': sum(s.premium_freight for s in rows), 'claims': len(by_claim[name]),
            'ppm': _ppm(sum((c.defect_qty for c in by_claim[name]), Decimal(0)), shipped),
            'satisfaction': latest and latest.score, 'surveyed_on': latest and latest.surveyed_on,
        })
    return out
