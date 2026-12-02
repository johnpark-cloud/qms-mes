"""기한·대기 항목 계산. '내 할 일' 화면과 알림(manage.py notify)이 같은 기준을 쓴다."""
import datetime

from django.contrib.contenttypes.models import ContentType
from django.db.models import Exists, OuterRef, Q, Subquery
from django.utils import timezone

from core.models import EditRequest, Equipment, Hold, Nonconformance, PartnerCertificate, PurchaseOrderLine, SalesOrderLine
from core.modules import active_set

from . import spc
from .training import latest_competencies
from .models import (AuditFinding, Capa, Certificate, ChangeRequest, Characteristic, ControlPlan, CustomerClaim, FmeaAction, LpaAudit, Document, DocumentDistribution, DocumentRead, DocumentRevision, Gauge,
                     Inspection, InspectionSpec, InternalAudit, Memo, MsaStudy, PpapSubmission, Qualification, Risk, Scar)


# due_items 키 → 모듈. 꺼진 모듈의 묶음은 할 일·위젯·알림 메일에서 빈 목록이 된다(MOD-10). 나머지 키는 기본 플랫폼
DUE_MODULE = {
    'claims': 'qms_claim', 'scars': 'qms_supplier', 'capas': 'qms_capa', 'audits': 'qms_audit', 'findings': 'qms_audit',
    'ppaps': 'qms_ppap', 'pending_ppaps': 'qms_ppap', 'gauges': 'qms_inspection', 'qualifications': 'qms_inspection', 'spc_alarms': 'qms_inspection',
    'pending_specs': 'qms_inspection', 'pending_plans': 'qms_inspection', 'first_articles': 'qms_change',
    'pending_changes': 'qms_change', 'pending_docs': 'qms_document', 'unread_docs': 'qms_document', 'repeat_ncs': 'qms_capa',
    'equipment_pm': 'mes', 'certificates': 'qms_audit', 'sampling': 'qms_inspection', 'msa_rejects': 'qms_inspection',
    'risks': 'qms_review', 'competencies': 'qms_training', 'doc_reviews': 'qms_document', 'doc_recalls': 'qms_document',
    'so_lines': 'erp', 'po_lines': 'erp', 'fmea_actions': 'qms_inspection', 'lpa': 'qms_audit',
}
SO_DAYS = 7  # 수주 납기: 다 출하하지 못한 줄을 납기 7일 전부터 할 일에 띄운다(발주 입고 납기도 같은 기간)
UNREAD_DAYS = 30  # 문서 열람 확인: 승인 뒤 이 기간 안의 최신본만 할 일에 띄운다(오래된 문서까지 쌓이지 않게)
REPEAT_COUNT, REPEAT_DAYS = 3, 90  # 같은 품번·같은 부적합 유형이 90일 안에 CAPA 없이 3건이면 CAPA를 제안한다
TIGHTEN_OF, TIGHTEN_FAILS, REDUCE_RUN = 5, 2, 10  # 샘플링 전환(ISO 2859-1 참고): 최근 5 LOT 중 2건 불합격 → 강화, 10 LOT 연속 합격 → 완화



def due_items(approver=False, user=None):
    now, today = timezone.now(), timezone.localdate()
    soon = now + datetime.timedelta(days=2)
    claims = []
    for c in CustomerClaim.objects.filter(closed_at__isnull=True).select_related('lot'):
        if not c.current_due:
            continue
        c.due_label, c.due = c.current_due  # 지금 단계가 따르는 기한(봉쇄·원인·대책·종결)
        if c.due <= soon:
            c.overdue = c.due < now
            claims.append(c)
    capas = [c for c in Capa.objects.filter(closed_at__isnull=True).select_related('owner')
             if c.status in ('기한 초과', '유효성 확인 대기') or c.due_date <= today + datetime.timedelta(days=3)]
    open_ncs = list(Nonconformance.objects.filter(closed_at__isnull=True).select_related('lot'))
    admin = user is None or user.is_superuser  # notify(user=None)는 관리자용 목록을 쓴다
    d = {
        'now': now,
        'today': today,
        'claims': claims,
        'scars': list(Scar.objects.filter(responded_at__isnull=True, response_due__lte=soon.date())),
        'open_ncs': open_ncs,
        'nc_incomplete': [n for n in open_ncs if n.missing_fields()],
        'nc_mail_pending': list(Nonconformance.objects.filter(approved_at__isnull=False, mailed_at__isnull=True).select_related('lot')),
        'nc_notify_pending': list(Nonconformance.objects.filter(customer_notify=True, customer_notified_on__isnull=True)
                                  .select_related('lot')),
        'edit_requests': list(EditRequest.objects.filter(status=EditRequest.PENDING)) if admin else [],
        'my_rejected': list(EditRequest.objects.filter(requested_by=user, status=EditRequest.REJECTED,
                                                       decided_at__gte=now - datetime.timedelta(days=7)))
                       if user is not None else [],
        'memos_unsorted': Memo.objects.filter(content_type__isnull=True).count(),
        'held_lots': Hold.objects.filter(released_at__isnull=True).values('lot').distinct().count(),
        'capas': capas,
        'repeat_ncs': repeat_ncs(now),
        'audits': list(InternalAudit.objects.filter(performed_at__isnull=True, planned_date__lte=today + datetime.timedelta(days=14))),
        'findings': list(AuditFinding.objects.filter(grade__in=AuditFinding.NEEDS_CAPA, capa__isnull=True).select_related('audit')),
        'ppaps': list(PpapSubmission.objects.filter(submitted_at__isnull=True, due_date__lte=today + datetime.timedelta(days=14))
                      .select_related('item')),
        'gauges': [g for g in Gauge.objects.filter(active=True) if g.next_due <= today + datetime.timedelta(days=14)],
        'partner_certs': list(PartnerCertificate.objects.filter(partner__active=True, valid_until__lte=today + datetime.timedelta(days=30))
                              .select_related('partner')),
        'qualifications': expiring_qualifications(today),
        'competencies': expiring_competencies(today),
        'certificates': expiring_certificates(today),
        'risks': list(Risk.objects.filter(closed_on__isnull=True, due_date__lte=today + datetime.timedelta(days=RISK_DAYS))
                      .select_related('owner').order_by('due_date', 'pk')),
        'fmea_actions': list(FmeaAction.objects.filter(done_on__isnull=True, due_date__lte=today + datetime.timedelta(days=RISK_DAYS))
                             .select_related('owner', 'line').order_by('due_date', 'pk')),
        'lpa': lpa_due(today),
        'equipment_pm': equipment_pm(today),
        'sampling': sampling_suggestions(now),
        'msa_rejects': msa_rejects(),
        'unread_docs': unread_documents(user, now) if user is not None else [],
        'doc_reviews': document_reviews(today),
        'doc_recalls': document_recalls(),
        'so_lines': list(SalesOrderLine.open_lines().filter(due_on__lte=today + datetime.timedelta(days=SO_DAYS))
                         .select_related('order__customer', 'item').order_by('due_on', 'pk')),
        'po_lines': list(PurchaseOrderLine.open_lines().filter(due_on__lte=today + datetime.timedelta(days=SO_DAYS))
                         .select_related('order__supplier', 'item').order_by('due_on', 'pk')),
        'first_articles': list(ChangeRequest.objects.filter(approved_at__isnull=False, effective_at__lte=now).annotate(
            fa=Exists(Inspection.objects.filter(lot__item=OuterRef('item'), result=Inspection.PASS,
                                                inspected_at__gte=OuterRef('effective_at')))).filter(fa=False)
                               .select_related('item')),  # ChangeRequest.awaiting_first_article과 같은 기준
        'spc_alarms': recent_spc_alarms(now),
        'pending_specs': list(InspectionSpec.objects.filter(approved_at__isnull=True)) if approver else [],
        'pending_docs': list(DocumentRevision.objects.filter(approved_at__isnull=True)) if approver else [],
        'pending_plans': list(ControlPlan.objects.filter(approved_at__isnull=True)) if approver else [],
        'pending_changes': list(ChangeRequest.objects.filter(approved_at__isnull=True).exclude(stage__in=(ChangeRequest.HOLD, ChangeRequest.REJECTED))) if approver else [],
        'pending_ppaps': list(PpapSubmission.objects.filter(approved_at__isnull=True)) if approver else [],
    }
    on = active_set()
    return d | {key: [] for key, module in DUE_MODULE.items() if module not in on}


def repeat_ncs(now, item_id=None):
    """반복 부적합 묶음 [{item, defect_type, ncs, latest}] (4단계 개선 1). 묶음 = 최근 REPEAT_DAYS일의 같은 품번·같은 유형
    (앞뒤 공백 무시, 빈 유형 제외). CAPA를 만든 부적합까지는 그 CAPA가 다루므로 그 뒤 건만 센다."""
    ncs = Nonconformance.objects.filter(detected_at__gte=now - datetime.timedelta(days=REPEAT_DAYS)).exclude(defect_type='')
    if item_id:
        ncs = ncs.filter(lot__item_id=item_id)
    ncs = list(ncs.select_related('lot__item').order_by('detected_at', 'pk'))
    with_capa = set(Capa.objects.filter(source_type=ContentType.objects.get_for_model(Nonconformance),
                                        source_id__in=[n.pk for n in ncs]).values_list('source_id', flat=True))
    groups = {}
    for n in ncs:
        key = (n.lot.item_id, n.defect_type.strip())
        if not key[1]:
            continue
        groups[key] = [] if n.pk in with_capa else groups.get(key, []) + [n]
    return [{'item': g[0].lot.item, 'defect_type': key[1], 'ncs': g, 'latest': g[-1]}
            for key, g in groups.items() if len(g) >= REPEAT_COUNT]


def repeat_group_of(nc):
    """이 부적합이 든 반복 묶음, 없으면 None."""
    return next((g for g in repeat_ncs(timezone.now(), nc.lot.item_id) if nc in g['ncs']), None)


def recent_spc_alarms(now):
    """최근 7일 측정된 계량형 항목 중 마지막 점에 경보가 있는 것 (특별특성은 이미 부적합이 자동 등록됨)."""
    seen, out = set(), []
    recent = (Characteristic.objects.filter(measurements__inspection__inspected_at__gte=now - datetime.timedelta(days=7))
              .select_related('spec__item').distinct())
    for c in recent:
        key = (c.spec.item_id, c.spec.inspection_type, c.name)
        if key in seen or not c.is_variable:
            continue
        seen.add(key)
        try:
            last = spc.control_chart(c.spc_series(), c.lsl, c.usl)['points'][-1]
        except ValueError:
            continue
        if last['alarms']:
            out.append({'char': c, 'lot': last['label'].lot, 'alarms': last['alarms']})
    return out


def unread_documents(user, now):
    """최근 UNREAD_DAYS일에 승인된 최신본(문서별 승인된 최신 개정) 중 이 사용자가 열람 확인하지 않은 것."""
    newer = DocumentRevision.objects.filter(document=OuterRef('document'), approved_at__gt=OuterRef('approved_at'))
    mine = DocumentRead.objects.filter(revision=OuterRef('pk'), user=user)
    return list(DocumentRevision.objects.filter(approved_at__gte=now - datetime.timedelta(days=UNREAD_DAYS))
                .exclude(Exists(newer)).exclude(Exists(mine)).select_related('document').order_by('-approved_at', '-pk'))


REVIEW_DAYS = 30  # 문서 정기 검토: 검토일 30일 전부터 띄운다


def document_reviews(today):
    """정기 검토일이 30일 안이거나 지난 시행 문서(폐기 제외), 검토일 순."""
    # shortcut: 문서마다 최신본을 따로 조회한다. 문서가 수천 건이 되면 서브쿼리로 바꾼다
    docs = Document.objects.filter(obsoleted_on__isnull=True, revisions__approved_at__isnull=False).distinct()
    rows = [d for d in docs if d.next_review_on and d.next_review_on <= today + datetime.timedelta(days=REVIEW_DAYS)]
    return sorted(rows, key=lambda d: (d.next_review_on, d.pk))


def document_recalls():
    """회수할 배포본: 아직 회수하지 않았는데 문서가 폐기됐거나 더 새 개정이 승인된 것."""
    newer = DocumentRevision.objects.filter(document=OuterRef('revision__document'), approved_at__gt=OuterRef('revision__approved_at'))
    return list(DocumentDistribution.objects.filter(withdrawn_on__isnull=True)
                .filter(Q(revision__document__obsoleted_on__isnull=False) | Q(Exists(newer)))
                .select_related('revision__document', 'department', 'user').order_by('distributed_on', 'pk'))


def sampling_suggestions(now=None):
    """수입검사 샘플링 수준 조정 제안 [{spec, supplier, action, reason, latest}] — 막지 않고 제안만 한다(2026-11-27 사용자 결정).
    품목 기준서·공급사별로 지금 승인된 개정의 LOT 첫 판정만 센다(재검사 제외, 최근 1년). 기준서를 개정하면 처음부터 다시 센다."""
    now = now or timezone.now()
    newer = InspectionSpec.objects.filter(item=OuterRef('item'), inspection_type=OuterRef('inspection_type'),
                                          approved_at__isnull=False, revision__gt=OuterRef('revision'))
    current = InspectionSpec.objects.filter(inspection_type=InspectionSpec.INCOMING, approved_at__isnull=False).exclude(Exists(newer))
    streams, seen = {}, set()
    for i in (Inspection.objects.filter(spec__in=current, inspected_at__gte=now - datetime.timedelta(days=365)).exclude(result='')
              .select_related('lot', 'spec__item').order_by('inspected_at', 'pk')):
        if i.lot_id not in seen:
            seen.add(i.lot_id)
            streams.setdefault((i.spec_id, i.lot.supplier), []).append(i)
    out = []
    for (_, supplier), rows in streams.items():
        last = rows[-TIGHTEN_OF:]
        fails = sum(r.result == Inspection.FAIL for r in last)
        if fails >= TIGHTEN_FAILS:
            action, reason = 'tighten', f'최근 {len(last)}건 중 {fails}건 불합격'
        elif len(rows) >= REDUCE_RUN and all(r.result == Inspection.PASS for r in rows[-REDUCE_RUN:]):
            action, reason = 'reduce', f'최근 {REDUCE_RUN}건 연속 합격'
        else:
            continue
        out.append({'spec': rows[-1].spec, 'supplier': supplier, 'action': action, 'reason': reason, 'latest': rows[-1]})
    return out


def msa_rejects():
    """사용 중인 계측기 중 가장 최근 측정시스템 분석이 부적합인 것(그 분석 기록). 다시 분석해 적합이면 빠진다."""
    latest = MsaStudy.objects.filter(gauge=OuterRef('gauge')).order_by('-performed_on', '-pk').values('pk')[:1]
    return list(MsaStudy.objects.filter(gauge__active=True, pk=Subquery(latest), result=MsaStudy.REJECT).select_related('gauge'))


def lpa_due(today):
    """공정·계층마다 마지막 LPA에 주기를 더한 날이 오늘이거나 지난 것(마지막 감사 기록), 기한 순. 첫 감사가 일정을 연다."""
    latest = LpaAudit.objects.filter(process=OuterRef('process'), layer=OuterRef('layer')).order_by('-audited_on', '-pk').values('pk')[:1]
    rows = [a for a in LpaAudit.objects.filter(pk=Subquery(latest)).select_related('process') if a.next_due <= today]
    return sorted(rows, key=lambda a: (a.next_due, a.pk))


def equipment_pm(today):
    """예방보전 기한이 지났거나 7일 안에 오는 설비(폐기 제외), 기한 순."""
    rows = [e for e in Equipment.objects.exclude(status=Equipment.SCRAPPED).filter(pm_interval_days__isnull=False)
            if e.next_pm and e.next_pm <= today + datetime.timedelta(days=7)]
    return sorted(rows, key=lambda e: (e.next_pm, e.pk))


RISK_DAYS = 7  # 리스크·기회 대응 기한: 7일 안·지남(FMEA 조치 기한도 같은 기간)
CERT_DAYS = 90  # 회사 인증서: 갱신 심사 일정을 잡을 수 있게 만료 90일 전부터 띄운다


def expiring_certificates(today):
    """90일 이내·만료된 회사 인증서. 같은 규격에 더 늦게 끝나는 인증서(갱신본)가 있으면 뺀다."""
    limit = today + datetime.timedelta(days=CERT_DAYS)
    renewed = Certificate.objects.filter(standard=OuterRef('standard'), valid_until__gt=OuterRef('valid_until'))
    return list(Certificate.objects.filter(valid_until__lte=limit).exclude(Exists(renewed))
                .select_related('standard').order_by('valid_until', 'pk'))


def expiring_qualifications(today):
    """30일 이내·만료된 검사원 자격. 같은 검사원·구분에 더 늦게 끝나는 자격(갱신)이 있으면 뺀다."""
    limit = today + datetime.timedelta(days=30)
    renewed = Qualification.objects.filter(user=OuterRef('user'), inspection_type=OuterRef('inspection_type'),
                                           valid_until__gt=limit)
    return list(Qualification.objects.filter(user__is_active=True, valid_until__lte=limit).exclude(Exists(renewed))
                .select_related('user').order_by('valid_until', 'pk'))


def expiring_competencies(today):
    """30일 이내·만료된 역량 평가. 같은 작업자·같은 칸의 최신 평가만 본다(재평가하면 빠진다)."""
    limit = today + datetime.timedelta(days=30)
    return sorted((c for c in latest_competencies() if c.valid_until and c.valid_until <= limit),
                  key=lambda c: (c.valid_until, c.pk))


SAMPLING_ACTION = {'tighten': '샘플링 강화 검토', 'reduce': '샘플링 완화 검토'}


def sampling_line(r):
    return (f"{r['spec'].item.code} · {r['supplier'] or '공급사 미기재'} · {SAMPLING_ACTION[r['action']]} "
            f"({r['reason']}, 지금: {r['spec'].sampling or '샘플링 미기재'})")


def digest(d):
    """알림용 요약: [(제목, [줄...])]. 비어 있는 묶음은 뺀다."""
    def when(x):
        return timezone.localtime(x).strftime('%m-%d %H:%M')
    groups = [
        ('8D 기한 임박·초과', [f'{c} · {c.current_step} · {c.due_label} {when(c.due)}{" (초과)" if c.overdue else ""}'
                           for c in d['claims']]),
        ('SCAR 회신 기한', [f'{s} · 기한 {s.response_due}' for s in d['scars']]),
        ('CAPA', [f'{c} · {c.owner} · {c.status} · 기한 {c.due_date}' for c in d['capas']]),
        ('계측기 교정', [f'{g} · 교정 기한 {g.next_due}' for g in d['gauges']]),
        ('공급자 인증 만료', [f'{c.partner} · {c.get_standard_display()} · {c.valid_until}' for c in d['partner_certs']]),
        ('리스크·기회 대응 기한', [f'{r} · {r.owner or "담당 미지정"} · 기한 {r.due_date}' for r in d['risks']]),
        ('FMEA 조치 기한', [f'{a} · {a.owner} · 기한 {a.due_date}' for a in d['fmea_actions']]),
        ('LPA 주기 도래', [f'{a.process} · {a.get_layer_display()} · 마지막 {a.audited_on}' for a in d['lpa']]),
        ('문서 정기 검토', [f'{x} · 검토일 {x.next_review_on}' for x in d['doc_reviews']]),
        ('문서 배포본 회수', [f'{x} · 배포 {x.distributed_on}' for x in d['doc_recalls']]),
        ('수주 납기', [f'{x} · {x.order.customer} · 납기 {x.due_on} · 출하 {x.shipped.normalize():f}/{x.qty.normalize():f}'
                   for x in d['so_lines']]),
        ('발주 입고 납기', [f'{x} · {x.order.supplier} · 납기 {x.due_on} · 입고 {x.received.normalize():f}/{x.qty.normalize():f}'
                      for x in d['po_lines']]),
        ('회사 인증서 만료', [f'{c} · {c.certifier} · {c.valid_until}' for c in d['certificates']]),
        ('검사원 자격 만료', [f'{q.user} · {q.get_inspection_type_display()} · {q.valid_until}' for q in d['qualifications']]),
        ('역량 평가 만료', [f'{c.employee} · {c.column} · {c.valid_until}' for c in d['competencies']]),
        ('설비 예방보전', [f'{e} · 예방보전 기한 {e.next_pm}' for e in d['equipment_pm']]),
        ('샘플링 수준 조정 제안', [sampling_line(r) for r in d['sampling']]),
        ('MSA 부적합 계측기', [f'{m.gauge} · {m.get_kind_display()} {m.performed_on} 부적합 · 개선 후 다시 분석' for m in d['msa_rejects']]),
        ('4M 초품 미확인 (출하 차단 중)', [str(c) for c in d['first_articles']]),
        ('심사 예정', [str(a) for a in d['audits']]),
        ('CAPA 미연결 심사 발견사항', [str(f) for f in d['findings']]),
        ('반복 부적합 (CAPA 제안)', [f"{g['item']} · {g['defect_type']} · 최근 {REPEAT_DAYS}일 {len(g['ncs'])}건"
                              for g in d['repeat_ncs']]),
        ('PPAP 제출 기한', [f'{p} · 기한 {p.due_date}' for p in d['ppaps']]),
        ('부적합 보완 필요', [f'{n} · 없는 항목: {", ".join(n.missing_fields())}' for n in d['nc_incomplete']]),
        ('메일 발송 대기', [str(n) for n in d['nc_mail_pending']]),
        ('고객 통보 미처리', [str(n) for n in d['nc_notify_pending']]),
        ('삭제·수정 요청 대기', [f'{r} · {r.requested_by}' for r in d['edit_requests']]),
        ('SPC 경보', [f'{a["char"].spec.item.code} {a["char"].name} · {a["lot"]} · {", ".join(a["alarms"])}'
                    for a in d['spc_alarms']]),
    ]
    return [(title, lines) for title, lines in groups if lines]
