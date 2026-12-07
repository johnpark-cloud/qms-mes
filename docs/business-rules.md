# 핵심 업무 규칙

이 문서의 규칙은 품질 체계(IATF 16949 대응)의 근거다. 사용자 승인 없이 약화·우회·삭제하지 않는다. 규칙은 화면이 아니라 모델(`clean()`/`save()`), 관리 화면 권한 메서드, 서버 뷰에서 강제한다. 새 화면이나 입력 경로(API, 엑셀 가져오기, 자동 수집)를 추가해도 같은 모델 검증을 거쳐야 한다.

위치는 2026-10-28 기준 코드에서 확인했다. 규칙을 바꾸면 이 문서와 테스트도 함께 고친다.

## 1. LOT 추적과 보류 인터록

| 규칙 | 위치 |
| --- | --- |
| 부적합이 새로 등록되면 그 LOT과 모든 하위 계보 LOT(`Lot.descendants()`)에 보류(`Hold`)를 만든다. | `core/models.py` `Nonconformance.save` |
| 보류 중인 LOT은 다른 LOT에 투입(`LotLink`)할 수 없다. | `LotLink.clean` → `Lot.assert_usable('투입')` |
| 보류 중인 LOT으로 생산실적을 등록할 수 없다. | `WorkResult.clean` → `assert_usable('실적 등록')` |
| 보류 중인 LOT은 출하할 수 없다. | `Shipment.clean` → `assert_usable('출하')` |
| 위 세 검사(와 4M 초품 출하 차단)는 새로 만들 때뿐 아니라 기존 기록의 LOT을 바꿔 저장할 때도 한다. LOT을 바꾸지 않는 정정(수량·메모)은 LOT이 보류여도 허용한다. | `core/models.py` `lot_changed` |
| 계보는 자기 자신 투입과 순환을 허용하지 않는다. | `LotLink.clean` |
| 생산실적: 라우팅에 있는 공정만, 양품+불량 ≤ 투입, 재작업 ≤ 양품, 이전 공정 양품 실적이 있어야 다음 공정 등록, LOT 품번 = 작업지시 품번. | `WorkResult.clean` |
| 공정 인계 결재: 공정에 공정 담당자가 정해져 있으면 그 공정 양품 실적에 담당자의 인계 결재(비밀번호 재입력)가 있어야 다음 공정 실적을 등록한다. 담당자 본인만, 양품 실적만, 한 번만 결재한다. 결재된 실적은 잠기고 수정 요청 승인 후에만 고친다. 담당자가 없는 공정은 기존 규칙(양품 실적)만 본다. | `WorkResult.clean`·`save`, `core/rules.py` `handover`, `Process.owner` |
| VoC(고객 불만) 접수는 연동 부적합(발생 유형 CLAIM)을 자동 생성한다(→ 보류). 이 부적합은 NCR 목록에 나오지 않는다. | `qms/models.py` `CustomerClaim.save` |
| 부적합 수정에서 발생 유형은 공급업체·사내 공정만 새로 고를 수 있다. 고객 불만·반품·출하검사로 바꾸는 요청은 서버가 거부한다(이미 그 값인 옛 행은 그대로 저장). | `core/api/records.py` `RecordDetailView.patch`, `core/recordspec.py` `SIGN_CHOICES` |
| 원자재가 아닌 LOT에 투입 LOT이 없으면 "계보 미등록"으로 표시한다. | `Lot.lineage_gap` |

## 2. 부적합 처분 (MRB)

| 규칙 | 위치 |
| --- | --- |
| 처분은 등록과 동시에 입력할 수 없다(먼저 등록·보류). | `Nonconformance.clean` |
| 처분하려면 품질팀장(또는 시스템 관리자)이 승인자이고, 처분 저장 때 본인 비밀번호를 다시 입력한다. | `Nonconformance.clean`, `core/rules.py` `sign_disposition`(비밀번호 확인, admin 폼 `clean`이 호출)·`dispose_nc`(처분 없는 서명 거부) |
| 처분 전에 보완 필수 칸(부적합 유형·선별 결과·격리 수량, 공정 내부·출하검사는 발견 공정까지)을 채워야 한다. | `Nonconformance.missing_fields`, 부적합 폼 `_post_clean` |
| 재작업·수리는 부적합 발견 이후 그 LOT의 재검사 합격 기록이 있어야 한다. | `Nonconformance.clean` |
| 특채는 고객 승인 문서번호가 필요하다. | `Nonconformance.clean` |
| 재작업·수리·특채(`RELEASING`)만 보류를 해제한다. 폐기·반품은 보류를 유지한다. | `Nonconformance.RELEASING`, `save` |
| 처분하면 종결 일시가 기록되고, 종결된 부적합은 잠긴다(수정 요청 승인 또는 시스템 관리자만 수정). 실패비용·고객 통보일·시정조치 필요·메일 발송 일시(`AFTER_APPROVAL`)는 종결 뒤에도 기록한다. | `Nonconformance._check_closed_lock`(모델 save), 화면은 `core/rules.py` `nc_locked_fields`·`core/admin.py` `_open` |
| 종결된 부적합의 보류 인터록 칸(LOT·발견 일시·처분·특채 승인번호, `INTERLOCK`)은 시스템 관리자·수정 승인으로도 바꿀 수 없다. | `Nonconformance._check_closed_lock` |

## 3. 승인 서명과 잠금

| 규칙 | 위치 |
| --- | --- |
| 승인 대상(`Approvable`: 검사기준, 관리계획서, 4M 변경, 설계변경(ECO), 문서 개정, PPAP, 경영검토, 초도품 검사(FAI))은 승인 서명 화면에서만 승인된다. 승인자는 품질팀장 그룹이나 시스템 관리자이고, 비밀번호를 다시 입력한다. | `core/views.py` `approve`, `core/models.py` `is_approver` |
| 승인된 기록은 수정할 수 없다. 새 개정을 만든다. | `Approvable.save`, `Characteristic.save`, `ControlPlanLine` 저장 |
| 검사·문서 기준은 "승인된 최신 개정"이 최신 승인본이다. | `InspectionSpec.current` |
| BOM 단계(품목 구분)별 기본 검사: 원자재(부품) = 수입, 반제품 = 공정, 완제품 = 출하. 새 기준서는 구분을 비우면 이 값으로 만든다(화면은 품번을 고를 때 자동 선택, 바꿀 수 있음). LOT에 걸리는 검사(검사 대기·재고 LOT 검사 현황·LOT 스캔 버튼)는 이 기본 검사 + 그 품목에 기준서가 있는 구분이다. 작업지시 유무로 정하지 않는다. 판정 규칙(승인된 기준만 등)은 그대로다. | `InspectionSpec.BY_ITEM_TYPE`·`types_for`, `qms/api/inspections.py` `_relevant`·`_checks`·`StockView`, `qms/api/specs.py` `SpecListView.post` |
| 문서 개정은 원본 파일, 본문, 문서 내용(`sections`: 절 제목·글·표) 중 하나가 있어야 한다. 새 개정에 모두 없으면 직전 개정(등록 순)의 본문·문서 내용을 복사한다. 문서 내용은 절 제목 필수·절 100개·열 20개·줄 500개 이하이며 빈 줄은 버린다(`clean_sections`). 승인된 개정은 본문·문서 내용도 잠긴다(`Approvable.save`). 문서 종류·등급은 목록에서만 고른다(`DOC_TYPES`, `LEVELS`). | `DocumentRevision.clean`/`save`/`fill_body` |
| 외부 문서는 발행처, 양식 등급 문서는 보존 기간(년)이 있어야 한다. 검토 주기는 1개월 이상, 상위 문서는 돌고 돌 수 없다. 문서 상태(작성 중·시행·개정 중·폐기)와 다음 검토일은 저장하지 않고 계산한다. | `Document.clean`/`status`/`next_review_on` |
| 개정 시행일은 승인일보다 앞설 수 없다. 문서 배포는 승인된 개정만, 부서나 사람 중 하나가 있어야 하고 회수일은 배포일보다 앞설 수 없다. 새 개정 승인·문서 폐기 뒤 회수 안 한 배포본은 회수 대상이다. | `DocumentRevision.clean`, `DocumentDistribution.clean`, `qms/due.py` `document_recalls` |
| 기록 보존 기간은 기록 종류마다 하나, 1년 이상이다. 보존 기간이 지나도 기록을 자동으로 지우지 않는다. | `RetentionRule.clean` |
| 문서 열람 확인은 승인된 개정에만 남고, 한 사람이 한 개정에 한 줄이다. 내 할 일에는 최근 30일 안에 승인된 최신 개정 중 안 읽은 것만 뜬다. | `DocumentRead.clean`, `qms/due.py` `unread_documents` |
| 검사기준 저장은 `qms.rules.save_spec`이 한다(admin과 같은 잠금: `save_with_lock`). 기준서 속성과 검사항목 줄을 한꺼번에 저장하고 하나라도 잘못이면 아무것도 저장하지 않는다. 다른 기준서의 항목 id는 400으로 거부한다. 동시 수정은 `spec_version`(기준서·항목 이력 중 가장 큰 `history_id`)이 달라지면 409 `다른 사람이 먼저 고쳤습니다. 다시 불러오세요.`다. 항목 삭제는 `delete_characteristic` 권한이 필요하다(역할 그룹에는 없어 사실상 시스템 관리자만). | `qms/rules.py` `save_spec`·`spec_version`, `qms/api/specs.py` |
| 4M 변경 중 고객 통보 대상은 고객 승인 문서번호가 있어야 승인할 수 있다. 진행 단계가 보류·반려이거나 고객 승인 상태가 고객 반려면 승인할 수 없다. 진행 단계 「승인 완료」는 승인 서명으로만 된다(수정 드롭다운에 없음, `recordspec.SIGN_CHOICES`). 고객 승인 상태 「고객 승인」은 고객 승인 문서번호가 있어야 한다. | `ChangeRequest.clean`/`save` |
| PPAP: 제출(S) 요소마다 증적이 있어야 PSW를 승인할 수 있다. 승인 후에는 제출일·고객 승인일만 기록할 수 있다. | `PpapSubmission.clean`/`save`, `PpapElement` 저장 |

### 개정 이력(RevisionLog)

| 규칙 | 위치 |
| --- | --- |
| 개정 이력은 신청자가 변경 내용·사유(둘 다 필수)로 신청하면 "대기"이고, 승인자(`is_approver`)가 비밀번호를 다시 입력하면 "확정"이다. | `core/rules.py` `request_revision_log`·`confirm_revision_log`, API `POST /api/revision-log/<id>/approve/` |
| 확정된 개정 이력은 수정·삭제할 수 없다. 오류 문구는 `확정된 개정 이력은 수정할 수 없습니다.` | `core/models.py` `RevisionLog.save`·`delete` |
| 승인 서명과 확정 이력을 함께 남기는 경우(`approve_and_log`)는 한 트랜잭션이라 한쪽이 실패하면 둘 다 취소된다. | `core/rules.py` `approve_and_log` |
| `RevisionLog`도 `history = HistoricalRecords()`로 변경을 남긴다. | `core/models.py` |

## 4. 삭제와 수정 요청

| 규칙 | 위치 |
| --- | --- |
| 관리 화면에서 삭제는 시스템 관리자(슈퍼유저)만 할 수 있다. 역할 그룹에도 core·qms의 `delete_` 권한이 없다(검사원의 측정값 삭제만 예외). | `core/admin.py` `BaseAdmin.has_delete_permission`, `qms/apps.py` `ensure_roles` |
| 일반 사용자는 본인 비밀번호와 사유로 삭제·수정 요청을 하고, 시스템 관리자가 승인한다. 승인된 수정은 1회만 잠금을 푼다. | `core/models.py` `EditRequest.decide`, `core/rules.py` `check_edit_request`·`submit_edit_request`(관리 화면 요청 화면과 records API가 함께 씀), `core/records.py` |
| 부적합을 삭제하면 그 부적합이 만든 보류만 함께 지운다. 같은 LOT의 다른 부적합 보류는 남는다. | `core/records.py` `delete_record` |
| 다른 기록이 참조(PROTECT)하는 기록은 지울 수 없다. | `EditRequest.decide`, `records.blockers` |
| 시스템 관리자는 요청 없이 바로 수정·삭제한다. 모든 변경은 simple-history 이력에 남는다. | `records.can_edit_locked` |

## 5. 검사 판정

| 규칙 | 위치 |
| --- | --- |
| 승인된 검사기준으로만 검사할 수 있고, 검사기준 품번 = LOT 품번이어야 한다. 새 검사는 그 품번·검사구분의 승인된 최신 개정(`InspectionSpec.current`)으로만 만든다(지난 개정 금지). | `qms/models.py` `Inspection.clean` |
| 검사항목과 관리계획서 항목은 하한(LSL)이 상한(USL)보다 크면 저장하지 않는다(`하한이 상한보다 클 수 없습니다.`). 같으면 허용한다. 모델 `clean()`에서 검사하므로 admin과 API 모두 적용된다. 이미 저장된 행은 바뀌지 않는다. | `qms/models.py` `check_limits`, `Characteristic.clean`, `ControlPlanLine.clean` |
| 관리계획서 항목의 S·O·D는 1~10만 저장한다(`1~10으로 적으세요.`). PFMEA↔관리계획서 정합성(AP H인데 권고 조치 없음, 심각도 9 이상인데 특별특성 없음, 특별특성인데 고장모드·S·O·D 빈칸, 고장모드에 관리 없음)은 상세 화면 경고일 뿐 저장·승인을 막지 않는다. | `qms/models.py` `ControlPlanLine.clean`, `qms/rules.py` `plan_checks` |
| FMEA 조치는 관리계획서 항목마다 조치·담당자·기한을 둔다. 재평가 S·O·D는 1~10만 받고, 완료일은 재평가 S·O·D가 모두 있어야 저장된다. 승인된 계획서의 항목에도 조치를 기록한다(항목 값 자체는 잠금 유지, 다음 개정에서 고친다). 기한 7일 안·지난 미완료 조치는 내 할 일·알림에 뜬다. | `qms/models.py` `FmeaAction.clean`, `action_priority`, `qms/due.py`, `qms/tests_fmea.py` |
| 판정은 모든 검사항목에 측정값이 있어야 한다. 하나라도 규격(LSL/USL) 밖이면 불합격이다. | `Inspection.finalize`, `Measurement.passed` |
| 불합격이면 부적합을 자동 생성한다(→ 계보 보류). | `Inspection.finalize` |
| 판정된 검사와 그 측정값은 수정할 수 없다. | `Inspection.save`, `Measurement.clean` |
| 검사원 자격: 그 검사구분에 자격 기록이 하나라도 있으면, 유효기한 안의 자격자만 판정할 수 있다. | `Inspection.finalize` |
| 같은 LOT·같은 검사구분에 판정된 검사가 있으면 새 검사를 만들 수 없다. 처분 전인 부적합(`closed_at` 없음)이 있을 때만 재검사(재작업·수리 후)를 허용한다. 판정 전 검사는 세지 않는다. | `Inspection.clean` |
| 초도품 검사(FAI, AS9102): 부분 FAI는 같은 품목의 승인된 FAI를 기준으로 골라야 한다. 특성이 없거나 판정(합격·불합격)이 빈 특성이 있으면 승인할 수 없다. 결과는 계산값이다(불합격 하나라도 → 불합격, 특성이 있고 모두 합격 → 합격, 그 밖은 빈칸). | `qms/models.py` `FaiReport.clean`, `FaiReport.result` |
| FAI 승인 후에는 보고서와 양식 2(`FaiMaterial`)·양식 3(`FaiCharacteristic`) 줄의 추가·수정·삭제를 모두 거부한다. 기록 화면에서는 하위 표가 `lock_parent='fai'`로 잠긴다. | `qms/models.py` `Approvable.save`, `_fai_child_lock`, `core/recordspec.py` |
| FAI 특성: 교정 기한이 지난 계측기는 거부하고(측정값과 같은 문구), 검사기준 항목이 이어져 있으면 계측기 측정 범위(`fits`)도 검사한다. 하한·상한과 숫자 측정값이 있으면 판정을 자동으로 정한다. 불합격이면 부적합(LOT = 보고서 LOT)을 한 번만 자동 등록해 LOT·하위 계보를 보류한다. | `qms/models.py` `FaiCharacteristic.clean`/`save` |
| 양식 3 표 바로 입력(`Child.inline`: 측정 결과·판정·계측기): `POST /api/records/qms.faireport/<id>/children/characteristics/`는 그 보고서의 줄만, 하위 기록 수정 권한·잠금·줄별 동시 수정(version) 검사 뒤 한 거래로 저장한다. 한 줄이라도 검증에 걸리면 전부 되돌린다(불합격 부적합 자동 등록 포함). inline 밖 칸은 거부한다. | `core/api/records.py` `RecordChildrenView` |
| 「검사기준 특성 불러오기」는 미승인이고 특성이 없는 FAI에서만 된다(품목의 승인된 최신 검사기준서). 서버 동작 `POST /api/records/qms.faireport/<id>/action/load_spec_characteristics/`는 설명서 `Spec.actions`에 있는 이름만, 수정 권한과 잠금 검사 뒤 실행한다(그 밖은 404). | `qms/models.py` `FaiReport.load_spec_characteristics`, `core/api/records.py` `RecordActionView` |
| 검사 입력 화면의 "판정"은 전부 저장되거나 아무것도 저장되지 않는다. | `qms/rules.py` `submit_inspection`(뷰 `inspect_submit`이 호출), `Inspection.finalize`(`transaction.atomic`) |

## 6. 계측기 교정

| 규칙 | 위치 |
| --- | --- |
| 다음 교정일 = 최근 교정일 + 교정 주기(개월). 달 끝을 넘으면 그달 마지막 날(1/31 + 1개월 = 2/28). 옛 교정 주기(일) 칸은 남아 있으나 쓰지 않는다(마이그레이션 qms 0016이 일 → 개월로 채움). | `Gauge.next_due`, `add_months` |
| 측정값에 계측기를 적으면, 검사일이 다음 교정일을 지났거나 사용 중지된 계측기는 거부한다. | `Gauge.usable_on`, `Measurement.clean` |
| 계측기를 하나라도 등록한 뒤부터, 검사 입력 화면(기존·React)의 판정은 계량형 항목마다 계측기가 정해져야 한다(React 화면은 항목별 `gauges`만 쓴다. 전체 기본 `gauge`는 없다). 항목별 계측기도 교정 기한을 검사한다. 설비 수집(`collect`)과 관리 화면 입력은 제외. | `qms/rules.py` `submit_inspection` |
| 검사 입력 화면은 계량형 항목마다 검사항목의 계측기 종류(비면 관리계획서 측정방법)가 종류·이름에 들어간 계측기를 미리 고른다. 사용 중이고 교정 기한 안인 계측기만 고른다. 그중 측정 범위 표(`Gauge.ranges`, 줄마다 항목·하한·상한·단위)의 한 줄이 규격 LSL~USL을 덮는(단위는 SI 접두어로 환산) 것 중 범위가 가장 좁은 것을 고르고, 없으면 범위를 모르는 같은 종류 계측기(번호순 첫 번째)를 고른다. 범위가 규격을 덮지 못하는 계측기는 고르지 않는다. 고른 계측기가 없으면 화면에 "측정할 수 있는 계측기가 없습니다"와 까닭(대장에 없음·모두 기한 지남/중지·범위가 규격에 적합하지 않음)을 알린다. 미리 고르기일 뿐 판정 때 교정 기한 검사는 그대로 한다. | `qms/rules.py` `pick_gauge`·`gauge_note`, `qms/api/inspections.py` `FormView` |
| 측정값에 계측기를 적을 때 그 계측기의 측정 범위가 검사항목 규격을 덮지 못하면(`Gauge.fits`가 거짓) 거부한다. 범위를 등록하지 않았거나 항목에 규격 한계가 없으면 모르는 것으로 보아 막지 않는다. 기본 단위가 같으면 SI 접두어(n·μ·m·c·k·M·G)로 환산해 비교하고(`unit_factor`), 기본 단위가 다르면 덮지 못하는 것으로 본다. 검사 입력 드롭다운은 같은 판정(`fitting_gauges`)으로 걸러 맞는 계측기만 보여 준다. | `Gauge.fits`, `Measurement.clean`, `qms/rules.py` `fitting_gauges` |
| 교정 14일 전부터 내 할 일·알림에 표시한다. | `qms/due.py` |
| 같은 품번·같은 부적합 유형이 최근 90일 동안 CAPA 없이 3건이면 내 할 일·알림·부적합 화면에서 CAPA를 제안한다(강제하지 않음). CAPA를 만든 부적합까지는 세지 않는다. | `qms/due.py` `repeat_ncs`, `core/api/records.py` `_notices` |
| 교정 이력(`GaugeCalibration`)이 합격이면 계측기의 최근 교정일을 그 교정일로 앞당긴다(더 옛날 날짜면 그대로). 불합격이면 최근 교정일은 그대로 두고 계측기를 사용 중지해 측정을 거부한다. 교정일은 오늘 이후일 수 없고, 결과·교정일은 등록 후 기록 화면에서 고치지 않는다(새 이력으로 바로잡음). | `GaugeCalibration.clean`·`save`, `core/recordspec.py` `qms.gaugecalibration` |
| 측정시스템 분석(`MsaStudy`) GR&R은 원자료 파일(부품·측정자·반복·측정값)을 평균·범위법(AIAG)으로 계산하거나 %GRR·ndc를 직접 받고, 판정은 숫자로만 정한다: %GRR 10 이하 적합, 30 이하 조건부, 30 초과 또는 ndc 5 미만 부적합(입력한 판정은 무시). 틀이 맞지 않는 파일은 저장하지 않는다. 그 밖의 종류는 판정을 직접 고른다. 분석일은 오늘 이후일 수 없고, 등록 후에는 비고만 고친다. | `MsaStudy.clean`, `qms/msa.py`, `core/recordspec.py` `qms.msastudy` |
| 계측기의 최근 MSA가 부적합이면 계측기 기록 화면에 개선·재분석 안내만 띄운다(측정은 막지 않음). | `core/api/records.py` `_notices` |
| 사용 중인 계측기의 가장 최근 MSA가 부적합이면 내 할 일·알림 메일에 「MSA 부적합 계측기」로 띄운다. 다시 분석해 적합이 나오면 사라진다. 측정은 막지 않는다(2026-11-27 사용자 결정). | `qms/due.py` `msa_rejects` |
| 수입검사 샘플링 조정 제안: 현재 승인된 수입검사 기준 개정 × 공급사별로 최근 1년 첫 판정(재검사 제외)을 본다. 최근 5건 중 2건 이상 불합격이면 「강화 검토」, 최근 10건 연속 합격이면 「완화 검토」를 내 할 일·알림 메일에 띄운다. 제안만 하고 샘플링을 바꾸거나 검사를 막지 않는다. 기준서를 개정하면 새 개정부터 다시 센다(2026-11-27 사용자 결정). | `qms/due.py` `sampling_suggestions` |
| 설비 다음 예방보전일 = 최근 예방보전일 + 예방보전 주기(일). 주기를 적으면 최근 예방보전일도 있어야 한다. 보전 이력(`PmRecord`)이 예방이면 설비의 최근 예방보전일을 그 실시일로 앞당긴다(더 옛날 날짜면 그대로, 사후·예지·개선은 바꾸지 않음). 실시일은 오늘 이후일 수 없고, 구분·실시일은 등록 후 기록 화면에서 고치지 않는다. | `Equipment.clean`·`next_pm`, `PmRecord.clean`·`save`, `core/recordspec.py` `core.pmrecord` |
| 설비 비가동(`Downtime`)은 정지 시작이 지금(+5분 여유) 이후일 수 없고, 정지 종료가 시작보다 빠를 수 없다. 종료가 비면 진행 중이며 정지 시간(분)은 종료가 있을 때만 계산한다. 생산·출하를 막지 않는다 | `Downtime.clean`·`duration_min` / `core/tests_downtime.py` |
| 회사 인증서는 인증 규격에만 등록하고 유효기한은 발행일보다 앞설 수 없다. 유효기한 90일 전부터 내 할 일·알림에 「회사 인증서 만료」로 띄운다(같은 규격에 더 늦게 끝나는 인증서가 있으면 뺀다). 알림만 하고 막지 않는다. | `Certificate.clean`, `qms/due.py` `expiring_certificates` |
| 다음 예방보전일이 지났거나 7일 안에 오는 설비(폐기 제외)를 내 할 일·알림에 띄운다. 생산관리 모듈을 끄면 띄우지 않는다. 기한이 지나도 작업지시·실적·출하는 막지 않는다(알림만). | `qms/due.py` `equipment_pm` |

측정값 입력(검사 입력 화면, `collect` 자동 수집)은 NaN·무한대 값을 거부한다. `collect`는 읽을 수 없는 CSV를 `error/` 폴더로 옮기고 다음 파일을 계속 처리한다(`qms/rules.py` `measurement`, `qms/management/commands/collect.py`).

## 7. SPC

| 규칙 | 위치 |
| --- | --- |
| 부분군 n=1이면 I-MR, 2~10이면 X̄-R. 경보는 관리한계 이탈, R/MR 이탈, 중심선 한쪽 연속 9점이다. | `qms/spc.py` `control_chart` |
| 부분군 크기가 섞이면 가장 최근 부분군과 같은 크기의 부분군만 관리도에 쓴다(섞인 채로는 관리도를 못 그려 경보가 꺼지므로). | `Characteristic.spc_series` |
| 특별특성(CC·SC)은 합격 검사라도 그 검사에서 경보가 나면 부적합을 등록한다(→ 보류). 일반 항목은 내 할 일에만 표시한다. | `Inspection._special_spc_check`, `qms/due.py` |

## 8. 4M 변경과 초품

| 규칙 | 위치 |
| --- | --- |
| 승인되고 적용 일시가 지난 4M 변경은, 적용 일시 이후 그 품번의 합격 검사(초품)가 나올 때까지 출하를 막는다. | `ChangeRequest.awaiting_first_article`, `core/models.py` `Shipment.clean`, 내 할 일 표시는 같은 기준으로 `qms/due.py` |
| 4M 진행 단계(작성 중·검토 중·보류·반려·승인 완료)와 고객 승인 상태(해당 없음·요청 전·승인 요청·고객 승인·고객 반려)는 저장 칸이다. 승인 서명이 되면 단계는 「승인 완료」로 바뀌고, 고객 통보가 아니면 고객 승인 상태는 「해당 없음」이다. 보류·반려 건은 내 할 일 「승인 대기」에서 뺀다. 4M 양식지 끝 「개정 이력」 표는 변경 이력(simple-history)에서 만든다. | `ChangeRequest.clean`/`save`, `qms/due.py`, `core/api/records.py` `_history_table` |
| 설계변경(ECO) 개정은 비우면 그 품목의 다음 개정으로 채우고, 같은 품목에 같은 개정은 둘 수 없다. 시행일은 승인일보다 앞설 수 없다. 승인 때 BOM을 「승인 시점 BOM」으로 남기고 잠근다. 품목·LOT의 개정은 그 날짜에 시행 중인 승인 ECO 중 가장 늦은 것이다. | `EngineeringChange.clean`/`save`, `Item.revision_on`, `Lot.item_revision`, `core/tests_eco.py` |
| 시행된 ECO 뒤 그 품목의 합격 검사(초품)가 없으면 기록 화면에 경고 띠만 띄운다. 출하·저장은 막지 않는다(막으려면 업무 규칙 변경 승인 필요). | `EngineeringChange.first_article`, `core/api/records.py` `_notices` |

## 9. 클레임·SCAR·CAPA·내부심사

| 규칙 | 위치 |
| --- | --- |
| 8D 기한은 고객사별 규칙(봉쇄 D3 시간, 원인 D4·대책 D5·종결 D8 일, 기본 24시간·5·10·60일)을 따르고, D1~D8이 모두 채워져야 종결한다. D1~D3은 D3, D4는 D4, D5는 D5, D6~D8은 D8 기한을 따르며 내 할 일·지연 표시는 지금 단계의 기한으로 센다. 규칙은 D3 ≤ D4 ≤ D5 ≤ D8 순서여야 저장된다. | `CustomerRule.clean`, `CustomerClaim.clean`·`step_due`·`current_due`·`delay` |
| SCAR는 공급자 회신 없이 종결할 수 없다. | `Scar.clean` |
| CAPA 유효성은 조치 완료 후 확인일·확인자와 함께 기록하고, "유효"여야 종결한다. | `Capa.clean` |
| 내부심사는 실시일이 있어야 하고, CAPA가 연결되지 않은 중·경부적합 발견사항이 있으면 종결할 수 없다. 구분 「공급자 심사(2자)」는 심사 대상 공급자(거래처 구분 공급자)가 있어야 저장된다. 공급자 성적표는 그 공급자의 최근 심사 실시일과 종결 안 된 심사의 CAPA 없는 중·경부적합 수를 보이며, 제안 등급에는 넣지 않는다(`qms/kpi.py` `suppliers`). | `InternalAudit.clean` |
| 품질비용(COPQ)은 금액이 0보다 커야 한다. 월별 집계에서 내부 실패 = 부적합 실패비용(`Nonconformance.cost`) + 「내부 실패」 기록, 외부 실패 = 클레임 보상 + 특별 운송 + 기타. 기존 KPI `copq`(품질목표 COPQ 지표)는 부적합 실패비용만 그대로 센다. 차단 없음. | `qms/models.py` `QualityCost.clean`, `qms/kpi.py` `quality_costs`, `qms/tests_copq.py` |
| LPA(계층 감사)는 만들 때 체크리스트 질문마다 결과 줄이 생긴다. 결과가 NG이면 내용·즉시 조치가 있어야 저장된다. 공정·계층마다 마지막 감사일 + 주기(1층 1일·2층 7일·3층 30일)가 오늘이거나 지나면 내 할 일·알림에 뜬다(경고만, 차단·부적합 자동 등록 없음). | `qms/models.py` `LpaAudit.save`, `LpaResult.clean`, `qms/due.py` `lpa_due`, `qms/tests_lpa.py` |
| 경영검토는 검토 기간 끝이 시작보다 앞설 수 없고, 검토 결과(9.3.3)가 있어야 승인된다. 승인 후 회의록은 잠기고(`Approvable.save`), 조치 사항은 계속 기록한다. 품질 성과·이전 조치 상태는 등록할 때 비어 있을 때만 채운다(사람이 적은 글은 덮지 않음). | `ManagementReview.clean`/`save`, `qms/review.py` |
| 리스크·기회 등록부(ISO 9001 6.1): 발생가능성·영향은 1~5, 점수(곱)와 재평가 점수는 모델이 계산한다. 점수 12점 이상 리스크는 대응 조치·담당자·기한이 있어야 저장되고(기회는 예외), 완료일을 넣으려면 재평가(발생가능성·영향)가 있어야 한다. 대응 기한 7일 안·지난 미완료 건은 내 할 일·알림에 「리스크·기회 대응 기한」으로 뜬다. 경영검토를 등록할 때 「리스크·기회 조치의 효과성」이 비어 있으면 등록부 현황(진행·높음·기한 지남·검토 기간 완료와 재평가 점수)으로 채운다. | `Risk.clean`/`save`, `qms/due.py`, `qms/review.py` `risks` |
| 품질목표(ISO 9001 6.2): 달성 계획(무엇·자원·담당·기한)이 없으면 저장하지 않는다. KPI 지표(PPM·부적합 비용은 이하, 초도 합격률·D3 준수율은 이상)는 달성 기준·단위를 모델이 정한다. 월 실적은 달 첫날로 맞추고 목표마다 한 달 한 건이며, 실적을 비우면 그 달 KPI 값으로 채우고 값이 없으면 거부한다. 상태는 가장 최근 월 실적이 목표를 만족하면 달성, 아니면 미달, 실적이 없으면 실적 없음이다. 경영검토 품질 성과에 그 해 목표 달성 현황과 미달 목록을 넣는다. | `QualityObjective.clean`/`save`/`status`, `ObjectiveResult.save`, `qms/kpi.py` `value`, `qms/review.py` `objectives` |
| 교육·역량(IATF 16949 7.2.1): 역량 평가는 공정 또는 기술 중 하나가 있어야 하고 수준은 1~4다. 참석 점수는 0~100이다. 같은 작업자·같은 칸은 가장 최근 평가(평가일, 같으면 나중 등록)만 매트릭스·만료 알림에 쓴다. 유효기한 30일 안·지난 최신 평가는 내 할 일·알림에 나온다. 참석 결과는 판정 칸이라 기록 화면에서 고치지 않는다(등록·관리 화면). | `Competency.clean`/`save`, `TrainingAttendance.clean`, `qms/training.py`, `qms/due.py` `expiring_competencies` |
| 생산실적의 불량 유형별 수량(`DefectEntry`)은 0보다 커야 하고 합계가 실적의 불량 수량을 넘을 수 없다. 실적의 불량 수량도 유형별 합계보다 적게 고칠 수 없다. 합계가 불량 수량보다 적으면 실적 기록 위에 경고만 한다 | `DefectEntry.clean`, `WorkResult.clean`, `core/api/records.py` `_notices` / `core/tests_defectentry.py` |
| 생산실적 작업자의 그 공정 최신 역량 평가가 없거나 수준 3 미만이거나 유효기한이 지났으면 실적 기록 위에 경고만 한다(교육·역량 모듈이 켜져 있을 때). 실적 저장은 막지 않는다 | `qms/training.py` `operator_warning`, `core/api/records.py` `_notices` / `core/tests_workresult_ext.py` |

## 10. 권한과 개인정보

| 규칙 | 위치 |
| --- | --- |
| 역할 그룹(품질엔지니어·품질팀장·검사원)과 권한은 migrate 때마다 다시 설정된다. 권한을 바꾸려면 이 함수를 고친다. | `qms/apps.py` `ensure_roles` |
| 품질팀장 그룹이 승인자다. | `core/models.py` `APPROVER_GROUP`, `is_approver` |
| 연차·급여(`personal`)는 본인 기록만 조회·다운로드한다. 시스템 관리자도 남의 것은 볼 수 없다. 명세서 파일은 `/media/` 밖(`data/private/`)에 둔다. 연차 사용 표는 합계와 같은 입사 기념일 기간으로 보여 준다. 명세서를 지우거나 파일을 바꾸면 옛 파일도 지운다. 화면 이름(`__str__`)에는 날짜·일수를 넣지 않는다(삭제 확인 화면·변경 로그 노출 방지). | `personal/api.py` `PayslipView`, `personal/views.py`, `personal/models.py` `private_storage`, `Payslip.save`, `_delete_payslip_file` |
| 추적성 조회(LOT 이력)(`/trace/`)는 `core.view_lot` 권한이 있어야 본다. | `core/views.py` `trace`, `core/nav.py` |
| `/media/` 아래 파일(부적합 사진·메모 사진·거래처 인증서 등)은 로그인한 스태프만 받을 수 있다. | `config/urls.py` `/media/` |
| 기록 첨부(`Attachment`)는 `/media/` 밖(`data/attachments/`)에 두고 `/attachments/<id>/`로만 받는다. 받으려면 `core.view_attachment` 권한과 첨부가 붙은 기록의 보기 권한이 모두 있어야 하고, 그 기록이 있어야 한다. 개인 앱(`PRIVATE_APPS`) 기록에는 붙일 수도 받을 수도 없다. 올리기(`/api/attachments/`)는 `core.add_attachment`와 대상 기록 보기 권한이 필요하다. 관리 화면에서는 첨부를 추가하지 않고, 관리 화면 삭제는 시스템 관리자만 한다. 기록 화면의 지우기(`DELETE /api/attachments/<id>/`)는 올린 사람(올리기 권한이 있을 때)과 시스템 관리자만 하고, 붙은 기록이 승인돼 잠겼으면(설명서 `lock_parent` 포함) 시스템 관리자도 400이다(2026-11-16 사용자 결정). 첨부 행을 지우면 파일도 지우고, 행은 simple-history에 파일 이름·지운 사람·시각으로 남는다. 기록 화면 변경 이력 탭은 그 기록의 첨부·메모 이력도 보기 권한(`core.view_attachment`·`qms.view_memo`)이 있으면 함께 보인다. | `core/views.py` `can_view_target`·`attachment_download`, `core/api/attachments.py` `AttachmentDetailView`, `core/api/records.py` `RecordHistoryView`, `core/models.py` `attachment_storage` |
| 검사원은 계측기 교정 이력과 문서(결재서·개정본·양식)를 보기만 하고, 문서 열람 확인을 남긴다. 고치거나 새 개정을 올리지 못한다(2026-11-27 사용자 결정). | `qms/apps.py` `ensure_roles` |
| 부서·거래처·사용자 정의 필드의 추가·수정은 품질팀장(과 시스템 관리자)만 한다. 품질엔지니어·검사원은 보기만 한다. | `qms/apps.py` `TEAM_LEAD_ONLY`, `ensure_roles` |
| 사용자·조직도(`/api/core/org/`)는 시스템 관리자만 열고 바꾼다(서버 검사). 새 사용자·역할 변경·관리자 권한 변경·비밀번호 초기화는 관리자 비밀번호 재입력, 비밀번호는 `AUTH_PASSWORD_VALIDATORS` 통과. 사용자는 삭제하지 않고 비활성, 자기 계정 비활성·관리자 해제 금지. 계정 변경은 `LogEntry`, 인사 정보(`Member`)는 simple-history에 남는다. | `core/api/users.py` `OrgView` |
| 새 기록 화면(`/app/r/<app>/<model>/<id>`)과 records API는 설명서(`core/recordspec.py` `SPECS`)에 등록된 모델만 연다(그 밖은 404). 목록·상세·변경 이력 탭은 그 모델의 `view_` 권한으로 서버가 검사한다(변경 이력 탭은 `view_` 권한자에게 보인다, 2026-11-13 사용자 결정). 전체 감사 추적 화면(`/app/audit`)은 그대로 품질팀장 전용이다. | `core/api/records.py`, `core/recordspec.py` |
| 기록 화면의 범용 저장(`PATCH /api/records/<label>/<id>/`)은 `change_` 권한, 설명서 `Spec.edit` 칸만 받는다. 서명 칸(`SIGN_FIELDS`: 승인자·승인 일시·판정 등)은 설명서에 넣을 수 없고(테스트가 검사) 보내면 400이다. 저장은 ModelForm 검증 + `validate_constraints` → `rules.save_with_lock`(승인 잠금·수정 승인 1회 소모)이고, 이력 번호(`version`)가 다르면 409다. 승인은 `rules.approve`(품질팀장·비밀번호)로만 한다. | `core/api/records.py`, `core/recordspec.py` `SIGN_FIELDS`, `core/rules.py` |
| 기록 화면의 부적합 처분은 `POST /api/records/core.nonconformance/<id>/dispose/`(`change_nonconformance` 권한)로만 하고, 관리 화면과 같은 `rules.dispose_nc`(MRB 비밀번호·필수칸·모델 `clean` 처분 규칙·보류 해제)를 거친다. 처분·특채 승인번호·보류 해제 일시는 `SIGN_FIELDS`라 범용 저장으로 보낼 수 없다(400). 보류는 설명서 `edit`가 비어 있어 범용 저장이 403이고, 수정·삭제 요청은 404다. 처분·특채 승인번호는 부적합 설명서 `sign`에 있다(4M 변경의 고객 승인 문서번호는 승인 전 입력 칸). | `core/api/records.py` `RecordDisposeView`, `core/rules.py` `dispose_nc`, `core/recordspec.py` |
| CAPA·클레임·SCAR 종결은 `POST /api/records/<label>/<id>/close/`(설명서 `close=True`, `change_` 권한)로 하고, 종결일은 서버가 넣는다. 모델 `clean`(8D 전 단계·SCAR 회신·CAPA 유효)이 같은 문구로 막고(400), 이미 종결된 기록은 400이다. `closed_at`은 `SIGN_FIELDS`라 범용 저장으로 바꿀 수 없다. 내부심사도 같은 「종결」로 닫고 `InternalAudit.clean`(실시일, CAPA 없는 중·경부적합 발견사항)이 막는다. | `core/api/records.py` `RecordCloseView`, `core/rules.py` `close_record` |
| PPAP 요소는 PSW 승인 후 기록 화면에서 고칠 수 없다: 설명서 `lock_parent='submission'`이라 `locked`로 보이고 범용 저장은 409다(시스템 관리자 포함). 모델 `PpapElement.save`도 그대로 막는다. | `core/recordspec.py`, `core/api/records.py` `_parent_locked` |
| 기록 화면은 설명서 `Spec.edit` 칸만 고친다(외래키·일시 포함). 서명·처분 칸, 부적합의 LOT·발견 일시, 실적·출하의 LOT, 자동 번호, 붙어 있는 부모(문서·심사·PPAP·작업지시·실적의 공정 단계), 품번·코드는 넣지 않으며 보류 LOT 실적·출하 차단과 양품+불량 ≤ 투입은 모델 `clean`/`save`가 그대로 막는다. 일반 메뉴는 `app_href`로 새 화면 주소를 내보내고, 사용자·모듈 설정·관리자 화면(`/admin/`)는 시스템 관리자에게만 보인다. | `core/recordspec.py`, `core/nav.py` `app_href`, `core/models.py` |
| 기록 화면 「새로 만들기」(`POST /api/records/<label>/`)는 설명서 `Spec.create`가 있는 모델(작업지시·생산실적·출하·거래처·부서·채번 코드값·채번 규칙)만 열고 `add_` 권한을 서버에서 검사한다. `Spec.create` 밖의 칸은 거부하고, 모델 폼 `full_clean` → `rules.save_with_lock`으로 저장하므로 보류 LOT 실적·출하 차단 등 모델 규칙이 그대로 적용된다. `created_by`·`operator`가 비어 있으면 요청 사용자로 넣는다. | `core/api/records.py` `RecordListView.post`, `core/recordspec.py` `creator` |
| 연결 패널(`/api/relations/<app.model>/<id>/`)은 그 기록 보기 권한이 있어야 열리고, 사용자가 볼 권한이 없는 표의 묶음은 개수도 알리지 않는다. 개인 앱·이력 표·사용자 계정은 연결 대상이 아니다. | `core/api/views.py` `RelationsView`, `core/relations.py` |
| 엑셀 일괄 등록은 대상(품번·작업지시)의 추가·변경 권한이 모두 있어야 올릴 수 있다(기존 행을 덮어쓰므로). 각 행은 모델 검증(`full_clean`)을 거치고, 한 행이라도 틀리면 전체를 되돌린다. | `core/views.py` `import_view`, `core/importer.py` |
| 인쇄·승인·삭제 요청 경로는 개인 자료와 계정·세션 등 시스템 기록(`personal`, `auth`, `admin`, `sessions`, `contenttypes`)을 열지 않는다. | `core/views.py` `_get_record` |
| 엑셀 양식 출력은 읽기 전용 메서드만 호출한다. 개인·인증 앱(`PRIVATE_APPS`)은 양식 대상과 심사 증적·PPAP 요소의 기록 종류에서 제외하고, 값을 따라가다 그 앱 기록에 닿으면 칸을 비운다. 기록 화면에서 PPAP 요소의 증적 기록은 `EVIDENCE_RECORDS`(관리계획서·검사기준·검사·4M 변경) 가운데 그 제출 품목의 기록만 서버가 받는다(그 밖은 400). | `qms/models.py` `PRIVATE_APPS`, `ExcelTemplate.fill`, `report_safe`, `core/recordspec.py` `generic_target` |
| 품질 KPI(실패비용 포함)는 `qms.view_customerclaim`, 공급자 성적표는 `qms.view_scar`, SPC 관리도는 `qms.view_measurement`, 내 할 일 목록 위젯은 `core.view_nonconformance` 권한이 있어야 본다. 검사원은 KPI·공급자 화면을 볼 수 없다. | `qms/views.py`, `qms/widgets.py`, `core/nav.py` |
| 공급자 성적표의 제안 등급은 기간 성적으로 계산한다: A 불합격률 ≤1%·PPM ≤100·SCAR 회신 준수 ≥90%·납기 준수 ≥95%, B ≤3%·≤500·≥80%·≥90%, C ≤10%·≤2000·-·≥80%, 그 밖은 D(값이 없는 지표는 따지지 않고, 검사·PPM·SCAR·납기가 모두 없으면 제안 없음). 납기 준수 = 기간 안 납기인 발주 줄(취소 발주 제외) 중 다 받았거나 납기가 지난 줄을 판정하고, 마지막 입고 LOT 날짜가 납기일 이하로 발주 수량을 다 받으면 준수다(`supplier_delivery`). 거래처는 공급자 이름과 같은 거래처(공급자 구분)로 찾는다. 「등급 반영」(`POST /api/qms/suppliers/grade/`)은 `core.change_partner` 권한이 있어야 하고(없으면 403), 공급자 구분 거래처·A~D만 받으며(400), 등급·평가일을 거래처 이력에 남긴다. 등급을 자동으로 바꾸지 않는다. | `qms/kpi.py` `suggest_grade`, `qms/api/analysis.py` `SupplierGradeView` |
| 납기 준수율(OTD) = 출하일(현지 날짜)이 납기 이하인 출하 ÷ 납기를 아는 출하. 납기는 출하의 「약속 납기」, 비우면 수주 품목의 납기(약속 납기, 없으면 요청 납기), 그것도 없으면 LOT 작업지시의 납기이고, 둘 다 없으면 집계에서 뺀다. 고객 만족도 평가는 고객 구분 거래처만 고를 수 있고 종합·세부 점수는 0~100이다(모델 `clean()`). 고객 평가 API는 `qms.view_customersatisfaction` 권한이 있어야 한다(없으면 403). 경영검토 「고객 피드백」은 등록할 때 비어 있으면 기간 요약으로 한 번 채운다. | `core/models.py` `Shipment.due`·`on_time`, `qms/kpi.py` `otd`·`customers`, `qms/models.py` `CustomerSatisfaction`, `qms/review.py` `customer_feedback` |
| 발주는 공급·외주 구분 거래처에만 내고, 거래 중지 공급자는 새 발주·공급자 변경을 막는다(이미 낸 발주의 정정은 막지 않음). 발주 품목 수량은 0보다 커야 한다. 입고 LOT의 발주 품목은 LOT 품목과 같아야 하고, 취소일이 있는 발주로는 새 입고를 연결할 수 없다. LOT 공급자·거래처를 비우면 발주 공급자로 채운다. 초과 입고는 막지 않는다 | `core/models.py` `PurchaseOrder.clean`, `Lot.clean` / `core/tests_purchase.py` |
| 재고 잔량 = LOT 수량 − 투입(계보) − 출하 + 재고 조정. 투입·출하 초과는 막지 않고 재고 현황에 「재고 부족」 경고만 한다. 재고 조정 수량은 0이 아니어야 하고, 조정 후 잔량이 0보다 작아지면 저장을 막는다. 보류 LOT도 폐기·반품 조정은 된다. 보류 LOT 잔량은 가용에서 뺀다. 재고 현황 API는 `core.view_lot` 권한이 있어야 한다 | `core/models.py` `Lot.on_hand`, `StockAdjustment.clean`, `core/inventory.py` / `core/tests_inventory.py` |
| 수주는 고객 구분 거래처만 받고, 거래 중지 고객은 새 수주·고객 변경을 막는다(이미 받은 수주의 정정은 막지 않음). 수주 품목 수량은 0보다 커야 한다. 작업지시·출하의 수주 품목은 품목이 같아야 하고, 취소일이 있는 수주로는 새 출하를 연결할 수 없다. 출하 고객사를 비우면 거래처·수주 고객 이름으로 채우고, 셋 다 없으면 저장을 막는다 | `core/models.py` `SalesOrder.clean`, `SalesOrderLine`, `WorkOrder.clean`, `Shipment.clean` |
| 강화 검사 대상 공급자(등급 C·D 또는 상태 조건부 승인·거래 중지)의 LOT은 수입검사 입력 화면(`watch`)과 LOT 기록 화면 위 안내 띠에 경고만 띄운다. 입고·검사·판정은 막지 않고 검사기준 샘플링도 바꾸지 않는다. LOT의 거래처 연결이 먼저, 없으면 공급자 이름이 같은 공급자 거래처를 본다. | `core/models.py` `Partner.watch_message`, `Lot.supplier_watch`, `qms/api/inspections.py`, `core/api/records.py` `_notices` |
| KPI는 소속 부서 것만 본다(`/kpi/` 화면과 내 할 일 KPI 위젯 모두). 부서는 역할 그룹 묶음이고 지금은 `품질`(품질엔지니어·품질팀장·검사원)뿐이다. PPM·1회 합격률(FPY)·8D·실패비용·부적합 유형 파레토는 품질, 공정 수율은 품질·생산 부서 KPI다. 품질팀장·시스템 관리자는 모든 부서 KPI를 본다. KPI 위젯은 `/kpi/`와 같은 `qms.view_customerclaim` 권한도 있어야 보인다. 부서를 늘리려면 `DEPARTMENTS`에 그룹을 더한다. | `qms/kpi.py` `DEPARTMENTS`·`KPI_DEPARTMENTS`·`can_see`, `qms/views.py` `kpi_view`, `qms/widgets.py` `kpi_allowed` |

### 모듈 설정

| 규칙 | 위치 |
| --- | --- |
| 모듈은 시스템 관리자만 켜고 끈다(명시 권한이 있어도 일반 사용자는 불가). 기본 플랫폼(홈·LOT·부적합·보류·기준정보·시스템·개인)은 끌 수 없고, 스위치 행은 지우지 않는다. | `core/admin.py` `ModuleSwitchAdmin`, `core/models.py` `ModuleSwitch.clean` |
| 의존 모듈: 4M 변경·설계변경(ECO)은 검사, 내부심사는 CAPA가 켜져 있어야 켠다. 켜진 의존 모듈이 있으면 그 대상은 끌 수 없다. | `core/modules.py` `requires`, `ModuleSwitch.clean` |
| 꺼진 모듈의 화면·API는 일반 사용자에게 404(API는 `code: module_inactive`), 시스템 관리자는 GET만 되고 쓰기는 403이다. 첨부·메모·관련 기록·인쇄·자동완성도 대상 기록의 모듈로 판정한다. | `core/middleware.py` `ModuleGate`, `core/modules.py` `check_label` |
| 열린 기록이 있는 모듈은 끌 수 없고 기록 번호를 보인다: 완료 안 된 작업지시, 미판정 검사, 초품 합격 전 4M(승인된 것), 미종결 CAPA·클레임·SCAR·내부심사, 미승인 PPAP. | `core/modules.py` `open_records`, `ModuleSwitch.clean` |
| 꺼진 모듈에서도 시스템 관리자는 열린 기록을 닫을 수 있다: CAPA·클레임·SCAR·내부심사(지적) 관리 화면 변경 폼, CAPA·클레임·SCAR·내부심사(지적) 기록 화면의 상세 저장과 「종결」(`api/records/<label>/<id>/`, `…/close/`만 — 요청·승인은 403), 검사 입력(4M 초품 판정·재작업 재검사). 그 밖의 쓰기(추가·삭제 포함)는 403이다. 초품 수동 해제 규칙은 없다. | `core/modules.py` `CLOSING`, `blocked` |
| 인터록 거부 메시지 앞에 원인 모듈과 기록 번호를 붙인다: `[부적합] NC-…`, `[4M 변경] CR-…`. | `core/models.py` `Lot.assert_usable`, `Shipment.clean` |
| 꺼진 모듈 기록은 할 일·기한·알림·위젯·종합현황에서 빠지고, LOT 이력·검색·관련 기록에는 「비활성 모듈 기록 N건」으로만 보인다. 엑셀 보고서(404)·엑셀 일괄 등록(거부)·`collect`(거부, 파일 유지)·심사 대응 묶음(구역 제외)도 모듈 상태를 따른다. | `qms/due.py` `DUE_MODULE`, `qms/widgets.py`, `qms/overview.py`, `core/timeline.py`, `core/search.py`, `core/relations.py`, `qms/views.py`, `core/importer.py` |
| 솔루션 묶음 스위치는 안쪽 모듈마다 `ModuleSwitch.clean`을 그대로 거친다. 하나라도 걸리면 묶음 전체를 되돌린다(예: PLM이 켜져 있으면 QMS를 끌 수 없음). | `core/api/screens.py` `ModuleSettingsView.post`, `core/modules.py` `GROUPS` |
| 모듈 설정은 업무 규칙을 바꾸지 않는다. 모든 모듈을 꺼도 LOT 보류 인터록은 동작한다. | `core/tests_modules.py` `test_hold_interlock_with_all_modules_off` |

## 11. 이력

감사 추적 화면(`/app/audit`, API `GET /api/audit-log/`)은 승인자(`is_approver`: 품질팀장·시스템 관리자)만 본다. 개인정보 앱(`PRIVATE_APPS`, `personal` 등)의 이력은 보여 주지 않고, `password` 필드 변경은 가린다(`core/api/views.py` `AuditLogView`, `core/audit.py` `audited_models`·`SECRET_FIELDS`). 사이드바의 "감사 추적" 메뉴도 승인자에게만 나온다(`core/nav.py`).

업무 모델은 `history = HistoricalRecords()`로 모든 변경을 남긴다. 새 업무 모델에도 붙이고, 기존 모델에서 제거하지 않는다. 여러 행을 한꺼번에 저장할 때는 `bulk_create`·`update()` 대신 이력을 남기는 `simple_history.utils.bulk_create_with_history`·`bulk_update_with_history`를 쓴다(보류 생성·해제, 부적합 메일 발송 표시가 이 방식이다: `core/models.py` `Nonconformance.save`, `core/views.py` `_mark_mailed`).

기준정보(부서·거래처)는 지우지 않고 "사용"을 끈다. 사용자 정의 필드(`FieldDef`)은 저장 뒤 키와 대상을 바꿀 수 없다(`FieldDef.LOCKED_MSG`). 사용을 끈 칸의 값은 `extra`에 그대로 남는다(`core/models.py` `validate_extra`).

`link_masters --apply`는 기존 기록의 비어 있는 연결 칸만 채우고 글자 칸은 바꾸지 않는다. 실행 전에 `backup`을 먼저 실행하며 백업 폴더가 없으면 멈춘다. 모델 `save()`·`clean()`을 거치지 않으므로 잠금·인터록 검사는 적용되지 않지만, `bulk_update_with_history`로 변경 이력(사유 "기준정보 연결(link_masters)")은 남는다(`core/management/commands/link_masters.py`).

## 12. 번호 부여

품번(`Item.code`)·문서번호(`qms.Document.number`)·LOT 번호(`core.Lot.number`)를 규칙(틀 문자열)으로 자동 부여한다. 코드값은 `core.CodeValue`, 규칙은 `core.NumberRule`이다. 둘 다 `BaseAdmin`·변경 이력(simple-history)을 쓰고, 삭제는 시스템 관리자만 한다.

### 틀 문법

중괄호 밖 글자는 그대로 들어가는 고정 글자다.

| 토큰 | 뜻 | 예 |
| --- | --- | --- |
| `{코드 묶음}` | 그 묶음의 활성 코드값 중 하나. 자릿수는 묶음별 고정 | `{고객사}` → `DC` |
| `{코드 묶음:A,B}` | 허용 값을 A, B로 제한 | `{품목분류:1,2}` |
| `{품번:규칙}` / `{문서:규칙}` | 그 규칙 모양에 맞는 기존 품번·문서번호 하나 | `{품번:제품코드}` → `1TRT038` |
| `{품번:규칙:뒤N}` | 고른 번호의 뒤 N글자. N은 토큰 경계에 맞아야 함 | `{품번:제품코드:뒤6}` → `TRT038` |
| `{일련N}` | N자리 일련번호. 정확히 1개, 맨 끝 | `{일련3}` → `001` |
| `{날짜}` | 오늘 날짜 YYMMDD. LOT 규칙에만 | `R-{날짜}-{일련3}` → `R-261205-001` |

- **코드 묶음(`core.CodeGroup`):** 묶음은 화면에서 추가한다. 이름·자릿수(1~3)·글자 종류(숫자, 영문 대문자, 영문 대문자·숫자)·상위 묶음·「품목 구분 연결」을 정한다. 이름에 `날짜`·`품번`·`문서`·`양식`·`일련N`이나 `{ } : ,`는 쓸 수 없다. 코드값이 하나라도 있으면 이름·자릿수·종류·상위 묶음을 바꿀 수 없고, 규칙 틀이 이름을 쓰고 있으면 이름을 바꿀 수 없다(옛 번호 풀이가 깨지지 않게). 코드값은 묶음의 자릿수·종류에 맞아야 저장된다(`CodeGroup.clean`, `CodeValue.clean`). 기본 묶음 10개(품목분류·산업분류·고객사·자재분류·자재 대/중/소분류·관리표준 문서구분·부서·설계자료분류)는 마이그레이션 `0036`이 없을 때만 넣는다.
- **양식 번호(대상 양식):** 대상 「양식」 규칙은 `qms.DocumentForm.code`에 번호를 매긴다. 보통 `{문서:문서 규칙}-{일련2}`처럼 결재서 번호 뒤에 일련번호를 붙이고, 일련번호는 같은 앞 글자의 양식 코드 최댓값 + 1이다.
- 부모가 있는 묶음(자재 대·중·소분류)은 바로 앞 코드 토큰의 값의 자식에서 고른다. 바로 앞 코드 토큰이 부모 묶음이 아니면 규칙을 저장할 수 없다.
- LOT 규칙(대상 LOT)은 글자·코드 묶음·`{날짜}`·`{일련N}`만 쓰고 다른 번호(`{품번:…}` 등)는 참조할 수 없다. 코드 묶음 값은 자동 번호일 때 그 묶음에서 LOT 품목의 구분과 같은 「품목 구분」 코드값을, 없으면 순서가 가장 앞인 활성 코드값을 고른다(`core/numbering.py` `auto_values`). 「품목 구분」(원자재·반제품·완제품 등)을 정하면 그 구분 품목의 LOT에만 쓰고, 비우면 모든 품목에 쓴다. 구분이 맞는 규칙이 먼저, 그다음 구분 없는 규칙을 순서(sort)대로 고른다. 쓸 규칙이 없으면 기본 `L-YYMMDD-001`이다. 자동 번호는 LOT 번호를 비워 저장할 때(LOT 간편 등록, 검사 입력의 입고 등록)만 매기고, 직접 적은 번호는 그대로 둔다(`core/numbering.py` `next_lot_number`).
- LOT 번호는 늘 우리 번호다. 공급사가 붙인 번호는 「공급자 LOT」(`Lot.supplier_lot`)에 따로 적는다. 검색·LOT 스캔(검사 입력·부적합 간편 등록·추적)은 우리 번호가 먼저, 없으면 공급자 LOT이 정확히 한 LOT에만 있을 때 그 LOT을 찾는다(`Lot.find`). 여러 LOT에 같은 공급자 LOT이 있으면 찾지 않는다.
- 저장 때 검사: 묶음·규칙 이름이 있는지, 허용 값이 코드표에 있는지, 참조 대상(품번/문서)이 참조 규칙의 대상과 맞는지, 자기 참조·순환이 없는지, `뒤N`이 경계에 맞는지, 일련 토큰이 맨 끝에 1개인지(`core/numbering.py` `check_rule`).

### 초기 규칙 7개

데이터 마이그레이션으로 추가만 한다.

| sort | 이름 | 대상 | 틀 | 예 |
| --- | --- | --- | --- | --- |
| 1 | 관리표준 | 문서 | `KEN-{관리표준 문서구분}{부서}-{일련2}` | `KEN-PQ-01` |
| 2 | 양식 | 문서 | `{문서:관리표준}-{일련2}` | `KEN-PQ-01-01` |
| 3 | 제품코드 | 품번 | `{품목분류:1,2}{산업분류}{고객사}{일련3}` | `1VDC001` |
| 4 | 원자재 | 품번 | `{품목분류:3}{자재분류}{자재 대분류}{자재 중분류}{자재 소분류}-{일련5}` | `31111-00001` |
| 5 | 기술문서 | 문서 | `{품번:제품코드}-{설계자료분류}{일련3}` | `1TDS001-BM001` |
| 6 | 도면 품번 | 품번 | `{품번:제품코드}-{설계자료분류:AS,SU,DT,PA,BA}{일련3}` | `1TRT038-AS001` |
| 7 | 표준품 | 품번 | `{품목분류:3}{품번:제품코드:뒤6}-{일련4}` | `3TRT038-0001` |

- 관리표준의 문서구분: M 매뉴얼, P 절차서, F 플로우차트, G 지침서. 부서: A 관리, O 구매자재, D 연구소, P 생산, M 마케팅, Q 품질, S 고객지원.
- 양식 번호 뒤 `(Rev.0)`은 번호가 아니라 개정 표기다. 번호에는 넣지 않는다.
- 도면 품번·표준품은 GD-02에 정의가 없다(GD-02 미정의). 실제 BOM의 현장 관행을 반영한 규칙이다.
- 도면코드: `AS` 기구 조립도면, `SU` 기구 부분 조립도면, `DT` 기구 상세도면, `PA` 단품도면, `BA` 반제품 보드.

### 지켜야 할 규칙

- **규칙 잠금:** 저장된 규칙의 이름·대상·틀은 바꿀 수 없다. 바꾸려면 새 규칙을 만들고 옛 규칙을 사용 중지한다. 옛 번호 풀이와 다른 규칙의 참조가 깨지지 않게 하려는 것이다(`NumberRule.clean`). 틀 검사는 새 규칙을 저장할 때만 한다. 그래서 참조하던 규칙이 지워진 규칙도 사용 중지는 할 수 있다.
- **도면 품번 = 도면 문서번호:** 같은 번호를 품번과 도면 문서가 함께 쓴다. 그래서 일련번호는 `Item.code`와 `Document.number` 양쪽의 최댓값 + 1로 계산한다.
- **일련번호:** 일련 토큰 앞 글자(prefix)가 같고 모양이 정확히 맞는(prefix 뒤에 N자리 숫자만) 번호만 센다. 지워진 번호는 다시 쓰지 않는다. 직접 입력한 번호도 모양이 같으면 계산에 들어간다(`core/numbering.py` `next_serial`).
- **끝 번호 초과:** 끝 번호(99, 999, 99999 등)를 넘으면 "일련번호가 다 찼습니다." 오류를 낸다.
- **저장 순간 번호 겹침:** 관리 화면에서 자동 번호로 문서를 저장할 때 같은 순간 다른 사용자가 같은 번호를 먼저 저장했으면, 그다음 빈 번호로 다시 저장한다(최대 20번, `qms/admin.py` `DocumentAdmin.save_model`). 번호 겹침이 아닌 다른 저장 오류는 그대로 낸다.
- **사용 중지:** 사용 중지된 규칙이나 코드값으로는 새 번호를 받을 수 없다(서버 `next_number`가 거부). 풀이(`describe`)에는 계속 쓰인다.
- **직접 입력:** 번호를 직접 적는 것은 허용하고 모양 검사는 하지 않는다(기존 번호가 규칙과 다르기 때문).
- **문서 참조 규칙의 권한:** `qms.view_document` 권한이 없는 사용자에게는 `{문서:…}` 토큰이 있는 품번 규칙을 숨긴다. 규칙 목록(`/api/core/numbering/item-options/`)에서 빠지고, 미리보기(`item-preview/`)와 자동 번호 저장(`POST /api/core/items/`의 `auto`)은 "채번 규칙을 찾을 수 없습니다."(400)로 거부한다. 문서번호·제목과 문서 존재 여부 노출을 막기 위해서다(`core/api/master.py` `_hides_docs`).
- **개정 자동 채움:** 문서 개정의 `개정`을 비우면 그 문서의 기존 개정값 중 숫자만인 값(앞의 `Rev.`, `Rev`는 떼고 비교)의 최댓값 + 1로 채운다. `A` 같은 문자 개정은 무시하고, 숫자 개정이 없으면 0이다(`core/numbering.py` `next_revision`).

- **고르기·만들기 화면:** 번호 고르기(`/api/core/numbering/options/?target=`·`preview/`)는 대상별 등록 권한(품번 `core.add_item`, 문서 `qms.add_document`, 양식 `qms.add_documentform`, LOT `core.add_lot`)을 서버에서 검사하고, 미리보기 번호는 저장할 때 서버가 다시 계산해 겹침을 막는다. 채번 설정 화면(`/app/numbering`)의 블록 목록(`blocks/`)과 시험 번호(`sample/`)는 `core.add_numberrule` 권한이 있어야 하고, 저장은 기록 API(`POST /api/records/core.numberrule/`)로 해서 모델 검사(`NumberRule.clean`)를 그대로 거친다. 「기본 규칙 넣기」(`POST presets/`, `number_presets` 명령, `core/number_presets.py`)는 `core.add_numberrule`·`add_codegroup`·`add_codevalue` 권한이 있어야 하고, 없는 묶음·코드값·규칙만 모델 검사를 거쳐 넣는다(코드값은 묶음이 비었을 때만, 새 규칙은 기존 규칙 뒤 순서). 하나라도 어긋나면 아무것도 넣지 않는다.
- **규칙 고치기:** 채번 화면 「고치기」(`POST /api/core/numbering/<id>/replace/`, `NumberRuleReplaceView`)는 `core.add_numberrule`·`change_numberrule` 권한과 기록 version(다르면 409)을 검사한다. 규칙 잠금은 그대로다: 이름·틀이 바뀌면 같은 대상·순서로 새 규칙을 모델 검사(`full_clean`)를 거쳐 만들고 옛 규칙은 사용 중지한다(이름이 같으면 ` 2`, ` 3`을 붙임). 품목 구분만 바뀌면 그 규칙만 고친다. 한 트랜잭션이라 새 규칙이 검사에 걸리면 옛 규칙도 그대로 남는다.
- **일괄 재채번:** `renumber <규칙> --plan 파일`은 규칙 모양이 아닌 번호의 새 번호를 계산해 CSV로만 쓰고 DB는 바꾸지 않는다(`core/renumber.py` `plan`, 저장 후 되돌림). `--apply 파일`은 모든 줄을 먼저 검사해(번호 있음·규칙 모양·이미 쓰는 번호 아님·새 번호 겹침 없음) 하나라도 틀리면 아무것도 바꾸지 않고, 통과하면 한 트랜잭션에서 모델 `save()`로 바꿔 변경 이력을 남긴다. 운영 DB 적용은 `backup` 후 사용자 승인을 받고 한다. 화면 「번호 일괄 바꾸기」(`POST /api/core/numbering/<id>/renumber/`, `RenumberView`)는 시스템 관리자만 쓴다. `mode=plan`은 같은 `plan`으로 미리보기만 하고, 적용은 비밀번호 재입력 → `backup` 명령(실패하면 중단) → `apply` 순서다.

코드 위치: `core/numbering.py`, `core/models.py`(`CodeValue`·`NumberRule`), `core/api/master.py`(`NumberOptionsView`·`NumberPreviewView`·`NumberSampleView`·`NumberBlocksView`, 품번 전용 `ItemOptionsView`·`ItemPreviewView`), `qms/admin.py`(`DocumentAdmin.get_form`), `qms/models.py`(`DocumentRevision`).
