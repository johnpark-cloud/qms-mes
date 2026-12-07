# 테스트와 검증

## 명령

모두 저장소 루트에서 PowerShell로 실행한다.

| 목적 | 명령 | 비고 |
| --- | --- | --- |
| 단위 테스트 전체 | `.\.venv\Scripts\python manage.py test` | core·qms·personal 모두. 테스트용 DB를 따로 만들므로 `data/`의 운영 DB는 건드리지 않는다. 2026-11-24 기준 673개(SQLite에서는 PostgreSQL 전용 2개 건너뜀) |
| PostgreSQL에서 전체 | `.\.venv\Scripts\python manage.py test --noinput` | 사용자 환경변수 `QMS_DB_NAME`·`QMS_DB_USER`·`QMS_DB_PASSWORD`가 있으면 위 명령도 PostgreSQL에서 돈다(SQLite로 돌리려면 그 창에서 `Remove-Item Env:QMS_DB_NAME`). e2e 두 스크립트는 `QMS_DB_NAME`을 빼고 임시 SQLite를 쓴다. 테스트 DB `test_qms`를 만들고 지우므로 **한 번에 하나만** 실행한다(두 실행이 겹치면 서로의 테스트 DB를 지워 연결 오류가 난다). `PgBackupRestoreTest`는 PostgreSQL에서만 돈다 |
| 앱 하나만 | `.\.venv\Scripts\python manage.py test qms` | 작업 중 빠른 확인용. 완료 판단에는 전체 실행이 필요하다 |
| 테스트 하나만 | `.\.venv\Scripts\python manage.py test core.tests.ShellTest.test_logged_in_pages_not_stored` | |
| 화면 흐름(e2e) | `.\.venv\Scripts\python scripts\e2e_check.py` | 임시 폴더에 새 DB를 만들고 포트 8765에 서버를 띄워 실제 HTTP로 인터록·화면을 점검한다. 2026-11-28 기준 89개 |
| 브라우저 흐름(React `/app/`) | `python scripts\e2e_browser.py` | **시스템 Python**(`.venv` 아님)으로 실행한다. Playwright가 `.venv`에 없고 의존성을 추가하지 않기 때문이다(`python -m playwright`). 번호 자동 부여(품번 등록)도 점검한다. 임시 폴더에 새 DB를 만들고 포트 8766에 서버를 띄워 실제 브라우저로 로그인, 종합현황 카드 수(API와 같은지), 내 할 일 "화면 편집" → 위젯 추가 후 새로고침, 390px 폭 가로 스크롤, 로고(없으면 글자·넣으면 왼쪽 위 그림), 다크 모드 배경색, 명령창(결과 없음 Enter·localStorage 차단), 검사기준서(새 기준서 → Rev.1, 목록 줄 수·엑셀 받기, 10줄 붙여넣기 저장, 잠긴 기준서 붙여넣기 거부, 새 개정, 인쇄 화면 PDF A4 1쪽·초안 표시), 변경 이력 조회 화면, 검사 입력(검사 대기 목록, 품명 일부로 LOT 찾기 목록, 스캔 → 측정 화면, 입력 즉시 합격/규격 이탈, 판정 두 번 눌러도 1건, 불합격 → 부적합 번호, 없는 LOT → 입고 창), 검사 목록 탭 → 미리보기(검사 정보·측정 결과 표) → 기록 페이지, 검사 기록 판정 띠·측정값 표 9열·「⋯」 메뉴의 삭제 한 곳, 메모 칸 크기 고정·사진 첨부 저장, 검사 기록 연결 탭(LOT)·첨부 탭 올리기, 검사 성적서 PDF A4 1쪽, 메뉴 → 새 화면, 검사 목록 요약·메뉴 강조, 즉시 확인 전 판정 → 부적합 유형 먼저, 기준정보(품번 BOM 붙여넣기 저장, 공정 표 줄 추가, 관리계획서 새 개정·검사기준 초안, 관리계획서 PDF A4 가로 1쪽, 엑셀 일괄 등록 미리보기→확정, 빈 양식 받기 → 채워 올리기, 메뉴 → 기준정보 새 화면), 기록 화면(계측기 목록 → 상세·변경 이력 탭, 수정 → 저장 → 변경 이력, 부적합 MRB 처분 → 종결, 부적합 보고서 양식지(①~⑦ 구역)·옛 `/print/` 주소 → 새 양식지, 부서 새로 만들기 → 저장 → 기록 화면, PPAP 요소에 문서·증적 기록 잇기 → 요소 표에서 양식지 열기), 모듈 설정·심사 자료 출력 새 화면, 엑셀 보고서 양식 새로 만들기(파일·셀 매핑), 사용자·조직도(새 사용자 → 관리자 비밀번호 확인 → 조직도·계정 변경 기록 → 인원을 끌어 부서 상자에 놓기), 급여명세 PDF 올리면 급여월·항목 자동 채움, 세션 끊김 시 로그인 이동을 점검한다. 2026-11-29 기준 65개 전부 통과. Playwright는 `requirements.txt`에 넣지 않는다 |
| 화면 전수 캡처 | `python scripts\screen_tour.py [캡처 폴더]` | 시스템 Python(Playwright). 임시 DB에 예시 데이터를 넣고 포트 8767에 서버를 띄워 메뉴·허브·상세·양식지와 기록 화면(목록·기록·새로 만들기·양식지)을 하나씩 열어 PNG로 남기고, `tour.json`에 제목·옛 관리 화면 링크·콘솔 오류를 적는다. 통과·실패 판정은 없고 사람이 캡처를 보며 검토한다(결과: `docs/superpowers/plans/2026-11-24-screen-review.md`) |
| 설정 점검 | `.\.venv\Scripts\python manage.py check` | |
| 마이그레이션 누락 확인 | `.\.venv\Scripts\python manage.py makemigrations --check --dry-run` | 모델을 바꿨는데 마이그레이션이 없으면 실패한다 |

e2e를 Git Bash에서 실행할 때 한글이 깨지면 `PYTHONIOENCODING=utf-8`을 앞에 붙인다.

## 테스트 파일

| 파일 | 다루는 것 |
| --- | --- |
| `core/tests.py` | `RoutingTest`(라우팅·실적), `InterlockTest`(보류·처분 인터록), `EditRequestTest`(삭제·수정 요청·잠금), `NcQuickTest`·`NcReportTest`·`NcMailTest`(부적합 간편 등록·보고서·메일), `SearchTest`, `NavTest`, `OldAddressRedirectTest`(옛 서버 화면 주소 → 새 화면 주소·쿼리 유지·로그인 필요), `ShellTest`(관리 화면의 로고·사이드바·전체 메뉴 묶음·캐시 헤더), `PgBackupRestoreTest`(PostgreSQL 전용: `pg_dump` 백업·복원 예행연습·동시 저장 시 부적합 번호 중복 없음) |
| `qms/tests.py` | `QmsTest`(검사 판정·계측기·자격·SPC·4M·클레임·SCAR·CAPA·심사·PPAP·엑셀 가져오기·양식·백업·복원·알림 등), `TimelineTest`, `MemoTest`, `AuditPackTest`, `DashboardTest`, `OverviewTest` (화면 쪽 검증은 `/api/qms/...`로 한다) |
| `personal/tests.py` | `LeaveTests`(연차 계산), `PayTests`(급여), `OwnerOnlyTests`(본인만 열람) |
| `core/tests_rules.py`, `qms/tests_rules.py` | 공통 업무 규칙(`rules.py`): 잠금·처분·승인, 검사 판정·입고 |
| `core/api/tests.py`, `qms/api/tests.py` | API: 로그인·권한·오류 형식·SPA 서빙(`AuthApiTest`·`SpaTest`·`CommonApiTest`: 검색·품번 조회·변경 이력 조회·개정 이력 승인), 공장 종합현황·내 할 일·배치 저장, 검사기준서 API(`SpecApiTest`) |
| `core/tests_rules.py` `RevisionLogTest` | 개정 이력: 신청·승인자 비밀번호 확정·확정 후 수정·삭제 불가 |
| `qms/tests_rules.py` `SpecRulesTest` | `save_spec`·`spec_version`·이전 개정 비교 |
| `qms/tests.py` `SpecDocumentTest` | 문서 구조·엑셀 내보내기(A4 한 시트·초안 표시·수식 문자 방어)·양식 여러 줄 매핑 |
| `core/tests_numbering.py` | 번호 부여: `CodeValueTest`(코드값 검사)·`NumberRuleTest`(틀 검사·규칙 잠금)·`NumberingTest`(번호 계산·풀이) |
| `core/tests_masters.py` | 기준정보: `MasterTest`(상위 부서 순환 거부, 사번·사업자번호는 입력했을 때만 중복 검사, 품질팀장만 추가·수정, 등록자 자동 기록, 메뉴), `PartnerTest`(거래처 구분 필수, 코드 자동 번호(P숫자 최댓값+1, 직접 쓴 코드 유지), 옛 품질 담당 칸 → 담당자 복사(덮지 않음), 품질엔지니어는 인증서만 수정, 만료 임박 인증서가 기한 목록에 나옴), `FieldDefTest`(키 잠금, 선택지 필수, 종류별 값 검사, 사용 중지 칸 값 유지, 관리 화면 입력 칸·칸 배치), `AttachmentTest`(개인 기록 거부, 받기에 대상 기록 권한 필요, API 올리기·목록, 모르는 종류 거부, 백업에 첨부 포함), `LinkMastersTest`(미리보기는 안 바꿈, `--apply`는 백업 폴더 필수·백업 후 연결, 여러 후보·구분 불일치·못 찾음 보고, 이미 채운 칸 유지, 승인된 PPAP도 이력 남김, 심사원 이름 순서) |
| `core/tests_import_targets.py` | 들여오기 대상(`docs/data-flow.md` 5절): 종류마다 미리보기(저장 안 함)·확정, 키로 고치기(수정 칸만, 다른 칸이 다르면 오류), 승인 잠금 거부, 보류 LOT 출하 행 오류·전체 롤백, 꺼진 모듈 거부, 없는 키·두 건 키·공정 순서 오류, 코드값 상위 경로, 설정의 없는 칸 거부, API 추가·변경 권한, 빈 양식(종류마다 받기 → 채워 올리기, 추가·변경 권한·꺼진 모듈은 목록에서 빠짐), 작성 안내(칸마다 필수·적는 값·예), 엑셀 양식(종류마다 받기 → 채워 올리기, 숨긴 목록 시트·드롭다운 막기/경고·열 제목 메모, 모르는 kind 400) |
| `core/tests_import_log.py` | 원본 파일·들여오기 기록(`docs/data-flow.md` 7.4절): 미리보기·오류 확정은 안 남김, 확정하면 원본 그대로 `QMS_IMPORT_DIR`에 보관·받기, 가져오기 설정·옛 `/import/` 화면도 남김, 대상 열람 권한 없으면 목록에서 빠지고 403, 꺼진 모듈 숨김·404, 백업에 원본 포함 |
| `qms/tests_claim_steps.py` | 8D 단계별 기한: 단계마다 따르는 기한(D1~D3 봉쇄, D4 원인, D5 대책, D6~D8 종결), 규칙 없는 고객 기본값, 규칙 순서 검증, 목록 「지연」·「단계별 기한」(늦은 완료·지연 중·시간 단위), 내 할 일이 지금 단계 기한을 씀, 기록 화면·목록 칸 |
| `qms/tests_repeat_nc.py` | 반복 부적합 → CAPA 제안: 같은 품번·유형 90일 3건(공백 무시, 다른 품번·유형·빈 유형·91일 전 제외), CAPA를 만든 부적합 뒤로 다시 셈, CAPA 모듈 끄면 빠짐, 부적합 화면 안내·CAPA 만들기 주소(최근 부적합 출처), 내 할 일 목록, 알림 묶음 |
| `qms/tests_gauge.py`, `qms/tests_gauge_assign.py` | 계측기 기록 API(측정 범위 표 편집·단위 드롭다운·잘못된 단위 거부), 검사 입력 계측기 자동 선정(종류·범위가 가장 좁은 것·범위 미등록은 마지막), 규격을 못 덮는 계측기는 드롭다운에서 빠지고 판정도 거부(단위 불일치 포함), 멀티미터 여러 항목 |
| `qms/tests_fai.py` | 초도품 검사(FAI, AS9102): 자동 번호, 부분 FAI는 같은 품목·승인된 기준 FAI, 결과 계산, 특성 없음·판정 빈칸이면 승인 거부, 승인 후 보고서·하위 줄 잠금, 교정 기한 지난 계측기 거부, 불합격 → 부적합 한 건·LOT 보류, 검사기준 특성 불러오기(서버 동작 API·목록에 없는 동작 404), 양식 3 표 바로 입력(여러 줄 한 번에 저장, 한 줄 오류 → 전부 되돌림·부적합도 안 생김, inline 밖 칸 거부, 동시 수정 409, 다른 보고서 줄 404, 승인 후 거부, 수정 권한 없으면 입력 칸 없음·403) |
| `qms/tests_sampling.py` | 샘플링 조정 제안(5건 중 2건 불합격 강화·10건 연속 합격 완화, 공급사별, 재검사 제외, 기준서 개정 시 다시 셈), MSA 부적합 계측기(최근 분석 기준, 사용 중지 제외), 내 할 일 목록·알림 묶음 |
| `qms/tests_upload.py` | 측정 원자료 업로드(`docs/data-flow.md` 5절): 미리보기 저장 안 함·올린 사람이 검사원, 불합격 → 부적합·보류, 자격 없음·교정 기한 지남·계측기 필수/자동 선택, 없는 LOT·검사 구분·검사기준·검사항목·계측기·열, 묶음 하나 틀리면 전부 저장 안 함, 권한 403·꺼진 모듈·빈 양식, 작성 안내·엑셀 양식(검사 구분·계측기 목록, 채워 올리면 판정) |
| `core/api/tests_screens.py` | 옛 서버 화면 대신 새 화면 API: `ModuleSettingsApiTest`(모듈 설정은 시스템 관리자만·끄기 규칙 400·`/app/modules` 연결), `NcMailApiTest`(승인 전 404·본문·보냈음 표시 권한·SMTP 없으면 발송 거부·잘못된 주소 거부·내 할 일/⋯ 링크 `/app/nc-mail/<번호>`), `AuditPackApiTest`(권한 403·기본 90일·잘못된 날짜·메뉴/검색 연결) |
| `core/api/tests_requests.py` | `EditRequestApiTest`: 전용 화면 기록(검사기준서·품목)의 수정·삭제 요청 API, 관리자 삭제가 막히면 `/app/requests/<번호>`로, 요청 처리 조회·결정은 시스템 관리자만(거절 사유 필수·중복 처리 거부), 막는 기록 표시, 내 할 일 링크 |
| `core/api/tests_relations.py` | `RelationsApiTest`: 연결 패널 API 묶음·권한 없는 묶음 숨김·기록 권한·개인 앱 제외·관리 화면 없는 기록(url 없음)·쪽 나누기·쿼리 수 |
| `qms/tests.py` `DocumentNumberingTest` | 관리 화면 문서 추가의 자동 번호·개정 자동 채움 |
| `core/tests_modules.py` | 모듈 켜기/끄기: `CoverageTest`(모든 URL·업무 모델이 대응표에 있음), `SwitchRuleTest`(행 없으면 켜짐, 기본 플랫폼 불가, 의존 모듈, 전부 꺼도 보류 인터록), `GateTest`(일반 404·관리자 조회만, API `module_inactive`, 관리 화면·첨부·메모·자동완성, 시스템 관리자만 전환, 메뉴·`/api/auth/me/`), `OffSafetyTest`(열린 기록이면 끄기 거부, 꺼진 뒤 시스템 관리자 종결·검사 판정만 허용, 인터록 메시지 `[부적합]`·`[4M 변경]`) |
| `scripts/e2e_browser.py` | React 화면을 브라우저로: 번호 자동 부여(품번 등록), 로그인, 카드 수, 화면 편집·위젯 추가 유지, 휴대폰 폭, 로고, 다크 모드, 명령창, 검사기준서(붙여넣기·새 개정·인쇄), 변경 이력 조회, 검사 입력(LOT 찾기·스캔·측정·판정·입고), 검사 목록·성적서 인쇄, 메모 사진 첨부, 메뉴, 기준정보(품번 BOM·공정 표·관리계획서·엑셀 일괄 등록), 기록 양식지, PPAP 요소 양식지, 모듈 설정·심사 자료 출력, 급여명세 PDF 자동 채움, 회사 인증서 PDF 자동 채움, FAI 양식 3 표 바로 입력 → 결과 저장, 세션 끊김 |
| `scripts/screen_tour.py` | 새 화면 전부 캡처(전수 검토용, 판정 없음) |
| `scripts/e2e_check.py` | 로그인부터 관리 화면·API(`/api/`) HTTP 흐름(인터록·승인 서명·교정 만료·삭제 요청), 옛 서버 화면 주소가 새 화면으로 넘어가는지, 정적 파일·디자인 토큰 제공 |

## 변경 종류별 검증

| 변경 | 해야 할 검증 |
| --- | --- |
| 모델 필드·제약 | `makemigrations` 결과 확인, 단위 테스트 전체. 기존 행이 남는지 마이그레이션 코드로 확인한다. 데이터 마이그레이션이면 운영 DB 사본에서 `migrate`를 먼저 해 본다(아래) |
| 업무 규칙 (`docs/business-rules.md`) | 규칙이 막아야 할 경우와 허용할 경우를 모두 테스트한다. 기존 인터록 테스트가 계속 통과해야 한다 |
| 권한·역할 | 허용된 역할과 거부되는 역할을 모두 서버 응답(상태 코드, `PermissionDenied`)으로 확인한다 |
| React 화면(`frontend/`) | `npm run build`가 성공해야 하고(`tsc` 타입 검사 포함), `frontend/dist/`를 다시 만들어 함께 커밋한 뒤 `scripts\e2e_browser.py`를 실행한다 |
| 화면·템플릿·CSS | 단위 테스트 + e2e. 디자인 변경은 브라우저에서 PC·휴대폰 폭, 라이트·다크 모드를 직접 확인한다(`DESIGN.md`) |
| 관리 명령(`backup`, `restore`, `collect`, `notify`) | 임시 폴더나 `--dry-run`으로 실행하고 결과 파일·출력을 확인한다 |
| 예시 데이터(`demo_data`) | `core.tests_demo`(메뉴의 관리 목록마다 1건 이상, 두 번 실행해도 같은 건수, 실제 연차·급여는 건드리지 않음). 임시 `QMS_DATA_DIR`(SQLite)에서 `migrate` 뒤 실행해 메뉴를 열어 본다 |
| 문서만 | 테스트 불필요. 문서에 적은 명령·경로가 실제로 있는지 확인한다 |

## 운영 DB 사본으로 미리 확인

마이그레이션이나 데이터가 많은 화면을 바꿀 때는 운영 DB를 직접 쓰지 않고 사본으로 확인한다.

```powershell
.\.venv\Scripts\python manage.py backup C:\temp\qms-copy             # 운영 DB의 일관된 사본을 만든다
$env:QMS_DATA_DIR = "C:\temp\qms-copy\qms-<날짜-시각>"                # 이 PowerShell 창에서만 사본을 쓴다
.\.venv\Scripts\python manage.py migrate
.\.venv\Scripts\python manage.py runserver 8001                      # 운영 서버(8000)와 다른 포트
```

사본 폴더에 `secret_key.txt`가 없으면 새로 만들어지므로, 사본에서는 다시 로그인해야 한다. 끝나면 `Remove-Item Env:QMS_DATA_DIR`로 환경변수를 지운다.

## 완료 기준

아래를 모두 만족해야 "완료"로 보고한다.

1. 단위 테스트 전체가 실제로 실행되어 `OK`로 끝났다.
2. 화면·URL·권한·인터록에 닿는 변경이면 e2e(`e2e_check.py`, React 화면이면 `e2e_browser.py`도)가 실제로 실행되어 전부 통과했다.
3. 모델을 바꿨다면 마이그레이션 파일이 함께 있고, `makemigrations --check`가 통과한다.
4. 새 동작이나 바뀐 규칙을 확인하는 테스트가 추가되었다.
5. 바뀐 동작·명령·규칙이 `README.md`·`docs/`에 반영되었다.
6. 보고에 실행한 명령과 실제 결과(통과 수·실패 내용)를 적었다. 실행하지 못한 검증은 "미검증"으로 따로 적는다.
