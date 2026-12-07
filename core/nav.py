"""사이드바 메뉴. (그룹명, [(라벨, url 이름, 필요 권한 또는 None)]) — 새 화면은 여기에 한 줄만 추가한다.
묶음은 업무 흐름 순서다(docs/ux-improvement-plan.md): 홈 → 생산(MES) → 품질(QMS) → 품질보증·개선 → 고객·공급자 → 분석 → 기준정보·관리.
한 기능은 한 묶음에만 둔다.
url 이름 뒤에 '?조건'을 붙이면 관리 목록을 그 조건으로 걸러 연다. 전체 메뉴(관리 첫 화면)도 이 묶음대로 보인다(core/admin.py)."""
from django.urls import reverse

from core.models import is_approver
from core.modules import active_set, module_of_path
from core.flow import can_view as flow_can_view
from core.recordspec import SPECS

# 새 화면이 있는 관리 목록 → React 화면 (설명서가 있는 목록은 /app/r/<app>/<model>)
APP_PAGES = {'/admin/core/item/': '/app/items', '/admin/core/process/': '/app/processes', '/admin/qms/inspectionspec/': '/app/specs',
             '/admin/qms/controlplan/': '/app/plans', '/admin/qms/customerrule/': '/app/customer-rules',
             '/admin/qms/inspection/': '/app/inspections', '/me/': '/app/me',
             # 옛 서버 화면 → 같은 일을 하는 새 화면 (옛 주소는 새 화면으로 넘어간다)
             '/todo/': '/app/todo', '/overview/': '/app/overview', '/inspect/': '/app/inspect', '/ledger/': '/app/ledger', '/documents/': '/app/documents', '/import/': '/app/import', '/numbering/': '/app/numbering',
             '/trace/': '/app/trace', '/memo/inbox/': '/app/memos', '/nc/new/': '/app/nc-new',
             '/kpi/': '/app/kpi', '/suppliers/': '/app/suppliers', '/audit-pack/': '/app/audit-pack', '/clauses/': '/app/clauses', '/skills/': '/app/skills', '/customers/': '/app/customers', '/inventory/': '/app/inventory', '/process-monitor/': '/app/process-monitor', '/flow/': '/app/flow',
             '/memo/new/': '/app/memos', '/admin/core/moduleswitch/': '/app/modules',
             '/admin/auth/user/': '/app/users'}


def nav_url(name):
    """'url 이름?조건' → 실제 주소."""
    name, _, query = name.partition('?')
    return reverse(name) + (f'?{query}' if query else '')


def app_href(href):
    """메뉴 주소를 화면에 내보낼 주소로(REC-11). NAV는 관리 주소를 그대로 둔다: 전체 메뉴 묶음(core/admin.py)·모듈 판정·현재 메뉴 표시가 쓴다."""
    path, _, query = href.partition('?')
    parts = path.strip('/').split('/')
    # 관리 상세(/admin/a/m/7/change/)·옛 승인(/approve/a/m/7/) → 새 화면 상세
    if (len(parts) == 5 and parts[0] == 'admin' and parts[4] == 'change' or len(parts) == 4 and parts[0] == 'approve') and parts[3].isdigit():
        base = app_href(f'/admin/{parts[1]}/{parts[2]}/')
        return f'{base}/{parts[3]}' if base.startswith('/app/') else href
    if len(parts) == 2 and parts[0] == 'spc' and parts[1].isdigit():  # SPC 관리도
        return f'/app/spc/{parts[1]}'
    if path in APP_PAGES:
        return APP_PAGES[path] + (_app_query(query) if path.startswith('/admin/') else f'?{query}' if query else '')
    if len(parts) == 3 and parts[0] == 'admin' and f'{parts[1]}.{parts[2]}' in SPECS:
        return f'/app/r/{parts[1]}/{parts[2]}' + _app_query(query)
    return href


TABS = {'spec__inspection_type__exact': 'tab', 'closed_at__isnull': ('tab', 'open'), 'released_at__isnull': ('tab', 'active')}


def _app_query(query):
    """관리 목록 조건 → 새 화면 탭·필터(f_칸, f_칸_from/_to)."""
    out = []
    for pair in filter(None, query.split('&')):
        k, _, v = pair.partition('=')
        if k in TABS:
            t = TABS[k]
            out.append(f'tab={v}' if t == 'tab' else f'{t[0]}={t[1]}')
        elif k.endswith(('__gte', '__lte', '__lt')):
            f, _, op = k.rpartition('__')
            out.append(f'f_{f}_{"from" if op == "gte" else "to"}={v}')
        else:
            out.append(f'f_{k.removesuffix("__exact")}={v}' if '__' not in k.removesuffix('__exact') else pair)
    return '?' + '&'.join(out) if out else ''


def visible_nav(user):
    """사이드바와 me API가 함께 쓴다: 권한이 있고 모듈이 켜진 항목만 남기고 빈 묶음은 뺀다. → [(묶음명, [(라벨, 주소)])]"""
    groups, on = [], active_set()
    for name, items in NAV:
        links = [(label, href) for label, href, perm in ((label, nav_url(url), perm) for label, url, perm in items)
                 if (perm is None or (perm(user) if callable(perm) else user.has_perm(perm)))
                 and module_of_path(href.lstrip('/').partition('?')[0]) in on]
        if links:
            groups.append((name, links))
    return groups


HOME = '통합 업무 홈'  # 늘 펼쳐 두는 묶음
NO_HUB = (HOME, '분석 및 보고서')  # 묶음 제목을 눌러도 한눈에 보기를 열지 않는 묶음

# 하위 메뉴 → 상위 메뉴(같은 묶음, 바로 위에 둔다). 새 화면 사이드바엔 상위만 보이고 하위는 그 화면 위 탭으로 연다.
# 상위 메뉴를 볼 권한이 없으면 하위 메뉴가 사이드바에 그대로 보인다(core/api/views.py me_payload).
SUB = {'생산실적': '작업지시', '공정 현황': '작업지시', '불량 유형별 수량': '작업지시', 'LOT 추적': 'LOT',
       '검사 기록': '검사 입력', '검사 관리대장': '검사 입력', '초도품 검사(FAI)': '검사 입력', '교정 이력': '계측기 관리', '측정시스템 분석(MSA)': '계측기 관리',
       '부적합 등록': '부적합(NCR)', '보류': '부적합(NCR)',
       '체크리스트·증적': '심사 관리', '심사 자료 출력': '심사 관리', '규격·조항': '규격 조항 매트릭스',
       '고객사별 8D 기한': 'VoC(고객 불만)', '공급자 시정조치(SCAR)': '공급자 평가',
       '채번 규칙': '채번 설정', '채번 코드 묶음': '채번 설정', '채번 코드값': '채번 설정', '보전 이력': '설비·예방보전', '비가동': '설비·예방보전',
       '문서 관리': '문서 체계', '양식': '문서 체계', '문서 배포': '문서 체계', '기록 보존 기간': '문서 체계',
       '수주 품목': '수주', '발주 품목': '발주', '재고 조정': '재고 현황', '교육 이력': '역량 매트릭스', '역량 평가': '역량 매트릭스', '고객 만족도': '고객 평가', '품질비용(COPQ)': '품질 KPI',
       '설계변경(ECO)': '변경점 관리(4M)', 'LPA(계층 감사)': '심사 관리',
       '검사기준서': '문서 체계', '관리계획서': '문서 체계', 'FMEA 조치': '문서 체계'}  # 기술 문서도 문서 체계 탭

NAV = [
    ('통합 업무 홈', [('내 할 일', 'todo', None),
                ('공장 종합현황', 'overview', None),
                ('업무 흐름', 'flow', flow_can_view),
                ('현장 메모함', 'memo_inbox', 'qms.view_memo'),
                ('연차·급여', 'me', None)]),
    ('영업·구매 (ERP)', [('수주', 'admin:core_salesorder_changelist', 'core.view_salesorder'),
                    ('수주 품목', 'admin:core_salesorderline_changelist', 'core.view_salesorderline'),
                    ('발주', 'admin:core_purchaseorder_changelist', 'core.view_purchaseorder'),
                    ('발주 품목', 'admin:core_purchaseorderline_changelist', 'core.view_purchaseorderline'),
                    ('재고 현황', 'inventory', 'core.view_lot'),
                    ('재고 조정', 'admin:core_stockadjustment_changelist', 'core.view_stockadjustment')]),
    ('생산관리 (MES)', [('작업지시', 'admin:core_workorder_changelist', 'core.view_workorder'),
                   ('공정 현황', 'process_monitor', 'core.view_workorder'),  # 공정별 실적·SPC 상태(/app/process-monitor)
                   ('생산실적', 'admin:core_workresult_changelist', 'core.view_workresult'),
                   ('불량 유형별 수량', 'admin:core_defectentry_changelist', 'core.view_defectentry'),
                   ('LOT', 'admin:core_lot_changelist', 'core.view_lot'),
                   ('LOT 추적', 'trace', 'core.view_lot'),
                   ('출하', 'admin:core_shipment_changelist', 'core.view_shipment'),
                   ('설비·예방보전', 'admin:core_equipment_changelist', 'core.view_equipment'),
                   ('보전 이력', 'admin:core_pmrecord_changelist', 'core.view_pmrecord'),
                   ('비가동', 'admin:core_downtime_changelist', 'core.view_downtime')]),
    ('품질관리 (QMS)', [('검사 입력', 'inspect', 'qms.add_inspection'),
                   ('검사 기록', 'admin:qms_inspection_changelist', 'qms.view_inspection'),
                   ('검사 관리대장', 'ledger', 'qms.view_inspection'),
                   ('초도품 검사(FAI)', 'admin:qms_faireport_changelist', 'qms.view_faireport'),
                   ('계측기 관리', 'admin:qms_gauge_changelist', 'qms.view_gauge'),
                   ('교정 이력', 'admin:qms_gaugecalibration_changelist', 'qms.view_gaugecalibration'),
                   ('측정시스템 분석(MSA)', 'admin:qms_msastudy_changelist', 'qms.view_msastudy'),
                   ('검사원 자격', 'admin:qms_qualification_changelist', 'qms.view_qualification'),
                   ('역량 매트릭스', 'skills', 'qms.view_competency'),
                   ('교육 이력', 'admin:qms_training_changelist', 'qms.view_training'),
                   ('역량 평가', 'admin:qms_competency_changelist', 'qms.view_competency')]),
    ('품질보증 및 개선', [('부적합(NCR)', 'admin:core_nonconformance_changelist', 'core.view_nonconformance'),
                    ('부적합 등록', 'nc_quick', 'core.add_nonconformance'),
                    ('보류', 'admin:core_hold_changelist', 'core.view_hold'),
                    ('시정조치(CAPA)', 'admin:qms_capa_changelist', 'qms.view_capa'),
                    ('변경점 관리(4M)', 'admin:qms_changerequest_changelist', 'qms.view_changerequest'),
                    ('설계변경(ECO)', 'admin:core_engineeringchange_changelist', 'core.view_engineeringchange'),
                    ('문서 체계', 'documents', 'qms.view_document'),
                    ('문서 관리', 'admin:qms_document_changelist', 'qms.view_document'),
                    ('양식', 'admin:qms_documentform_changelist', 'qms.view_documentform'),
                    ('문서 배포', 'admin:qms_documentdistribution_changelist', 'qms.view_documentdistribution'),
                    ('기록 보존 기간', 'admin:qms_retentionrule_changelist', 'qms.view_retentionrule'),
                    ('검사기준서', 'admin:qms_inspectionspec_changelist', 'qms.view_inspectionspec'),
                    ('관리계획서', 'admin:qms_controlplan_changelist', 'qms.view_controlplan'),
                    ('FMEA 조치', 'admin:qms_fmeaaction_changelist', 'qms.view_fmeaaction'),
                    ('심사 관리', 'admin:qms_internalaudit_changelist', 'qms.view_internalaudit'),
                    ('체크리스트·증적', 'admin:qms_auditchecklist_changelist', 'qms.view_auditchecklist'),
                    ('LPA(계층 감사)', 'admin:qms_lpaaudit_changelist', 'qms.view_lpaaudit'),
                    ('심사 자료 출력', 'audit_pack', 'core.view_nonconformance'),
                    ('규격 조항 매트릭스', 'clauses', 'qms.view_clause'),
                    ('규격·조항', 'admin:qms_standard_changelist', 'qms.view_standard'),
                    ('회사 인증서', 'admin:qms_certificate_changelist', 'qms.view_certificate')]),
    ('고객 및 공급자', [('거래처', 'admin:core_partner_changelist', 'core.view_partner'),
                  ('프로젝트', 'admin:core_project_changelist', 'core.view_project'),
                  ('VoC(고객 불만)', 'admin:qms_customerclaim_changelist', 'qms.view_customerclaim'),
                  ('고객사별 8D 기한', 'admin:qms_customerrule_changelist', 'qms.view_customerrule'),
                  ('고객 평가', 'customers', 'qms.view_customersatisfaction'),
                  ('고객 만족도', 'admin:qms_customersatisfaction_changelist', 'qms.view_customersatisfaction'),
                  ('공급자 평가', 'suppliers', 'qms.view_scar'),
                  ('공급자 시정조치(SCAR)', 'admin:qms_scar_changelist', 'qms.view_scar'),
                  ('PPAP', 'admin:qms_ppapsubmission_changelist', 'qms.view_ppapsubmission')]),
    ('분석 및 보고서', [('품질 KPI', 'kpi', 'qms.view_customerclaim'),
                  ('품질비용(COPQ)', 'admin:qms_qualitycost_changelist', 'qms.view_qualitycost'),
                  ('경영검토', 'admin:qms_managementreview_changelist', 'qms.view_managementreview'),
                  ('리스크·기회 등록부', 'admin:qms_risk_changelist', 'qms.view_risk'),
                  ('품질목표', 'admin:qms_qualityobjective_changelist', 'qms.view_qualityobjective'),
                  ('엑셀 보고서 양식', 'admin:qms_exceltemplate_changelist', 'qms.view_exceltemplate')]),
    ('기준정보 및 시스템 관리', [('품목·BOM·라우팅', 'admin:core_item_changelist', 'core.view_item'),
                       ('공정', 'admin:core_process_changelist', 'core.view_process'),
                       ('채번 설정', 'numbering', 'core.view_numberrule'),  # 블록으로 규칙 만들기(/app/numbering)
                       ('채번 규칙', 'admin:core_numberrule_changelist', 'core.view_numberrule'),
                       ('채번 코드 묶음', 'admin:core_codegroup_changelist', 'core.view_codegroup'),
                       ('채번 코드값', 'admin:core_codevalue_changelist', 'core.view_codevalue'),
                       ('엑셀 일괄 등록', 'import', 'core.view_importprofile'),
                       ('부서', 'admin:core_department_changelist', 'core.view_department'),
                       ('사용자 정의 필드', 'admin:core_fielddef_changelist', 'core.view_fielddef'),
                       ('사용자·조직도', 'admin:auth_user_changelist', lambda u: u.is_superuser),  # 새 화면 /app/users (core/api/users.py)
                       ('감사 추적', 'app_audit', is_approver),  # 변경 이력(audit trail) 조회
                       ('모듈 설정', 'admin:core_moduleswitch_changelist', lambda u: u.is_superuser),
                       ('관리자 화면', 'admin:index', lambda u: u.is_superuser)]),
]
