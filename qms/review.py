"""경영검토 입력 자동 요약(ISO 9001 9.3.2 c·a). 등록할 때 한 번 글로 채우고, 그 뒤에는 사람이 고친다."""
import datetime

from django.utils import timezone

from core import modules
from core.models import Nonconformance, Partner, Shipment

from .kpi import otd
from .models import AuditFinding, Capa, CustomerClaim, CustomerSatisfaction, Gauge, Inspection, InternalAudit, ManagementReview, QualityObjective, Risk


def _aware(day, end=False):
    t = datetime.datetime.combine(day + datetime.timedelta(days=1) if end else day, datetime.time())
    return timezone.make_aware(t)


def performance(start, end):
    """검토 기간(start~end, 양 끝 포함)의 품질 성과 요약. 꺼진 모듈 줄은 뺀다. 미종결·기한 초과는 지금 기준."""
    since, until = _aware(start), _aware(end, end=True)
    judged = Inspection.objects.filter(inspected_at__gte=since, inspected_at__lt=until).exclude(result='')
    n, ok = judged.count(), judged.filter(result=Inspection.PASS).count()
    rate = f'({ok / n * 100:.1f}%)' if n else ''
    ncs = Nonconformance.objects.filter(detected_at__gte=since, detected_at__lt=until)
    lines = [f'검토 기간 {start} ~ {end}',
             f'· 검사: 판정 {n}건, 합격 {ok}건{rate}',
             f'· 부적합: 발생 {ncs.count()}건, 미종결 {Nonconformance.objects.filter(closed_at__isnull=True).count()}건(현재)']
    if modules.active('qms_claim'):
        claims = CustomerClaim.objects.filter(received_at__gte=since, received_at__lt=until)
        lines.append(f'· 고객 클레임: 접수 {claims.count()}건, 미종결 {CustomerClaim.objects.filter(closed_at__isnull=True).count()}건(현재)')
    if modules.active('qms_capa'):
        open_capas = list(Capa.objects.filter(closed_at__isnull=True))
        late = sum(c.status == '기한 초과' for c in open_capas)
        lines.append(f'· CAPA: 미종결 {len(open_capas)}건, 기한 초과 {late}건(현재)')
    if modules.active('qms_audit'):
        audits = InternalAudit.objects.filter(performed_at__gte=start, performed_at__lte=end)
        found = AuditFinding.objects.filter(audit__in=audits).count()
        lines.append(f'· 심사: 실시 {audits.count()}건, 발견사항 {found}건')
    watch = Partner.objects.filter(is_supplier=True, active=True, grade__in=Partner.WATCH_GRADES).count()
    lines.append(f'· 공급자: 평가 등급 C·D {watch}곳(현재)')
    if modules.active('qms_inspection'):
        today = timezone.localdate()
        late = sum(g.next_due < today for g in Gauge.objects.filter(active=True))
        lines.append(f'· 계측기: 교정 기한 지남 {late}대(현재)')
    if modules.active('qms_review'):
        lines += objectives(end.year)
    return '\n'.join(lines)


def customer_feedback(start, end):
    """검토 기간 고객 만족도·납기 준수율 요약(9.3.2 c 1, IATF 9.1.2.1). 고객만족 모듈이 꺼졌거나 자료가 없으면 빈 글."""
    if not modules.active('qms_customer'):
        return ''
    lines = []
    sats = list(CustomerSatisfaction.objects.filter(surveyed_on__gte=start, surveyed_on__lte=end).select_related('partner'))
    if sats:
        low = min(sats, key=lambda x: x.score)
        avg = sum(x.score for x in sats) / len(sats)
        lines.append(f'· 고객 만족도: 평가 {len(sats)}건, 평균 {avg:.1f}점 (최저 {low.partner.name} {_num(low.score)}점)')
    ships = list(Shipment.objects.filter(shipped_at__gte=_aware(start), shipped_at__lt=_aware(end, end=True))
                 .select_related('lot__work_order'))
    if ships:
        rate, n = otd(ships)
        late = f'{rate:.1f}% (납기 있는 출하 {n}건)' if rate is not None else '납기 자료 없음'
        lines.append(f'· 납기 준수율(OTD) {late}, 출하 {len(ships)}건, 특별 운송 {sum(s.premium_freight for s in ships)}건')
    return '\n'.join([f'검토 기간 {start} ~ {end}'] + lines) if lines else ''


def _num(d):
    return f'{d.normalize():f}'


def objectives(year):
    """그 해 품질목표 달성 현황(가장 최근 월 실적 기준)과 미달 목록. 목표가 없으면 빈 목록."""
    status = [(o, o.status) for o in QualityObjective.objects.filter(year=year)]
    if not status:
        return []
    count = {s: sum(x == s for _, x in status) for s in ('달성', '미달', '실적 없음')}
    lines = [f'· 품질목표({year}년): {len(status)}건 중 달성 {count["달성"]}, 미달 {count["미달"]}, '
             f'실적 없음 {count["실적 없음"]}']
    lines += [f'  · 미달: {o.title} (목표 {_num(o.target)}{o.unit} {o.get_direction_display()}, '
              f'실적 {_num(o.latest.actual)}{o.unit})' for o, s in status if s == '미달']
    return lines


def previous_actions(before):
    """직전 경영검토(검토일이 before보다 앞선 것)의 조치 사항 상태. 없으면 빈 글."""
    prev = ManagementReview.objects.filter(held_on__lt=before).order_by('-held_on', '-pk').first()
    acts = list(prev.actions.select_related('owner')) if prev else []
    if not acts:
        return ''
    done = sum(a.done_on is not None for a in acts)
    lines = [f'직전 검토({prev.held_on}) 조치 {len(acts)}건 중 완료 {done}건']
    lines += [f'· 미완료: {a.task} (담당 {a.owner.get_full_name() or a.owner.username}, 기한 {a.due_date})'
              for a in acts if a.done_on is None]
    return '\n'.join(lines)


def risks(start, end):
    """리스크·기회 등록부 요약(9.3.2 e): 진행 중 건수·높음·기한 지남(현재), 검토 기간에 완료한 건과 재평가 결과."""
    today = timezone.localdate()
    open_ = Risk.objects.filter(closed_on__isnull=True)
    open_risks = open_.filter(kind=Risk.RISK)
    high = open_risks.filter(score__gte=Risk.HIGH).count()
    late = open_.filter(due_date__lt=today).count()
    done = list(Risk.objects.filter(closed_on__gte=start, closed_on__lte=end))
    lines = [f'진행 중 리스크 {open_risks.count()}건(높음 {high}), 기회 {open_.filter(kind=Risk.OPPORTUNITY).count()}건(현재)',
             f'· 대응 기한 지남 {late}건(현재)',
             f'· 검토 기간 완료 {len(done)}건']
    lines += [f'  - {r}: {r.score}점 → 재평가 {r.residual_score}점' for r in done]
    return '\n'.join(lines)
