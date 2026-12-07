# 시스템 구조

QMS+MES는 Django 관리 화면(admin)을 기반으로 하고, 매일 쓰는 업무는 전용 화면 몇 개를 덧붙인 단일 Django 프로젝트다. 사내 PC 한 대에서 오프라인으로 돌아간다. 사용법과 모듈별 기능 설명은 `README.md`에 있다.

## 기술 스택

| 구분 | 사용 | 위치 |
| --- | --- | --- |
| 언어·프레임워크 | Python 3.12, Django 6.1 | `requirements.txt` |
| 변경 이력 | django-simple-history (`HistoricalRecords`) | 각 모델의 `history` 필드 |
| 엑셀 | openpyxl (가져오기 `core/importer.py`, 양식 출력 `qms.ExcelTemplate`) | |
| 서버 | `runserver`(개인), waitress(사내망, `scripts/serve.ps1`) | |
| 정적 파일 | whitenoise | `config/settings.py` |
| 화면 부분 갱신 | htmx (동봉, 외부 로드 없음) | `templates/admin/base_site.html` |
| DB | SQLite 기본, `QMS_DB_NAME` 지정 시 PostgreSQL | `config/settings.py` |
| PDF | 별도 라이브러리 없음. 인쇄용 화면 → 브라우저 "PDF로 저장" | React `DocumentView`(문서 구조 API), 새 화면이 없는 기록만 `core/templates/core/print.html` |

## 폴더와 앱

```
config/      설정(settings.py), URL(urls.py)
core/        MES 기본 + 부적합·보류·승인·삭제 요청 (다른 앱이 기대는 바탕)
qms/         검사·SPC·계측기·CAPA·심사·PPAP·문서·클레임·메모·대시보드
personal/    본인 연차·급여 (본인만 열람)
frontend/    새 화면(React) 소스와 빌드 결과 dist/
templates/   관리 화면 틀(base_site.html), 사이드바, 공통 빈 화면
scripts/     e2e 점검, 서버·백업·알림 작업 등록 PowerShell
data/        운영 데이터 (Git 제외): DB, media/, private/, brand/, inbox/, secret_key.txt
docs/        구조·업무 규칙·테스트 문서, superpowers/ 설계·계획 이력
```

### core (`core/`)

| 파일 | 역할 |
| --- | --- |
| `models.py` | `Approvable`(승인 필드·잠금 기반 클래스), 품번 `Item`·공정 `Process`·BOM `BomLine`·라우팅 `RoutingStep`(설비 `equipment`·표준시간 `std_minutes`, 마이그레이션 0038)·공정 템플릿 `RoutingTemplate`·`RoutingTemplateStep`(`/api/core/routing-templates/`, 품목 화면에서 라우팅 표를 채움)·설계변경 `EngineeringChange`(품목 개정·승인 시점 BOM, `Item.current_revision`), 작업지시 `WorkOrder`·실적 `WorkResult`·불량 유형별 수량 `DefectEntry`, LOT `Lot`·계보 `LotLink`, 부적합 `Nonconformance`·사진 `NonconformancePhoto`, 보류 `Hold`, 출하 `Shipment`, 설비 `Equipment`·보전 이력 `PmRecord`·비가동 `Downtime`, 삭제·수정 요청 `EditRequest`, 엑셀 가져오기 설정 `ImportProfile`·확정한 들여오기 기록 `ImportLog`(원본 파일은 `QMS_IMPORT_DIR`, 기본 `data/imports/`), 개정 이력 `RevisionLog`(신청 → 승인자 확정, 확정 후 수정·삭제 불가), 기준정보 `MasterModel` 기반의 부서 `Department`(조직도: 상위 부서·부서장)·인사 정보 `Member`(사용자 1:1, 부서·사번·직위·직책·연락처; 화면은 `core/api/users.py` `/api/core/org/`, 부서 저장은 같은 주소 `save_dept`)·거래처 `Partner`(코드 자동 부여 `next_code`, 구분, 담당자 여러 명 `contacts` JSON, 인증서 `PartnerCertificate`; 옛 `qc_*` 칸은 남아 있으나 쓰지 않음), 사용자 정의 필드 `FieldDef`(값은 각 기준정보의 `extra` JSON), 기록 첨부 `Attachment`(ContentType + id, 파일은 `data/attachments/`). `Lot`·`Shipment`의 `partner`가 거래처를 가리킨다. 프로젝트 `Project`(고객사 거래처 아래 차종·프로그램·기간·상태, 코드 PJ 자동, 기본 공정 템플릿 `routing_template`: 새 품번 생성 때 `api/master.py` `_apply_project_template`가 라우팅을 채움)와 `Item.project`로 품목을 프로젝트에 묶는다(검사기준서·관리계획서 목록은 `item__project`로 거른다). 수주 `SalesOrder`(번호 SO 자동, 상태 계산)·발주 `PurchaseOrder`(번호 PO 자동, 상태 계산)·발주 품목 `PurchaseOrderLine`(입고 = `Lot.po_line`), 수주 품목 `SalesOrderLine`(납기 = 약속 또는 요청, 출하 수량·OTD 계산, `open_lines()`)이 있고 `WorkOrder.so_line`·`Shipment.so_line`이 줄을 가리킨다. 재고는 `Lot.on_hand`(수량 − 투입 − 출하 + 조정)와 재고 조정 `StockAdjustment`로 재고, 품목별 집계는 `core/inventory.py`(`/api/core/inventory/`). 업무 흐름은 `core/flow.py`(`/api/core/flow/`, 화면 `/app/flow`, 기본 플랫폼·권한 `flow.can_view` = 수주·작업지시·검사 보기 중 하나): 수주 줄마다(수주 없는 사내 작업지시·반제품은 넣지 않음) 작업지시 LOT의 투입 계보(`Lot.ancestors`)에서 발주 줄·수입검사를, 라우팅 공정별 실적에서 양품·인계 결재 대기를, 출하 LOT에서 출하검사를 모아 단계 상태를 계산한다(저장 없음). API는 `flow.products()`로 줄을 완제품별로 묶는다: 수주 줄을 그 품목(완제품) 아래에 넣고, 완제품마다 현재 단계(`current`: 끝나지 않은 첫 단계)와 공정 순서 노드(`process`: 수주·발주·자재 입고·완제품 공정별 생산·출하검사·출하, 같은 단계는 가장 나쁜 상태로 합침)와 BOM 부품 트리(소요량·LOT 검사 요약)를 붙인다 |
| `admin.py` | `BaseAdmin`(삭제는 시스템 관리자만, 승인 잠금, 요청 링크, 상세 화면 관련 기록 `related_panel`), 부적합 폼(MRB 처분 시 비밀번호·보완 필수 칸 검사) |
| `records.py` | 삭제(`delete_record`), 잠금(`is_locked`), 잠금 해제 확인(`can_edit_locked`) 규칙 |
| `views.py` | 옛 주소 → 새 화면 넘김, 부적합 간편 등록 양식·저장(`QuickNcForm`·`save_quick_nc`), 출력, 부적합 메일 보내기·사진 ZIP, 엑셀 양식 출력 함수. 승인 서명·삭제·수정 요청·LOT 이력·가져오기는 API(`core/api`)가 처리한다 |
| `timeline.py`, `search.py`, `nav.py`, `context_processors.py` | LOT 타임라인·출하 이력(`shipment_trace`: 여정 단계·검사 근거·투입 LOT 수입검사·부적합·4M, API `/api/records/core.shipment/<id>/trace/`), 검색, 사이드바 메뉴(권한별, 업무 영역 7묶음). 전체 메뉴(`/admin/`)도 `core/admin.py` `grouped_app_list`가 같은 묶음으로 정렬한다 |
| `middleware.py` | 로그인 사용자 HTML 화면에 `no-store` 헤더(뒤로가기 때 최신 내용) |
| `importer.py` | 엑셀/CSV 일괄 등록. 대상은 `recordspec.SPECS` create에서 만들고 저장은 `rules.save_new`·`save_edit`(기록 화면과 같은 길) |
| `export.py` | 문서 구조(dict)·표를 A4 `.xlsx`로 내보낸다(`document_xlsx`, `table_xlsx`, `xlsx_response`). React 인쇄 화면도 같은 문서 구조를 쓴다 |
| `audit.py` | simple-history 이력을 감사 추적 화면용으로 읽는다(`audited_models`는 `PRIVATE_APPS` 제외, `row_payload`는 `password` 변경 제외) |
| `rules.py` | admin·기존 뷰·API가 함께 쓰는 업무 규칙(잠금·삭제·승인 등). 규칙 본문은 한 곳에만 둔다 |
| `relations.py` | 관계 레지스트리: 모델 `_meta`와 일반 연결(첨부·메모·증적·PPAP 요소·CAPA 출처)에서 어느 기록이든 그 기록을 가리키는 묶음(incoming)과 그 기록이 가리키는 묶음(outgoing)을 만든다. 새 표·외래키는 따로 등록하지 않는다. API `/api/relations/<app.model>/<id>/`(`core/api/views.py` `RelationsView`), 첨부 API `/api/attachments/`(`core/api/attachments.py`), 첨부 받기 `/attachments/<id>/`(`core/views.py` `attachment_download`) |
| `recordspec.py` | 기록 설명서: 모델별 칸·목록 열·검색·탭·하위 표·오른쪽 열(`SPECS`). 등록하면 records API(`core/api/records.py`, `/api/records/<app.model>/`·`<id>/`·`<id>/history/`)와 새 기록 화면(`/app/r/:app/:model/:id`, `frontend/src/pages/records/`)이 따라오고, `core/relations.py` `record_url`이 링크 주소의 유일한 기준이다(양식지는 `sheet_url`). PPAP 요소의 증적 기록(일반 연결)은 `EVIDENCE_RECORDS`·`generic_target`으로 고친다. `SIGN_CHOICES`는 서명으로만 넣는 선택지(수정 드롭다운에서 뺌), `HISTORY_DOCS`는 양식지 끝에 「개정 이력」 표(변경 이력)를 붙일 기록. 목록 열은 사용자마다 `core.ListColumns`(사용자 × 기록 종류, 열 이름 목록)로 바꾼다: `POST /api/records/<app.model>/columns/`(보기 권한, 고를 수 있는 열 = `columns` + `fields` − `body`, 빈 목록이면 기본으로), 목록 응답의 `columns`·엑셀 받기가 그 열을 쓰고 `default_columns`·`all_columns`를 함께 싣는다. `Spec.overdue`는 기한 지난 미완료 건을 거르는 탭 키로, 목록 응답이 그 건수를 `overdue`로 싣는다. 한눈에 보기는 `core/api/hub.py` `/api/hub/?group=<묶음>` 하나로 묶음 안 목록마다 탭별 건수·지연·7일 안 기한(DB 기한 칸)과 「주의 필요」(기한 순 8건)를 받는다(메뉴 권한·기록 보기 권한이 없는 목록은 빠지고, 묶음을 볼 수 없으면 404). `Spec.sections`는 기록 화면 구역 카드(구역 이름, 칸들): 상세 응답 `sections`(`sections_of`, 빠진 칸은 「기타」)로 내려가고, 기한 칸(`DUE_NAMES`)은 필드에 남은 날수 `due`(`due_of`)가 붙는다. `Spec.body`는 칸 표 대신 아래 「본문」 구역으로 보일 긴 글 칸(문서 개정 본문): 상세 응답 `body`에 직전 개정과의 줄 비교(`difflib`)를, 양식지 `body`에 본문을 싣는다. 모델에 `print_head()`가 있으면 양식지 머리 칸을, `print_more()`가 있으면 표를 더 붙인다(출하성적서). 모델에 `revision_rows()`가 있으면 양식지 「개정 이력」은 그것으로 만든다. `Spec.ack`는 「읽었음 (열람 확인)」 버튼(`POST …/<id>/ack/`, 보기 권한): 본인 열람 기록(`qms.DocumentRead`)을 하위 표 `reads`에 남기고, 상세 응답 `can_ack`가 버튼 표시를 정한다. 생산실적 인계 결재는 `POST /api/records/core.workresult/<id>/handover/`(비밀번호, `rules.handover`: 공정 담당자 `Process.owner` 본인만)이고, 상세 응답 `handover`(담당자·결재자·일시·`can_sign`)가 「인계 결재」 버튼을 정한다. 결재된 실적은 `is_approved`로 잠긴다. `Spec.actions`는 기록 화면 버튼으로 부를 모델 메서드(키, 이름): 상세 응답 `actions`(수정 권한이 있고 잠기지 않았으며 `can_<키>()`가 참인 것만)가 버튼을 정하고, `POST /api/records/<app.model>/<id>/action/<키>/`(`RecordActionView`, 수정 권한·잠금 검사, 목록에 없는 키는 404)가 실행한다(FAI 「검사기준 특성 불러오기」). `Child.inline`은 하위 표에서 바로 고칠 칸(하위 설명서 `edit`의 일부): 수정 권한이 있고 잠기지 않았으면 상세 응답 하위 표에 `inline`(입력 칸)과 줄마다 `values`·`version`이 붙고, `POST /api/records/<app.model>/<id>/children/<accessor>/`(`RecordChildrenView`, `{rows: [{id, version, values}]}`)가 고친 줄을 한 거래로 저장한다(틀린 줄은 `rows`에 줄별 오류, 아무것도 저장 안 함). FAI 양식 3의 측정 결과·판정·계측기 |
| `numbering.py` | 채번 규칙(`NumberRule` 틀 문자열) 해석: 틀 검사(`check_rule`), 다음 번호 계산(`next_number`), 긴 번호 풀이(`describe`), 개정 자동 채움(`next_revision`), LOT 번호(`next_lot_number`, 대상 LOT 규칙 → 없으면 `L-YYMMDD-001`). 코드 묶음은 `CodeGroup`(화면에서 추가, 자릿수·글자 종류), 코드값은 `CodeValue`. 대상은 품번·문서·양식(`DocumentForm.code`)·LOT. 화면 칸(`plate`)·저장 전 시험 번호(`sample`)도 여기서 만든다. 화면은 공용 드롭다운 `frontend/src/components/NumberPicker.tsx`(품번·LOT·문서·양식 등록)와 블록 규칙 만들기 `frontend/src/pages/NumberingPage.tsx`(`/app/numbering`). 기본 규칙 묶음은 `number_presets.py`(「기본 규칙 넣기」·`number_presets` 명령). 일괄 재채번은 `renumber.py`(`renumber 규칙 --plan/--apply` 명령, 화면 「번호 일괄 바꾸기」 `frontend/src/pages/RenumberModal.tsx`) |
| `api/` | DRF 기반 JSON API: 로그인·`/api/auth/me/`, 오류 응답 형식(`exceptions.py`), 모델 권한(`permissions.py`). 업무 규칙은 `core/rules.py`·모델 `save()`를 그대로 쓴다 |
| `api/master.py` | 품번·BOM·라우팅 `/api/core/items/`(목록·`?export=xlsx`·생성·`<id>/` 조회·저장), 공정 `/api/core/processes/` 표 조회·저장, 번호 자동 부여 `/api/core/numbering/item-options/`(규칙·토큰별 선택지)·`/api/core/numbering/item-preview/`(다음 번호 미리보기), 엑셀 일괄 등록 `/api/core/import/profiles/`·`/api/core/import/`(`commit=0` 미리보기, `1` 확정). 저장 규칙은 `core/rules.py`(`save_item`·`save_table`)를 쓴다. 라우팅은 고친 줄의 순서를 먼저 빈 번호로 옮긴 뒤 저장하므로 끌어서 순서를 맞바꿔도 한 번에 저장된다. 품번 조회는 공정별 관리계획서 검사 항목 `checks`와 설비 선택지 `equipment_options`를 함께 보낸다(화면 `RoutingBlocks.tsx`) |
| `management/commands/` | `backup`, `restore`, `link_masters`(기존 글자 칸 → 거래처·부서·사용자 연결, 기본은 미리보기) |
| `static/qms/` | `fiori.css`(디자인 토큰, `DESIGN.md`), `shell.js`, `nc_form.js`, `number_rule.js` |

### qms (`qms/`)

| 파일 | 역할 |
| --- | --- |
| `models.py` | 검사기준 `InspectionSpec`·항목 `Characteristic`, 검사 `Inspection`·측정값 `Measurement`, 계측기 `Gauge`(측정 범위 표 `ranges` JSON: 항목별 하한·상한·단위·분해능, 규격을 잴 수 있는지 `fits`), 검사원 자격 `Qualification`, 관리계획서 `ControlPlan`·`ControlPlanLine`·FMEA 조치 `FmeaAction`(재평가 S·O·D, AP는 `action_priority`), 4M 변경 `ChangeRequest`, 고객 규칙 `CustomerRule`·클레임(8D) `CustomerClaim`, `Scar`, 문서 `Document`(주관 부서 `department`)·양식 `DocumentForm`(결재서별 입력·출력 양식, 연결 기록 `target`, 입력 항목 정의 `fields` JSON)·양식 기록 `FormRecord`(Approvable, 값 `values` JSON을 양식 항목대로 검사, 표 항목은 `[{열: 값}]`, 양식지 `print_head`·`print_table`·`print_more`)·`DocumentRevision`(시행일 `effective_on`)·열람 확인 `DocumentRead`·배포 `DocumentDistribution`(승인 개정만, 회수일)·기록 보존 기간 `RetentionRule`(기록 종류별 연수, 자동 삭제 없음), 문서 등급·상태·다음 검토일은 `Document`가 계산, 규격 `Standard`(CSR은 고객사 필수)·조항 `Clause`(규격+번호 하나, 적용 제외는 사유 필수)·조항 근거 문서 `ClauseDocument`·회사 인증서 `Certificate`(인증 규격만, 갱신은 새 행), 심사 증적 `AuditChecklist`·`AuditItem`(`clause_ref` → 조항)·`Evidence`, `Capa`, 내부심사 `InternalAudit`·`AuditFinding`(`clause_ref` → 조항), 품질비용 `QualityCost`(PAF 구분, `kpi.quality_costs`가 부적합 실패비용과 합쳐 월별 집계), 계층 감사 `LpaAudit`(계층별 주기 `FREQ_DAYS`, 만들면 질문별 결과 생성)·`LpaResult`(NG는 즉시 조치 필수), PPAP `PpapSubmission`·`PpapElement`, 초도품 검사(FAI, AS9102) `FaiReport`(Approvable, 자동 번호 `FAI-YYMMDD-001`, 부분 FAI는 승인된 기준 FAI, 결과 계산, 「검사기준 특성 불러오기」 `load_spec_characteristics`)·양식 2 `FaiMaterial`·양식 3 `FaiCharacteristic`(불합격 → 부적합·LOT 보류, 승인 후 하위 줄 잠금), 경영검토 `ManagementReview`·`ManagementReviewAction`, 리스크·기회 `Risk`(점수 = 발생가능성 × 영향, 재평가 점수), 품질목표 `QualityObjective`(KPI 지표는 방향·단위 고정, 상태 = 최근 월 실적)·월 실적 `ObjectiveResult`(비우면 `kpi.value`로 채움), 교육 `Training`·참석 `TrainingAttendance`(점수 0~100)·역량 평가 `Competency`(공정 또는 기술, 수준 1~4, 유효기한), 고객 만족도 `CustomerSatisfaction`(고객 구분 거래처, 점수 0~100), 엑셀 양식 `ExcelTemplate`, 현장 메모 `Memo`·`MemoPhoto`, 대시보드 배치 `DashboardLayout` |
| `apps.py` | `ensure_roles`: migrate 후 역할 그룹(품질엔지니어·품질팀장·검사원)과 권한 재설정 |
| `views.py` | 옛 주소 → 새 화면 넘김, 심사 자료 계산·ZIP·권한(`_pack_data`·`_pack_allowed`·`audit_pack_zip`), 엑셀 양식 출력. 나머지 화면의 자료는 API(`qms/api`)가 `qms/widgets.py`·`overview.py`·`kpi.py`·`spc.py`로 만든다 |
| `rules.py` | 검사 판정·입고 업무 규칙(기존 `views.py`에서 옮김). 화면과 API가 함께 쓴다 |
| `api/` | 공장 종합현황 `GET /api/qms/overview/`, 내 할 일 `GET /api/qms/todo/`, 위젯 배치 저장 `POST /api/qms/dashboard/` |
| `api/memos.py` | 현장 메모 `/api/qms/memos/`(`?ct=앱.모델&id=` 기록에 붙은 메모, 없으면 현장 메모함·추가), `<id>/`(작성자가 고치기), `<id>/link/`(현장 메모함을 종류+번호로 기록에 붙이기). 연결 대상과 권한은 `qms/memo.py`(`TARGETS`·`ATTACHABLE`)를 쓴다 |
| `api/inspections.py` | 검사 입력·검사 목록 API. `/api/qms/inspect/`의 `queue/`(검사 대기: 그 구분이 걸리는 LOT·승인 기준·미검사·잔량 > 0·보류 아님, `?export=xlsx`)·`stock/`(재고 LOT 검사 현황: 잔량 > 0인 LOT마다 해당 검사 구분 — 작업지시 없으면 수입, 있으면 공정, 완제품이면 출하 — 의 최신 판정·대기·기준 없음과 다음 할 일, 공정 `stage`(마지막 작업 실적 공정 → 작업지시 공정 → 입고)와 `stages` 순서, 할 일 먼저·오래된 순 500건, `?q=`. 열린 보류 LOT은 `rows`에서 빼서 `held`에 보류 부적합과 함께)·`lot/`(LOT 조회)·`receive/`(입고 등록)·`form/<lot>/<spec>/`(측정 양식)·`check/`(입력 즉시 판정)·`submit/`(판정 저장), `/api/qms/inspections/`(목록·`?export=xlsx`)·`ledger/`(검사 관리대장: `?type=&item=&q=&page=`, 품목을 고르면 검사항목 열·줄별 측정값, `?export=xlsx`)·`<id>/`(조회)·`<id>/document/`(성적서, `?export=xlsx`). 판정 규칙은 기존 `/inspect/` 화면과 같은 공용 함수를 쓰고, 성적서 내용은 `Inspection.document()`가 만든다 |
| `api/specs.py` | 검사기준서 API `/api/qms/specs/`(목록·`?export=xlsx`·생성), `<id>/`(조회·저장), `new-revision/`, `approve/`, `revision-log/`, `document/`(`?export=xlsx`). 규칙은 `qms/rules.py`(`save_spec`·`spec_version`·`compare_specs`)를 쓴다. 다운로드 형식은 DRF가 `?format=`을 가로채므로 `?export=`로 고른다 |
| `api/documents.py` | 문서 체계 `/api/qms/documents/matrix/?q=`: 부서별 결재서와 입력·출력 양식 칩(보기 권한 `qms.view_document`). 응답의 `technical`은 검사기준서·관리계획서·FMEA 조치의 건수와 목록 주소(각 보기 권한이 있는 것만). 칩 주소는 `target_url`: 연결 없음 → 양식 기록 대장 `/app/documents/forms/<id>`, `ledger:<구분>` → `/app/ledger?type=`, 그 밖 → 그 기록 목록(`app_href`) |
| `api/clauses.py` | 규격 조항 매트릭스 `/api/qms/clauses/matrix/?standard=`(보기 `qms.view_clause`): 조항마다 근거 문서·증적 수(조항에 연결된 심사 항목의 증적)·열린 지적(중·경부적합 중 CAPA 없음 또는 미종결)과 상태(적용 제외·지적 있음·빈칸·근거 부족·충족), 상태별 건수, 고른 규격의 지금 인증서(`certificate`: 번호·인증기관·유효기한·남은 날). 인증서 PDF 읽기 `POST /api/qms/clauses/certificate-read/`(인증서 추가·수정 권한, 10MB까지, 저장 안 함): `qms/certread.py`가 라벨 옆 값을 골라 인증 규격(번호)·번호·기관·범위·발행일·유효기한을 돌려준다. 조항 증적 묶음 `GET /api/qms/clauses/evidence-zip/?standard=[&clause=]`(보기 `qms.view_clause`): 조항 폴더별 근거 문서 최신 승인본(`qms.view_documentrevision`)·증적 첨부(`core.view_attachment` + `can_view_target`, 첨부 다운로드와 같은 검사)·인증서(`qms.view_certificate`)와 `목록.csv`(못 넣은 파일은 이유를 적음) |
| `api/forms.py` | 양식 기록 대장 `/api/qms/forms/<id>/`(양식·항목·기록, 보기 `view_documentform`+`view_formrecord`), 항목 정의 `fields/` PUT(`change_documentform`), 새 기록 `records/` POST(`add_formrecord`, 작성자 = 요청자, `{rows:[…]}`면 엑셀 붙여넣기로 여러 건을 한 트랜잭션에 저장 — 한 줄이라도 틀리면 전부 취소), 고침 `/api/qms/formrecords/<id>/` PATCH(`change_formrecord`). 항목 검사·승인 뒤 잠금은 모델이 막고, 승인은 기록 화면 |
| `api/plans.py` | 관리계획서 API `/api/qms/plans/`(목록·`?export=xlsx`·생성), `<id>/`(조회·저장), `new-revision/`, `approve/`, `revision-log/`, `make-specs/`(검사기준 초안), `document/`, `copy/`(다른 품목의 단계별 최신 관리계획서를 초안으로 복사, 이미 있는 단계는 건너뜀). 고객사별 8D 기한 표는 `qms/api/views.py`의 `/api/qms/customer-rules/` |
| `overview.py` | 공장 종합현황 카드 계산 (`/overview/` 화면과 API가 공유) |
| `training.py` | 역량 매트릭스: 작업자·칸(공정 또는 기술)별 최신 평가 `latest_competencies`, 표 `matrix` (API `/api/qms/training/matrix/`, 화면 `/app/skills`) |
| `due.py` | 기한·대기 항목 계산 (내 할 일과 `notify`가 공유). 역량 평가 만료 `expiring_competencies`. 수입검사 샘플링 조정 제안 `sampling_suggestions`, MSA 부적합 계측기 `msa_rejects`, 반복 부적합 묶음 `repeat_ncs`(부적합 기록 화면 안내 띠는 `core/api/records.py` `_notices`가 함수 안에서 불러 쓴다) |
| `widgets.py` | 대시보드 위젯 목록·역할별 기본 배치·격자 자리 잡기(`place`) |
| `process_monitor.py` | 공정 현황(`/api/qms/process-monitor/`, 작업지시 보기 권한): 진행 중 작업지시 품목별 라우팅 공정 순서대로 실적 합계와, 관리계획서 줄의 공정으로 붙인 검사 특성의 SPC 상태(최근 5점 경보 → 경보, Cpk 1.33 미만 → 주의). 측정값 보기 권한이 없으면 SPC는 빼고 보낸다. 카드 상세 `step_detail`(`/api/qms/process-monitor/<품목>/<공정 순서>/`)은 그 공정의 최근 실적 20건, 공정 특성의 관리도와 최근 측정값, 이 공정을 거친 LOT의 검사·부적합(발견 공정이 이 공정인 부적합 포함)을 보내고, 측정값·검사·부적합 보기 권한이 없으면 그 칸은 비운다(null). 화면은 `frontend/src/pages/ProcessMonitor.tsx` |
| `spc.py`, `kpi.py`, `similar.py`, `memo.py`, `review.py` | 관리도·Cpk, KPI 집계(월별 KPI·납기 준수율 `otd`, 공급자·고객 성적표 `suppliers`·`customers`), 재발 방지 유사 사례, 메모 연결, 경영검토 입력 자동 요약(품질 성과·고객 피드백(만족도·OTD)·품질목표 달성·직전 조치·리스크·기회 등록부). `qms/api/analysis.py` `KpiView`는 올해 품질목표(`objectives`, 품질목표 보기 권한)도 내려 주고, 할 일·KPI 화면 맨 위 그래프(`frontend/src/components/KpiCharts.tsx`, 라이브러리 없이 SVG)가 쓴다 |
| `management/commands/` | `collect`(CSV 측정값 자동 수집), `notify`(기한 알림 메일·Teams) |

### frontend (`frontend/`)

React 19·TypeScript·Vite·Ant Design 새 화면. 개발 PC에서 `npm run build`로 `frontend/dist/`를 만들고 그 결과를 저장소에 함께 넣는다. Django는 `/app/` 아래 모든 주소에 `dist/index.html`을 내려 주고(`core/views.py` `spa`), JS·CSS는 whitenoise가 `/static/app/`에서 제공하므로 운영 PC에는 Node가 필요 없다. 지금은 `/app/overview`·`/app/todo`·`/app/specs`(목록·`:id` 기록 페이지·`:id/print` 인쇄)·`/app/inspect`(스캔·`:lot/:spec` 측정)·`/app/inspections`(목록·`:id` 기록 페이지·`:id/print` 성적서 인쇄)·`/app/ledger`(검사 관리대장 IQC·LQC·OQC, 새 줄 입력은 `/api/qms/inspect/` lot·form·check·submit 재사용)·`/app/documents`(문서 체계: 부서별 결재서 × 입력·출력 양식 칩, `forms/:id` 양식 기록 대장)·`/app/clauses`(규격 조항 매트릭스)·`/app/items`(목록·`:id` 속성·BOM·라우팅)·`/app/processes`·`/app/customer-rules`(표 편집)·`/app/plans`(목록·`:id` 기록 페이지·`:id/print` 가로 인쇄)·`/app/r/:app/:model/:id/print`(기록 양식지: `/api/records/<앱.모델>/<번호>/document/`, 구역은 `recordspec.DOCS` 또는 모델의 `print_table`, 옛 `/print/`는 여기로 넘김)·`/app/import`(엑셀 일괄 등록 미리보기·확정)·`/app/trace`(LOT 계보 그림·이력)·`/app/memos`(현장 메모함)·`/app/audit`가 있고 데이터는 API로만 받는다. `core/api/views.py`에는 LOT 찾기(`/api/core/lots/?q=`, 번호·품번·품명·공급자 일부)·LOT 계보와 이력(`/api/core/trace/?lot=`)·통합 검색(`/api/search/`)·품번 조회(`/api/items/`)·감사 추적(`/api/audit-log/`, 승인자만)·개정 이력 확정(`/api/revision-log/<id>/approve/`)이 있다.

| 위치 | 역할 |
| --- | --- |
| `src/main.tsx` | 라우터(`basename="/app"`)·테마·쿼리 클라이언트 |
| `src/api/` | `client.ts`(CSRF·오류 형식·세션 만료 시 로그인 이동), `auth.ts` |
| `src/layout/AppLayout.tsx`, `src/theme.ts` | 상단 바·사이드 메뉴, Fiori 색 토큰(라이트·다크) |
| `src/pages/`, `src/components/` | 화면(`Login`, `Overview`, `Todo`, `specs/SpecList`·`SpecPage`·`SpecPrint`, `inspect/InspectPage`·`MeasurePage`, `inspections/InspectionList`·`InspectionPage`·`InspectionPrint`, `Trace`, `Memos`, `AuditLog`)과 공통 부품(`Tile`, `DataList`, `EditGrid`, `RecordPage`, `SaveBar`, `SignModal`, `DocumentView`, `PrintPage`, `CommandPalette`, `MemoPanel`, `RelationsPanel`(연결 탭), `AttachmentPanel`(첨부 탭), `lotOptions`) |
| `src/api/specs.ts`, `src/api/inspect.ts`, `src/app.css`, `src/lib/` | 검사기준서·검사 입력 API 호출, 화면 스타일(`DESIGN.md`), 붙여넣기 분해(`tsv.ts`)·최근 본 기록(`recent.ts`)·샘플링 선택지(`sampling.ts`) |

전환 검토와 단계 계획은 `docs/architecture-migration-plan.md`에 있다.

### personal (`personal/`)

`LeaveProfile`·`LeaveUse`(연차), `Payslip`·`PayLine`(급여). 화면은 `/app/me`(`frontend/src/pages/MyLeavePay.tsx`), API는 `personal/api.py`(`/api/personal/me/`, `/api/personal/leave/<id>/`, `/api/personal/payslip/(<id>/)`, `/api/personal/payslip/read/`, 언제나 요청 사용자 것만). 옛 `/me/`는 새 화면으로 넘긴다. 급여명세 등록·수정은 `PayslipDrawer.tsx`(multipart, 수당·공제 줄은 JSON)로 하며 관리 화면 등록은 없앴다. 첨부한 PDF는 `personal/pdftext.py`(표준 라이브러리만, 글자 위치로 항목·금액 짝을 맞춤, 빈 사용자 암호의 RC4 PDF는 풀어 읽음)가 읽어 칸을 채우고, 읽기 API는 아무것도 저장하지 않는다. 명세서 파일은 `data/private/`(MEDIA_ROOT 밖)에 저장하며, 소유자 전용 뷰에서만 내려받을 수 있다.

## 의존 방향

- `qms` → `core`: qms 모델이 `Lot`, `Nonconformance`, `Approvable` 등을 참조한다.
- `core` → `qms`: 모듈 수준에서 import하지 않는다. 필요한 곳에서만 `apps.get_model('qms', ...)`(`Shipment.clean`의 4M 확인)이나 함수 안 지연 import(`core/admin.py`의 CAPA 링크·유사 사례·관련 기록)로 참조한다.
- `qms` → `personal.pdftext`: 모델이 없는 PDF 글자 꺼내기 함수만 쓴다(`qms/certread.py`).
- `personal`: core·qms 모델을 import하지 않는다. 권한 부여만 `qms/apps.py`의 `ensure_roles`가 한다.

## 모듈 설정

- 어느 모델·주소가 어느 모듈인지는 `core/modules.py`의 `MODULES`·`BASE_MODELS`·`BASE_PATHS` 한 곳에서 정한다. 새 모델·새 주소를 만들면 여기에 등록해야 `core/tests_modules.py`의 전수 테스트가 통과한다.
- 화면 묶음은 `GROUPS`(솔루션 → 모듈 키, 켜는 순서). `/api/core/modules/`에 `{group, enabled}`를 보내면 그 순서(끌 때는 거꾸로)로 한 트랜잭션에서 바꾼다.
- 켜짐 상태는 `core.ModuleSwitch`(행이 없으면 켜짐). 요청마다 한 번 조회하고 캐시하지 않는다.
- `core.middleware.ModuleGate`가 인증 뒤에 꺼진 모듈의 화면·API를 닫는다. 쿼리 인자로 기록 종류를 받는 첨부·메모 API는 뷰에서 `check_label`로 막는다. 메뉴는 `core/nav.py` `visible_nav`가, React는 `/api/auth/me/`의 `modules`로 걸러 낸다.

## 요청 흐름과 화면

- 서버 템플릿 화면은 관리 화면(`/admin/`, `templates/admin/base_site.html`의 회색 상단 바 + `qms_sidebar.html` 사이드바)과 인쇄용 `print.html`, 메일 본문 `_nc_mail_body.html`뿐이다. 업무 화면은 모두 React(`/app/`)로 옮겼다.
- 새 React 화면은 `/app/`, JSON API는 `/api/`(`core/api`·`qms/api`)에 있다. 기존 화면과 같은 로그인 세션·권한을 쓴다.
- URL은 `config/urls.py` 한 곳에 있다. `/admin/`은 기준정보·전체 기록이고, 옛 서버 화면 주소(`/todo/`·`/overview/`·`/inspect/`·`/trace/`·`/nc/new/`·`/kpi/`·`/suppliers/`·`/audit-pack/`·`/memo/*`·`/me/`·`/search/` 등)는 로그인한 사용자를 새 화면(`/app/...`)으로 넘기기만 한다(쿼리 문자열 유지, 권한은 API가 검사한다). 첨부 내려받기·급여명세 파일·인쇄·`/audit-pack/zip/`·`/nc/<번호>/photos.zip`은 파일을 돌려주는 주소라 서버에 남았다. `/`는 `/app/todo`로 보내고, 부적합 간편 등록 새 화면 `/app/nc-new`는 `/api/core/nc-quick/`로 `core/views.py`의 양식·저장 함수(`QuickNcForm`·`save_quick_nc`)를 쓴다. 옛 화면 주소 → 새 화면 주소 짝은 `core/nav.py` `APP_PAGES` 한 곳에 둔다(사이드바·me API·검색이 `app_href`로 바꾼다). LOT 이력 링크는 `core/relations.py` `trace_url`이 만든다.
- 첨부 파일(`/media/`)은 `staff_member_required`로 로그인한 스태프만 받을 수 있다.

## 데이터와 설정

| 항목 | 위치 / 환경변수 |
| --- | --- |
| 데이터 폴더 | `data/` (`QMS_DATA_DIR`로 변경) |
| DB | `data/db.sqlite3`, PostgreSQL은 `QMS_DB_NAME`·`QMS_DB_USER`·`QMS_DB_PASSWORD`·`QMS_DB_HOST`·`QMS_DB_PORT`. SQLite는 `transaction_mode='IMMEDIATE'`, `timeout=20`으로 쓰기를 순서대로 처리한다(동시 저장 시 부적합 번호 중복·"database is locked" 방지). PostgreSQL은 동시 저장을 막지 않으므로, 자동 번호(부적합 `NC-`, CAPA `CAPA-`)는 `core/models.py` `save_numbered`가 savepoint 안에서 저장하고 같은 번호가 이미 있으면 다음 번호로 다시 매긴다(최대 5회). 백업·복원은 `pg_dump`·`pg_restore`(`core/management/commands/backup.py` `run_pg`) |
| 첨부 | `data/media/`, 기록 첨부(`Attachment`)는 `data/attachments/`, 개인 명세서는 `data/private/`, 들여오기 원본(`ImportLog`)은 `QMS_IMPORT_DIR`(기본 `data/imports/`) (뒤의 셋은 `/media/` 주소로 닿지 않음) |
| 로고·회사 이름 | `data/brand/logo.svg|png|jpg`, `data/brand/name.txt`(첫 줄, 내보내기 머리띠. `core/views.py` `find_brand_name`) |
| 비밀키 | `data/secret_key.txt` 자동 생성, 또는 `QMS_SECRET_KEY` |
| 서버 | `QMS_DEBUG`(기본 1), `QMS_ALLOWED_HOSTS` |
| 메일 | `QMS_SMTP_HOST`·`QMS_SMTP_PORT`·`QMS_SMTP_USER`·`QMS_SMTP_PASSWORD`·`QMS_SMTP_TLS`·`QMS_MAIL_FROM`, 알림 대상 `QMS_NOTIFY_EMAILS`, `QMS_TEAMS_WEBHOOK` |

마이그레이션은 `core/migrations`, `qms/migrations`, `personal/migrations`에 있다. `서버시작.bat`이 켤 때마다 `migrate --check`로 갱신할 것이 있는지 보고, 있으면 `backup`(실패 시 중단) 후 `migrate --noinput`을 실행한다.
