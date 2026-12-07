"""React 화면(/app/)을 실제 브라우저로 끝까지 확인한다 (임시 DB 사용).
시스템 Python의 Playwright가 필요하다: python scripts\\e2e_browser.py
"""
import re
import json, os, subprocess, sys, tempfile, time, urllib.request

from playwright.sync_api import sync_playwright

sys.stdout.reconfigure(encoding='utf-8')
sys.stderr.reconfigure(encoding='utf-8')

PROJ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = os.path.join(PROJ, '.venv', 'Scripts', 'python.exe')
BASE = 'http://127.0.0.1:8766'
env = dict(os.environ, QMS_DATA_DIR=tempfile.mkdtemp(), DJANGO_SUPERUSER_PASSWORD='e2e-pass-123')
env.pop('QMS_DB_NAME', None)  # 운영 PostgreSQL이 아니라 임시 폴더의 SQLite를 쓴다

def manage(*args):
    return subprocess.run([PY, 'manage.py', *args], cwd=PROJ, env=env, check=True, capture_output=True)

manage('migrate')
manage('createsuperuser', '--noinput', '--username', 'boss', '--email', 'boss@example.com')
server = subprocess.Popen([PY, 'manage.py', 'runserver', '8766', '--noreload'], cwd=PROJ, env=env,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

results = []
def check(name, ok, detail=''):
    results.append(ok)
    print(('PASS' if ok else 'FAIL'), name, detail)

def api_get(page, path):
    return page.evaluate("p => fetch(p, {credentials: 'same-origin'}).then(r => r.json())", path)

try:
    for _ in range(50):
        try:
            urllib.request.urlopen(BASE + '/api/auth/csrf/'); break
        except Exception:
            time.sleep(0.3)
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except Exception:  # 내려받은 Chromium이 없으면 PC에 깔린 Edge를 쓴다
            browser = p.chromium.launch(channel='msedge')
        page = browser.new_context(base_url=BASE).new_page()
        page.set_default_timeout(8000)

        page.goto('/app/login')
        page.get_by_label('아이디').fill('boss')
        page.get_by_label('비밀번호').fill('e2e-pass-123')
        page.get_by_role('button', name='로그인').click()
        try:
            page.wait_for_url('**/app/todo'); ok = True
        except Exception:
            ok = False
        check('로그인 → 내 할 일로 이동', ok, page.url)

        page.goto('/app/overview')
        want = sum(len(s['cards']) for s in api_get(page, '/api/qms/overview/')['sections'])
        try:
            page.locator('[data-card]').first.wait_for()
        except Exception:
            pass
        got = page.locator('[data-card]').count()
        check('종합현황 카드 수가 API와 같음', want > 0 and got == want, f'API {want}, 화면 {got}')

        page.goto('/app/todo')
        try:
            page.locator('[data-widget]').first.wait_for()
        except Exception:
            pass
        before = page.locator('[data-widget]').count()
        shown = {w.get_attribute('data-widget') for w in page.locator('[data-widget]').all()}
        todo = api_get(page, '/api/qms/todo/')
        pick = next((a for a in todo['available'] if a['key'] not in shown), None)
        added = False
        if pick:
            try:
                page.get_by_role('button', name='화면 편집').click()  # 위젯 추가는 편집 중에만 보인다
                page.get_by_label('위젯 추가').click()
                page.locator('.ant-select-item-option', has_text=pick['title']).first.click()
                page.wait_for_function('n => document.querySelectorAll("[data-widget]").length === n', before + 1)
            except Exception:
                pass
            page.reload()
            try:
                page.locator('[data-widget]').first.wait_for()
            except Exception:
                pass
            added = page.locator(f'[data-widget="{pick["key"]}"]').count() == 1 and page.locator('[data-widget]').count() == before + 1
        check('내 할 일: 위젯 추가 후 새로고침해도 남음', added, f'{before}개 → {page.locator("[data-widget]").count()}개')

        for path in ('/app/overview', '/app/todo'):
            page.set_viewport_size({'width': 390, 'height': 800})
            page.goto(path)
            page.locator('[data-card], [data-widget]').first.wait_for()
            w = page.evaluate('document.documentElement.scrollWidth')
            check(f'390px 폭 가로 스크롤 없음 {path}', w <= 390, f'scrollWidth {w}')
        page.set_viewport_size({'width': 1280, 'height': 800})

        # 로고: data/brand 에 없으면 글자, 넣으면 새로고침만으로 왼쪽 위에 그림이 보인다
        page.goto('/app/todo')
        try:  # 그림 요청이 404 로 끝나야 글자로 바뀐다
            page.locator('header strong', has_text='QMS+MES').wait_for(); text_ok = True
        except Exception:
            text_ok = False
        os.makedirs(os.path.join(env['QMS_DATA_DIR'], 'brand'), exist_ok=True)
        with open(os.path.join(env['QMS_DATA_DIR'], 'brand', 'logo.svg'), 'w') as f:
            f.write('<svg xmlns="http://www.w3.org/2000/svg" width="120" height="32"><rect width="120" height="32" fill="#0057d2"/></svg>')
        page.reload()
        img = page.locator('header img.shell-brand')
        try:
            img.wait_for()
            page.wait_for_function('() => document.querySelector("header img.shell-brand")?.naturalWidth > 0')
            box = img.bounding_box()
            img_ok = box['x'] < 40 and box['y'] < 40
        except Exception:
            img_ok, box = False, None
        check('로고: 없으면 글자, 넣으면 왼쪽 위 그림', text_ok and img_ok, f'글자 {text_ok}, 그림 {box}')

        bg = lambda: page.evaluate('getComputedStyle(document.body).backgroundColor')
        page.emulate_media(color_scheme='light')
        page.wait_for_timeout(300)
        light = bg()
        page.emulate_media(color_scheme='dark')
        page.wait_for_timeout(300)
        dark = bg()
        check('다크 모드 배경색이 라이트와 다름', light != dark, f'{light} / {dark}')
        page.emulate_media(color_scheme='light')

        try:  # 채번 설정: 블록(코드 묶음·날짜) → 번호판 예시 → 저장
            page.goto('/app/numbering')
            page.get_by_role('button', name=re.compile('^부서')).click()
            page.get_by_role('button', name='넣기', exact=True).click()
            page.get_by_role('button', name='날짜').click()
            page.get_by_role('button', name='날짜').click()
            tags = page.locator('.ant-tag', has_text='날짜 YYMMDD')
            tags.nth(0).locator('.ant-tag-close-icon').click()  # 하나만 지운다(전에는 뒤 블록까지 숨었다)
            check('채번 설정: 블록 하나만 지우기', tags.count() == 1 and page.locator('.ant-tag', has_text='부서').count() == 1, str(tags.count()))
            page.locator('[data-testid=number-plate]').first.wait_for()
            example = page.locator('.number-next b').first.inner_text()
            page.get_by_label('규칙 이름').fill('E2E LOT')
            page.get_by_role('button', name='규칙 저장').click()
            page.get_by_text('규칙 "E2E LOT"을 만들었습니다', exact=False).wait_for()
            check('채번 설정: 블록으로 규칙 만들기', re.fullmatch(r'[A-Z]\d{6}001', example) is not None, example)
        except Exception as e:
            check('채번 설정: 블록으로 규칙 만들기', False, str(e)[:80])
        try:  # 기본 규칙 넣기 → 지금 쓰는 LOT 규칙 목록에 「기본 LOT」
            page.get_by_role('button', name='기본 규칙 넣기').click()
            page.get_by_text('규칙 기본 LOT', exact=False).wait_for()
            page.get_by_role('link', name='기본 LOT').wait_for()
            check('채번 설정: 기본 규칙 넣기', True)
        except Exception as e:
            check('채번 설정: 기본 규칙 넣기', False, str(e)[:80])
        try:  # 지금 규칙 「고치기」 → 위 칸에 블록으로 불러와 이름을 바꿔 저장
            page.locator('div', has=page.get_by_role('link', name='E2E LOT', exact=True)).last.get_by_role('button', name='고치기').click()
            page.get_by_text('규칙 고치기').wait_for()
            page.get_by_label('규칙 이름').fill('E2E LOT 고침')
            page.get_by_role('button', name='고친 규칙 저장').click()
            page.get_by_text('새 규칙 "E2E LOT 고침"으로 바꾸고 옛 규칙 "E2E LOT"은 사용 중지', exact=False).wait_for()
            page.get_by_role('link', name='E2E LOT 고침', exact=True).wait_for()
            check('채번 설정: 규칙 고치기(새 규칙 + 옛 규칙 사용 중지)', page.get_by_role('link', name='E2E LOT', exact=True).count() == 0)
        except Exception as e:
            check('채번 설정: 규칙 고치기(새 규칙 + 옛 규칙 사용 중지)', False, str(e)[:80])

        try:  # 「번호 일괄 바꾸기」: 미리보기만(적용은 백업을 만들므로 단위 테스트에서 본다)
            page.locator('div', has=page.get_by_role('link', name='기본 LOT', exact=True)).last.get_by_role('button', name='번호 일괄 바꾸기').click()
            dlg = page.get_by_role('dialog')
            dlg.get_by_text('번호 일괄 바꾸기').wait_for()
            dlg.locator('.ant-table-tbody').wait_for()
            check('채번 설정: 번호 일괄 바꾸기 미리보기', dlg.locator('.ant-alert-error').count() == 0)
            page.keyboard.press('Escape')
        except Exception as e:
            check('채번 설정: 번호 일괄 바꾸기 미리보기', False, str(e)[:80])

        manage('shell', '-c', "from core.models import Item, Lot; i=Item.objects.create(code='E2E-R1', name='E2E 양극재', item_type='RAW'); Lot.objects.create(number='RAW-2611-001', item=i)")
        page.goto('/app/todo')
        page.get_by_role('button', name='명령창 열기').wait_for()  # 화면이 뜬 뒤에 단축키를 누른다
        page.keyboard.press('Control+k')
        page.get_by_placeholder('LOT·품번·번호 또는 동작').fill('2611')
        page.locator('[data-palette-item]').first.wait_for()
        page.keyboard.press('Enter')
        page.wait_for_url('**/app/trace?lot=RAW-2611-001')
        check('명령창: LOT 일부 + Enter → 그 기록', '/app/trace?lot=RAW-2611-001' in page.url, page.url)

        page.goto('/app/todo')
        page.get_by_role('button', name='명령창 열기').wait_for()  # 화면이 뜬 뒤에 단축키를 누른다
        page.keyboard.press('Control+k')
        page.get_by_placeholder('LOT·품번·번호 또는 동작').fill('없는번호-zz')
        page.get_by_text('찾는 기록이 없습니다').wait_for()
        page.keyboard.press('Enter'); page.wait_for_timeout(300)
        check('명령창 결과 없음 Enter → 이동 안 함', page.url.endswith('/app/todo'), page.url)

        ctx2 = browser.new_context(base_url=BASE, storage_state=page.context.storage_state())
        ctx2.add_init_script("Object.defineProperty(window, 'localStorage', {get() { throw new Error('blocked') }})")
        p2 = ctx2.new_page(); p2.goto('/app/todo')
        try:
            p2.locator('[data-widget]').first.wait_for(); ok = True
        except Exception:
            ok = False
        check('localStorage 차단에도 화면 정상', ok)
        ctx2.close()

        page.goto('/app/specs')
        try:
            page.get_by_role('button', name='새 기준서').click()
            page.get_by_label('품번').fill('E2E-R1')
            page.locator('.ant-select-item-option', has_text='E2E-R1').click()
            page.get_by_label('검사 구분').click()
            page.locator('.ant-select-item-option', has_text='수입검사').click()
            page.get_by_role('button', name='만들기').click()
        except Exception:
            pass
        try:
            page.wait_for_url('**/app/specs/*')
        except Exception:
            pass
        spec_id = page.url.rstrip('/').split('/')[-1]
        try:
            ok = api_get(page, f'/api/qms/specs/{spec_id}/')['revision'] == 1
        except Exception:
            ok = False
        check('새 기준서 → Rev.1 초안 페이지', ok, page.url)

        page.goto('/app/specs')
        try:
            page.locator('[data-row]').first.wait_for(timeout=5000)
        except Exception:
            pass
        want = api_get(page, '/api/qms/specs/?tab=latest')['count']
        check('검사기준 목록 줄 수가 API와 같음', want > 0 and page.locator('[data-row]').count() == want, f'API {want}')
        try:
            with page.expect_download(timeout=5000) as dl:
                page.get_by_role('button', name='내보내기').click()
                page.get_by_role('menuitem', name='엑셀 (.xlsx)').click()
            check('목록 내보내기 · 엑셀', open(dl.value.path(), 'rb').read(2) == b'PK', dl.value.suggested_filename)
        except Exception as e:
            check('목록 내보내기 · 엑셀', False, str(e)[:80])
        try:  # PDF = 표 인쇄 화면(회사 이름 띠 + 표) → 인쇄창에서 「PDF로 저장」
            page.get_by_role('button', name='내보내기').click()
            page.get_by_role('menuitem', name='PDF', exact=True).click()
            page.wait_for_url('**/app/print/table**', timeout=8000)
            page.get_by_role('button', name='PDF로 내보내기', exact=False).wait_for(timeout=8000)
            ok = page.locator('.doc-table').count() >= 1
            check('목록 내보내기 · PDF(표 인쇄 화면)', ok, page.url)
            page.go_back()
            page.wait_for_url('**/app/specs**', timeout=8000)
        except Exception as e:
            check('목록 내보내기 · PDF(표 인쇄 화면)', False, str(e)[:80])

        # 기록 페이지: 엑셀 붙여넣기 → 저장 → 승인 → 새 개정
        tsv = '\n'.join(f'항목{i}\t{i},000.5\t{i + 1},000.9\tmm' if i != 3 else f'항목{i}\t\t\t' for i in range(1, 11))
        try:
            page.goto(f'/app/specs/{spec_id}')
            first = page.locator('[data-grid] [data-grid-row] input').first
            first.click()
            page.evaluate("t => { const dt = new DataTransfer(); dt.setData('text/plain', t);"
                          " document.activeElement.dispatchEvent(new ClipboardEvent('paste', {clipboardData: dt, bubbles: true})) }", tsv)
            page.get_by_text('변경 10건').wait_for(timeout=5000)
            page.keyboard.press('Control+s')
            page.get_by_text('저장했습니다').wait_for(timeout=5000)
            chars = api_get(page, f'/api/qms/specs/{spec_id}/')['characteristics']
            check('검사항목 10줄 붙여넣기 → 저장 → 서버 10개', len(chars) == 10 and chars[0]['lsl'] == '1000.5', f'{len(chars)}개')
        except Exception as e:
            check('검사항목 10줄 붙여넣기 → 저장 → 서버 10개', False, str(e)[:80])

        draft_id = ''
        try:
            page.get_by_role('button', name='승인 서명').click()
            page.get_by_label('비밀번호').fill('e2e-pass-123')
            page.get_by_role('button', name='서명', exact=True).click()
            page.get_by_text('승인됨').first.wait_for(timeout=5000)
            page.get_by_role('button', name='새 개정').wait_for(timeout=5000)
            before = page.locator('[data-grid] [data-grid-row] input').first.input_value()
            page.locator('[data-grid] [data-grid-row] input').first.click()
            page.evaluate("t => { const dt = new DataTransfer(); dt.setData('text/plain', t);"
                          " document.activeElement.dispatchEvent(new ClipboardEvent('paste', {clipboardData: dt, bubbles: true})) }", 'X1\tX2\nY1\tY2')
            page.wait_for_timeout(300)
            after = page.locator('[data-grid] [data-grid-row] input').first.input_value()
            # 저장 막대 「변경 N건」만 본다(Playwright는 '변경 '의 끝 공백을 잘라 메뉴 「변경점 관리(4M)」까지 잡았다)
            check('잠긴 기준서 붙여넣기 → 변경 없음', page.get_by_text(re.compile(r'^변경 \d+건$')).count() == 0 and after == before, f'{before!r} → {after!r}')
            page.get_by_role('button', name='새 개정').click()
            page.wait_for_function(f"() => !location.pathname.endsWith('/{spec_id}')", timeout=5000)
            draft_id = page.url.rstrip('/').split('/')[-1]  # 변경 이력 조회·문서 점검이 쓴다
            new = api_get(page, f'/api/qms/specs/{draft_id}/')
            ok = new['revision'] == 2 and len(new['characteristics']) == 10
        except Exception:
            ok = False
        check('승인본 → 새 개정 → Rev.2 초안, 항목 복사', ok, page.url)

        # 인쇄 화면(PDF)·변경 이력 조회
        try:
            page.goto(f'/app/specs/{spec_id}/print')
            page.locator('.doc-page').wait_for(timeout=5000)
            page.emulate_media(media='print')
            pdf = page.pdf(format='A4', print_background=True)
            pages = pdf.count(b'/Type /Page') - pdf.count(b'/Type /Pages')
            bar = page.locator('.print-bar').is_visible()
            check('승인본 인쇄 화면 → PDF A4 1쪽', pages == 1 and not bar, f'{pages}쪽, 인쇄 막대 보임={bar}')
        except Exception as e:
            check('승인본 인쇄 화면 → PDF A4 1쪽', False, str(e)[:80])
        page.emulate_media(media='screen')
        try:
            page.goto(f'/app/specs/{draft_id}/print')
            page.locator('.doc-page').wait_for(timeout=5000)
            check('초안 인쇄 화면에 "초안 — 승인 전"', page.get_by_text('초안 — 승인 전').count() >= 1)
        except Exception as e:
            check('초안 인쇄 화면에 "초안 — 승인 전"', False, str(e)[:80])
        try:
            page.goto(f'/app/audit?model=qms.inspectionspec&id={spec_id}')
            page.locator('[data-audit-row]').first.wait_for(timeout=5000)
            n = page.locator('[data-audit-row]').count()
            check('변경 이력 조회: 저장 이력이 보임', n >= 2, f'{n}줄')
        except Exception as e:
            check('변경 이력 조회: 저장 이력이 보임', False, str(e)[:80])

        # 검사 입력(/app/inspect)·측정·검사 목록·성적서
        manage('shell', '-c', (
            "import datetime; from django.contrib.auth import get_user_model; from django.utils import timezone;"
            "from core.models import Item, Lot; from qms.models import Characteristic, Gauge, InspectionSpec;"
            "i=Item.objects.create(code='E2E-I1', name='E2E 검사 자재', item_type='RAW');"
            "s=InspectionSpec.objects.create(item=i, inspection_type='INCOMING', revision=1, sampling='n=1');"
            "Characteristic.objects.create(spec=s, name='두께', lsl='9.9', usl='10.1', unit='mm');"
            "Characteristic.objects.create(spec=s, name='외관');"
            "InspectionSpec.objects.filter(pk=s.pk).update(approved_at=timezone.now(), approved_by=get_user_model().objects.get(username='boss'));"
            "Gauge.objects.create(number='E2E-G1', name='E2E 마이크로미터', last_calibrated=datetime.date.today());"
            "Lot.objects.create(number='E2E-IN-1', item=i); Lot.objects.create(number='E2E-IN-2', item=i)"))
        scan_ph = 'LOT 번호를 스캔하거나 입력하고 Enter'

        try:
            page.goto('/app/inspect')
            page.locator('[data-row]', has_text='E2E-IN-1').wait_for(timeout=5000)
            ok = page.locator('[data-row]', has_text='E2E-IN-2').count() == 1
        except Exception:
            ok = False
        check('검사 대기에 미검사 LOT', ok)

        # 검사 대기까지 오는 길 안내 → 품목 공정 흐름(BOM·검사 구분·기준 상태)
        try:
            guide = page.get_by_label('검사 대기까지 오는 길').inner_text(timeout=5000)
            iid = api_get(page, '/api/core/items/?q=E2E-I1')['results'][0]['id']
            page.goto(f'/app/items/{iid}')
            tag = page.locator('.iflow-node', has_text='E2E-I1').inner_text(timeout=5000)
            ok, why = '③ 검사 대기' in guide and '수입검사: 기준 승인' in tag, tag[:80]
        except Exception as e:
            ok, why = False, str(e)[:120]
        check('검사 대기 안내·품목 공정 흐름', ok, why)
        page.goto('/app/inspect')

        try:
            page.get_by_placeholder(scan_ph).fill('E2E-IN-1')
            page.keyboard.press('Enter')
            page.get_by_role('button', name='수입검사').click()
            page.get_by_text('두께', exact=True).wait_for(timeout=5000)
            ok = page.get_by_text('9.9 ~ 10.1 mm').count() == 1
        except Exception:
            ok = False
        check('스캔 → 측정 화면', ok, page.url)

        try:
            page.locator('.ant-select').first.click()
            page.locator('.ant-select-item-option', has_text='E2E-G1').click()
            thick = page.locator('tbody tr', has_text='두께').locator('input[inputmode="decimal"]')
            thick.fill('10.0')
            page.get_by_text('합격', exact=True).wait_for(timeout=5000)
            thick.fill('11')
            page.get_by_text('규격 이탈', exact=True).wait_for(timeout=5000)
            ok = page.get_by_text('합격', exact=True).count() == 0
        except Exception:
            ok = False
        check('입력 즉시 색', ok)

        try:
            page.get_by_role('button', name='OK', exact=True).click()
            page.get_by_role('button', name='판정').dblclick()
            page.get_by_text('판정 결과').wait_for(timeout=5000)
            n = api_get(page, '/api/qms/inspections/?tab=INCOMING&q=E2E-IN-1')['count']
            check('판정 두 번 눌러도 1건', n == 1, f'{n}건')
        except Exception as e:
            check('판정 두 번 눌러도 1건', False, str(e)[:80])

        try:
            alert = page.locator('.ant-alert', has_text='부적합')
            alert.wait_for(timeout=5000)
            txt = alert.inner_text()
            ok = any(ch.isdigit() for ch in txt)
        except Exception:
            ok, txt = False, ''
        check('불합격 → 부적합 번호', ok, txt[:60])

        try:
            page.goto('/app/inspect')
            page.get_by_placeholder(scan_ph).fill('E2E-NEW-1')
            page.keyboard.press('Enter')
            page.get_by_text('입고 등록').first.wait_for(timeout=5000)
            # 찍은 번호는 공급자 LOT 칸에 들어간다. 아래 대장 단계가 같은 번호를 쓰도록 우리 LOT 번호도 같게 준다.
            page.locator('.ant-modal').get_by_label('LOT 번호', exact=True).fill('E2E-NEW-1')
            # 품목은 입고 창 안 검색칸에 쳐서 고른다(닫히는 중인 LOT 찾기 목록에도 같은 품번이 보일 수 있다).
            page.locator('.ant-modal .ant-select input').first.fill('E2E 검사 자재')
            page.locator('.ant-select-item-option-active', has_text='E2E-I1').wait_for(timeout=5000)
            page.keyboard.press('Enter')
            page.get_by_label('입고수량').fill('5')
            page.get_by_role('button', name='저장').click()
            page.get_by_role('button', name='수입검사').wait_for(timeout=5000)
            ok, why = True, ''
        except Exception as e:
            ok, why = False, str(e)[:200]
        check('없는 LOT → 입고 창', ok, why)

        insp_id = ''
        try:
            page.goto('/app/inspections?tab=INCOMING')
            row = page.locator('[data-row]', has_text='E2E-IN-1')
            row.wait_for(timeout=5000)
            row.click()
            drawer = page.locator('.ant-drawer-body')
            drawer.get_by_text('측정 결과').wait_for(timeout=5000)  # 미리보기: 검사 정보 표 + 측정 결과 표
            peek = drawer.inner_text()
            if os.environ.get('E2E_SHOTS'):
                page.wait_for_timeout(600)  # 서랍이 다 열린 뒤
                page.screenshot(path=os.path.join(os.environ['E2E_SHOTS'], 'inspection-peek.png'))
            check('검사 미리보기 구성', all(w in peek for w in ('검사 정보', '품번 · 품명', '측정 결과', '판정')), peek[:60])
            page.get_by_role('button', name='전체 화면으로').click()
            page.wait_for_url('**/app/inspections/*')
            insp_id = page.url.rstrip('/').split('/')[-1]
            ok = insp_id.isdigit()
        except Exception:
            ok = False
        check('검사 목록 탭', ok, page.url)

        try:  # 요약 타일 = API 요약, 검사 기록은 검사 입력의 하위 탭이라 사이드바는 「검사 입력」이 강조된다(core/nav.py SUB)
            page.goto('/app/inspections')
            page.locator('[data-summary]').wait_for(timeout=5000)
            s = api_get(page, '/api/qms/inspections/?tab=INCOMING')['summary']
            shown = page.locator('[data-summary]').inner_text()
            sel = page.locator('.ant-menu-item-selected').inner_text()
            ok = '합격률' in shown and str(s['total']) in shown and sel == '검사 입력'
            why = f"{s} / 메뉴 {sel!r}"
        except Exception as e:
            ok, why = False, str(e)[:80]
        check('검사 목록 요약·메뉴 강조', ok, why)

        try:  # 검사 관리대장: 새 줄에서 LOT 스캔 → 품목 열 자동 → 측정값·OK·계측기 → 판정 → 대장 맨 위 줄
            page.goto('/app/ledger?type=INCOMING')
            page.get_by_label('LOT 번호').fill('E2E-NEW-1')
            page.keyboard.press('Enter')
            thick = page.get_by_label('두께', exact=True)
            thick.wait_for(timeout=5000)
            thick.fill('10.0')
            thick.press('Enter')
            page.get_by_label('외관').click()
            page.locator('.ant-select-item-option', has_text='OK').last.click()
            page.get_by_label('계측기').click()
            page.locator('.ant-select-item-option', has_text='E2E-G1').click()
            page.get_by_test_id('ledger-judge').click()
            page.get_by_role('status').filter(has_text='E2E-NEW-1 합격').wait_for(timeout=5000)
            row = page.locator('tbody tr', has_text='E2E-NEW-1')
            row.wait_for(timeout=5000)
            heads = page.locator('thead th').all_inner_texts()
            sel = page.locator('.ant-menu-item-selected').inner_text()
            if os.environ.get('E2E_SHOTS'):
                page.screenshot(path=os.path.join(os.environ['E2E_SHOTS'], 'ledger.png'), full_page=True)
            ok = any(h.startswith('두께') for h in heads) and '10' in row.inner_text() and sel == '검사 입력'
            why = f'머리글 {heads}, 메뉴 {sel!r}'
        except Exception as e:
            ok, why = False, str(e)[:120]
        check('검사 관리대장: 새 줄 스캔→판정→대장 줄', ok, why)

        try:  # 검사 기록 머리 띠: 판정 글자, 측정값 표 머리글, 「⋯」 메뉴에 삭제 1번만
            page.goto(f'/app/inspections/{insp_id}')
            verdict = page.locator('.verdict')
            verdict.wait_for(timeout=5000)
            heads = page.locator('.record-main thead th').all_inner_texts()
            want = ['항목', '하한', '기준(중앙)', '상한', '단위', '측정값', '위치', '판정', '계측기']
            page.get_by_role('button', name='더보기').click()
            menu = page.locator('.ant-dropdown-menu')
            menu.wait_for(timeout=5000)
            deletes = menu.get_by_role('menuitem', name='삭제').count()  # 「삭제」와 「삭제 요청」 모두 잡힌다
            outside = page.get_by_role('button', name='삭제').count()
            primary = page.get_by_role('button', name='내보내기 · PDF').count()
            page.keyboard.press('Escape')
            ok = verdict.inner_text() in ('합격', '불합격', '미판정') and heads == want and deletes == 1 and outside == 0 and primary == 1
            why = f'판정 {verdict.inner_text()!r}, 머리글 {heads}, 메뉴 삭제 {deletes}, 버튼 삭제 {outside}, 인쇄 {primary}'
        except Exception as e:
            ok, why = False, str(e)[:80]
        check('검사 기록: 판정 띠·측정값 표·⋯ 메뉴', ok, why)

        try:  # 검사 기록 오른쪽 '연결' 탭: 이 검사가 가리키는 LOT 묶음
            page.goto(f'/app/inspections/{insp_id}')
            page.get_by_role('tab', name='연결').click()
            panel = page.get_by_role('region', name='연결')
            panel.get_by_role('heading', name='LOT').wait_for(timeout=5000)
            ok, why = panel.get_by_role('link', name='E2E-IN-1').count() >= 1, panel.inner_text()[:80]
        except Exception as e:
            ok, why = False, str(e)[:80]
        check('검사 기록: 연결 탭에 LOT', ok, why)

        try:  # '첨부' 탭: 파일 올리기 → 목록 1줄, 제목은 내려받기 링크
            page.get_by_role('tab', name='첨부').click()
            page.get_by_label('첨부 파일').set_input_files({'name': 'e2e-cert.pdf', 'mimeType': 'application/pdf',
                                                         'buffer': b'%PDF-1.4 e2e'})
            page.get_by_role('button', name='올리기').click()
            row = page.locator('[data-attachment]', has_text='e2e-cert.pdf')
            row.wait_for(timeout=5000)
            href = row.get_by_role('link').first.get_attribute('href') or ''
            ok, why = page.locator('[data-attachment]').count() == 1 and '/attachments/' in href, href
        except Exception as e:
            ok, why = False, str(e)[:80]
        check('검사 기록: 첨부 올리기', ok, why)

        try:  # 메모 칸은 크기 고정, 사진 첨부 → 미리보기 → 저장하면 메모에 사진
            import base64
            png = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==')
            page.goto('/app/memos')
            box = page.get_by_label('메모 내용')
            box.wait_for(timeout=5000)
            resize = box.evaluate('e => getComputedStyle(e).resize')
            page.get_by_label('사진').set_input_files({'name': 'e2e.png', 'mimeType': 'image/png', 'buffer': png})
            preview = page.get_by_alt_text('첨부할 사진 1').count()
            box.fill('E2E 사진 메모')
            page.get_by_role('button', name='메모 저장').click()
            item = page.locator('.memo-item', has_text='E2E 사진 메모')
            item.wait_for(timeout=5000)
            shown = item.get_by_alt_text('메모 사진').count()
            ok, why = resize == 'none' and preview == 1 and shown == 1, f'resize={resize}, 미리보기 {preview}, 저장 후 {shown}'
        except Exception as e:
            ok, why = False, str(e)[:80]
        check('메모: 크기 고정·사진 첨부 저장', ok, why)

        try:  # 급여명세: 「항목⇥금액」 붙여넣기 → 공제 자동 분류·기본급 칸 이동 → 저장하면 표에 한 줄
            page.goto('/app/me')
            page.get_by_role('button', name='급여명세 등록').click()
            drawer = page.locator('.ant-drawer')
            drawer.get_by_label('급여월').fill('2026-03')
            drawer.locator('input[aria-label="항목"]').first.click()
            page.evaluate("t => { const dt = new DataTransfer(); dt.setData('text/plain', t);"
                          " document.activeElement.dispatchEvent(new ClipboardEvent('paste', {clipboardData: dt, bubbles: true})) }",
                          '기본급\t3000000\n식대\t200000\n국민연금\t135000')
            drawer.get_by_text('실수령 3,065,000원').wait_for(timeout=5000)
            drawer.get_by_role('button', name='저장').click()
            page.get_by_role('button', name='2026-03').wait_for(timeout=5000)
            ok, why = page.locator('td', has_text='3,065,000').count() >= 1, ''
        except Exception as e:
            ok, why = False, str(e)[:80]
        check('급여명세: 붙여넣기 등록', ok, why)

        try:  # 급여명세 PDF를 올리면 급여월·기본급·수당·공제가 채워진다(저장은 하지 않는다)
            page.goto('/app/me')
            page.get_by_role('button', name='급여명세 등록').click()
            drawer = page.locator('.ant-drawer')
            drawer.locator('input[type=file]').set_input_files(os.path.join(PROJ, 'personal', 'testdata', 'payslip_rows.pdf'))
            drawer.get_by_text('항목 6개를 읽었습니다').wait_for(timeout=5000)
            drawer.get_by_text('실수령 2,993,910원').wait_for(timeout=5000)
            ok, why = drawer.get_by_label('급여월').input_value() == '2026-03', drawer.get_by_label('급여월').input_value()
        except Exception as e:
            ok, why = False, str(e)[:80]
        check('급여명세: PDF 올리면 자동 채움', ok, why)

        try:
            page.goto(f'/app/inspections/{insp_id}/print')
            page.locator('.doc-page').wait_for(timeout=5000)
            page.emulate_media(media='print')
            pdf = page.pdf(format='A4', print_background=True)
            pages = pdf.count(b'/Type /Page') - pdf.count(b'/Type /Pages')
            bar = page.locator('.print-bar').is_visible()
            check('성적서 A4 1쪽', pages == 1 and not bar, f'{pages}쪽, 인쇄 막대 보임={bar}')
        except Exception as e:
            check('성적서 A4 1쪽', False, str(e)[:80])
        page.emulate_media(media='screen')

        try:
            page.goto('/app/todo')
            page.locator('.ant-menu-submenu-title', has_text='품질관리').click()
            page.get_by_role('menuitem', name='검사 입력', exact=True).click()
            page.wait_for_url('**/app/inspect')
            ok = page.url.endswith('/app/inspect')
            page.get_by_role('tab', name='검사 기록', exact=True).click()  # 하위 메뉴는 화면 위 탭
            page.wait_for_url('**/app/inspections')
            ok = ok and page.url.endswith('/app/inspections')
        except Exception:
            ok = False
        check('메뉴 → 새 화면', ok, page.url)

        try:  # 즉시 확인(300ms) 전에 판정 → 부적합 유형 칸을 보여 주고 저장하지 않는다
            page.goto('/app/inspect')
            page.get_by_placeholder(scan_ph).fill('E2E-IN-2')
            page.keyboard.press('Enter')
            page.get_by_role('button', name='수입검사').click()
            page.locator('.ant-select').first.click()
            page.locator('.ant-select-item-option', has_text='E2E-G1').click()
            page.locator('tbody tr', has_text='외관').get_by_role('button', name='OK', exact=True).click()
            page.locator('tbody tr', has_text='두께').locator('input[inputmode="decimal"]').fill('11')
            page.get_by_role('button', name='판정').click()
            page.get_by_text('불합격 항목이 있습니다').wait_for(timeout=5000)
            n = api_get(page, '/api/qms/inspections/?tab=INCOMING&q=E2E-IN-2')['count']
            ok = n == 0 and page.get_by_placeholder('부적합 유형').count() + page.get_by_text('부적합 유형').count() > 0
        except Exception as e:
            ok, n = False, str(e)[:80]
        check('바로 판정 → 부적합 유형 먼저', ok, f'{n}')

        # 기준정보 새 화면: 품목·BOM, 공정 표, 관리계획서, 엑셀 일괄 등록, 메뉴
        manage('shell', '-c', (
            "from django.contrib.auth import get_user_model; from django.utils import timezone;"
            "from core.models import ImportProfile, Item, Process; from qms.models import ControlPlan, ControlPlanLine;"
            "Process.objects.create(code='E2E-TPL-P', name='E2E 템플릿 공정');"
            "Item.objects.create(code='E2E-C1', name='E2E 자품1', item_type='RAW');"
            "Item.objects.create(code='E2E-C2', name='E2E 자품2', item_type='RAW');"
            "i=Item.objects.create(code='E2E-CP', name='E2E 계획 품번', item_type='FIN');"
            "p=ControlPlan.objects.create(item=i, stage='PRODUCTION', revision=1);"
            "ControlPlanLine.objects.create(plan=p, characteristic='외경', lsl='9.9', usl='10.1', unit='mm', inspection_type='INCOMING');"
            "ControlPlan.objects.filter(pk=p.pk).update(approved_at=timezone.now(), approved_by=get_user_model().objects.get(username='boss'));"
            "ImportProfile.objects.create(name='E2E 품번', target='item', mapping={'code': '품번', 'name': '품명', 'item_type': '구분'})"))
        paste = ("t => { const dt = new DataTransfer(); dt.setData('text/plain', t);"
                 " document.activeElement.dispatchEvent(new ClipboardEvent('paste', {clipboardData: dt, bubbles: true})) }")

        try:
            page.goto('/app/items')
            page.get_by_role('button', name='새 품번').click()
            page.get_by_role('dialog').get_by_role('switch', name='자동 번호').click()  # 직접 입력 경로
            page.get_by_role('dialog').get_by_label('품번').fill('E2E-B1')
            page.get_by_role('dialog').get_by_label('품명').fill('E2E 새 품번')
            page.get_by_role('dialog').get_by_label('구분').click()
            page.locator('.ant-select-item-option', has_text='완제품').click()
            page.get_by_role('button', name='만들기').click()
            page.wait_for_url('**/app/items/*')
            item_id = page.url.rstrip('/').split('/')[-1]
            page.locator('[data-grid]').first.locator('[data-grid-row] input').first.wait_for(timeout=5000)
            page.locator('[data-grid]').first.locator('[data-grid-row] input').first.click()
            page.evaluate(paste, 'E2E-C1 E2E 자품1\t2\nE2E-C2 E2E 자품2\t3')  # 선택 칸은 화면에 보이는 이름 그대로 붙여 넣는다
            page.get_by_text('변경 2건').wait_for(timeout=5000)
            page.keyboard.press('Control+s')
            page.get_by_text('저장했습니다').wait_for(timeout=5000)
            bom = api_get(page, f'/api/core/items/{item_id}/')['bom']
            check('품번 BOM 붙여넣기 저장', len(bom) == 2, f'{len(bom)}줄')
        except Exception as e:
            check('품번 BOM 붙여넣기 저장', False, str(e)[:80])

        try:  # 공정 템플릿: 지금 라우팅을 템플릿으로 저장 → 불러오기 → 저장
            proc = api_get(page, f'/api/core/items/{item_id}/')['process_options'][0]['label']
            page.locator('[data-grid]').nth(1).locator('[data-grid-row] input').first.click()
            page.evaluate(paste, f'10	{proc}')
            page.get_by_text('변경 1건').wait_for(timeout=5000)
            page.keyboard.press('Control+s')
            page.get_by_text('저장했습니다').wait_for(timeout=5000)
            page.get_by_role('button', name='공정 템플릿').click()
            dlg = page.get_by_role('dialog')
            dlg.get_by_label('템플릿 이름').fill('E2E 라인')
            dlg.get_by_role('button', name='지금 라우팅을 템플릿으로 저장').click()
            dlg.get_by_text('템플릿으로 저장했습니다').wait_for(timeout=5000)
            dlg.locator('tr', has_text='E2E 라인').get_by_role('button', name='불러오기').click()
            page.get_by_text('변경 2건').wait_for(timeout=5000)
            page.keyboard.press('Control+s')
            page.get_by_text('변경 2건').wait_for(state='hidden', timeout=5000)
            rt = api_get(page, f'/api/core/items/{item_id}/')['routing']
            check('공정 템플릿 저장·불러오기', [r['seq'] for r in rt] == [10], str(rt))
        except Exception as e:
            check('공정 템플릿 저장·불러오기', False, str(e)[:120])

        try:  # 블록 보기: 공정 블록을 더하고 끌어서 순서를 바꾼 뒤 저장
            opts = api_get(page, f'/api/core/items/{item_id}/')['process_options']
            page.get_by_text('블록', exact=True).click()
            page.get_by_role('button', name='+ 공정').click()
            blocks = page.locator('[data-block]')
            blocks.nth(1).get_by_label('공정').click()
            page.locator('.ant-select-dropdown:visible').get_by_title(opts[-1]['label'], exact=True).click()
            blocks.nth(1).get_by_label('표준시간').fill('7')  # 공정이 하나뿐일 수 있어 표준시간으로 줄을 구별한다
            blocks.nth(1).drag_to(blocks.nth(0))
            page.keyboard.press('Control+s')
            page.get_by_text(re.compile(r'^변경 \d+건')).wait_for(state='hidden', timeout=5000)  # 앞 단계 저장 알림이 남아 있어 변경 띠로 기다린다
            rt = api_get(page, f'/api/core/items/{item_id}/')['routing']
            check('라우팅 블록 끌어 순서 바꾸기', [(r['seq'], r['std_minutes']) for r in rt] == [(10, '7'), (20, '')], str(rt))
        except Exception as e:
            check('라우팅 블록 끌어 순서 바꾸기', False, str(e)[:120])
        finally:
            page.evaluate("localStorage.removeItem('routing-view')")

        # 규칙 기반 자동 품번: 제품코드 → 도면 품번
        import re

        def pick_auto(label, text):
            dlg = page.get_by_role('dialog')
            dlg.get_by_label(label, exact=True).click()
            page.locator('.ant-select-dropdown:visible .ant-select-item-option', has_text=re.compile('^' + re.escape(text) + '( |$)')).first.click()

        try:
            page.goto('/app/items')
            page.get_by_role('button', name='새 품번').click()
            dlg = page.get_by_role('dialog')
            pick_auto('규칙', '제품코드')
            pick_auto('품목분류', '1')
            pick_auto('산업분류', 'V')
            pick_auto('고객사', 'DC')
            pv = dlg.get_by_test_id('number-preview')
            pv.wait_for(timeout=5000)
            num = re.search(r'(1VDC\d{3})', pv.inner_text()).group(1)
            dlg.get_by_label('품명', exact=True).fill('E2E 자동 번호')
            dlg.get_by_role('button', name='만들기').click()
            page.wait_for_url('**/app/items/*')
            page.get_by_label('품번', exact=True).wait_for(timeout=5000)
            code_ok = page.get_by_label('품번', exact=True).input_value() == num
            parts = page.get_by_test_id('code-parts').inner_text()
            check('자동 번호 제품코드 등록·풀이', code_ok and '디피코' in parts, f'{num} {parts}')

            page.goto('/app/items')
            page.get_by_role('button', name='새 품번').click()
            pick_auto('규칙', '도면 품번')
            pick_auto('제품코드', num)
            pick_auto('설계자료분류', 'AS')
            dlg.get_by_test_id('number-preview').wait_for(timeout=5000)
            dlg.get_by_label('품명', exact=True).fill('E2E 자동 도면')
            dlg.get_by_role('button', name='만들기').click()
            page.wait_for_url('**/app/items/*')
            page.get_by_label('품번', exact=True).wait_for(timeout=5000)
            c2 = page.get_by_label('품번', exact=True).input_value()
            check('자동 번호 도면 품번', bool(re.match(r'^1VDC\d{3}-AS\d{3}$', c2)), c2)
        except Exception as e:
            check('자동 번호 품번 등록', False, str(e)[:120])

        try:  # 원자재 Connector 경로: 중분류 코드가 Capacitor 것으로 섞이지 않아야 한다
            page.goto('/app/items')
            page.get_by_role('button', name='새 품번').click()
            dlg = page.get_by_role('dialog')
            pick_auto('규칙', '원자재')
            pick_auto('품목분류', '3')
            pick_auto('자재분류', '2')
            page.wait_for_timeout(500)  # 앞 목록이 닫히는 동안 같은 코드 옵션이 겹쳐 잡힌다
            pick_auto('자재 대분류', '1')
            page.wait_for_timeout(500)
            dlg.get_by_label('자재 중분류', exact=True).click()
            page.wait_for_timeout(500)
            mids = page.locator('.ant-select-dropdown:visible .ant-select-item-option').all_inner_texts()
            page.locator('.ant-select-dropdown:visible .ant-select-item-option', has_text=re.compile('^0( |$)')).first.click()
            page.wait_for_timeout(500)
            pick_auto('자재 소분류', '0')
            dlg.get_by_test_id('number-preview').wait_for(timeout=5000)
            check('자동 번호 원자재 Connector 경로', any(t.startswith('0 ') for t in mids), f'{mids} {dlg.get_by_test_id("number-preview").inner_text()}')
        except Exception as e:
            check('자동 번호 원자재 Connector 경로', False, str(e)[:400])

        try:
            page.goto('/app/processes')
            page.locator('[data-grid] [data-grid-row]').first.wait_for(timeout=5000)
            rows = page.locator('[data-grid] [data-grid-row]')
            inputs = rows.nth(rows.count() - 1).locator('input')  # 입력하면 빈 줄이 또 생기므로 줄을 먼저 고정한다
            inputs.nth(0).fill('E2E-P9')
            inputs.nth(1).fill('E2E 공정')
            page.get_by_role('button', name='저장 (Ctrl+S)').click()
            page.get_by_text('저장했습니다').wait_for(timeout=5000)
            page.reload()
            page.locator('[data-grid] [data-grid-row] input[value="E2E-P9"]').wait_for(timeout=5000)
            ok = any(r['code'] == 'E2E-P9' for r in api_get(page, '/api/core/processes/')['rows'])
        except Exception as e:
            ok = False
        check('공정 표 줄 추가', ok)

        plan_id = ''
        try:
            page.goto('/app/plans')
            page.locator('[data-row]', has_text='E2E-CP').click()
            page.get_by_role('button', name='전체 화면으로').click()
            page.wait_for_url('**/app/plans/*')
            plan_id = page.url.rstrip('/').split('/')[-1]
            page.get_by_role('button', name='더보기').click()  # 주요 버튼 밖의 동작은 「⋯」 메뉴에 있다
            page.get_by_role('menuitem', name='검사기준 초안 만들기').click()
            page.locator('.ant-alert a[href*="/app/specs/"]').first.wait_for(timeout=5000)
            links = page.locator('.ant-alert a[href*="/app/specs/"]').count()
            page.get_by_role('button', name='새 개정').click()
            page.wait_for_function(f"() => !location.pathname.endsWith('/{plan_id}')", timeout=5000)
            rev = api_get(page, f'/api/qms/plans/{page.url.rstrip("/").split("/")[-1]}/')['revision']
            ok = links >= 1 and rev == 2
            detail = f'링크 {links}개, Rev.{rev}'
        except Exception as e:
            ok, detail = False, str(e)[:80]
        check('관리계획서 새 개정·검사기준 초안', ok, detail)

        try:
            page.goto(f'/app/plans/{plan_id}/print')
            page.locator('.doc-page').wait_for(timeout=5000)
            page.emulate_media(media='print')
            pdf = page.pdf(format='A4', landscape=True, print_background=True)
            pages = pdf.count(b'/Type /Page') - pdf.count(b'/Type /Pages')
            check('관리계획서 PDF A4 가로 1쪽', pages == 1, f'{pages}쪽')
        except Exception as e:
            check('관리계획서 PDF A4 가로 1쪽', False, str(e)[:80])
        page.emulate_media(media='screen')

        try:
            page.goto('/app/import')
            page.get_by_label('가져오기 설정').click()
            page.locator('.ant-select-item-option', has_text='E2E 품번').click()
            csv_path = os.path.join(env['QMS_DATA_DIR'], 'import.csv')
            with open(csv_path, 'w', encoding='utf-8-sig') as f:
                f.write('품번,품명,구분\nE2E-IM1,가져온1,원자재\nE2E-IM2,가져온2,완제품\n')
            page.get_by_label('파일 선택').set_input_files(csv_path)
            page.get_by_role('button', name='미리보기').click()
            page.locator('.ant-table-tbody tr[data-row-key]').first.wait_for(timeout=5000)
            n = page.locator('.ant-table-tbody tr[data-row-key]').count()
            page.get_by_role('button', name='확정').click()
            page.get_by_text('2건 등록했습니다.').wait_for(timeout=5000)
            check('엑셀 일괄 등록 미리보기→확정', n == 2, f'미리보기 {n}줄')
        except Exception as e:
            check('엑셀 일괄 등록 미리보기→확정', False, str(e)[:80])

        try:  # 3단계 ②: 빈 양식을 받아 채워 올리면 설정 없이 들어간다
            page.goto('/app/import')
            page.get_by_label('가져오기 설정').click()
            page.keyboard.type('품목')
            page.locator('.ant-select-item-option[title="품목"]').click()
            with page.expect_download() as dl:
                page.get_by_text('CSV', exact=True).click()  # 엑셀 양식 옆 CSV 단추
            with open(dl.value.path(), encoding='utf-8-sig') as f:
                head = f.read().strip()
            csv_path = os.path.join(env['QMS_DATA_DIR'], 'template.csv')
            with open(csv_path, 'w', encoding='utf-8-sig') as f:
                f.write(head + '\nE2E-TP1,빈 양식,원자재\n')
            page.get_by_label('파일 선택').set_input_files(csv_path)
            page.get_by_role('button', name='미리보기').click()
            page.locator('.ant-table-tbody tr[data-row-key]').first.wait_for(timeout=5000)
            page.get_by_role('button', name='확정').click()
            page.get_by_text('1건 등록했습니다.').wait_for(timeout=5000)
            check('빈 양식 받기 → 채워 올리기', head == '품번,품명,구분', head)
        except Exception as e:
            check('빈 양식 받기 → 채워 올리기', False, str(e)[:80])

        try:
            page.goto('/app/todo')
            page.locator('.ant-menu-submenu-title', has_text='기준정보').click()
            page.get_by_role('menuitem', name='품목·BOM·라우팅', exact=True).click()
            page.wait_for_url('**/app/items')
            ok = page.url.endswith('/app/items')
        except Exception:
            ok = False
        check('메뉴 → 기준정보 새 화면', ok, page.url)

        # REC-03: 설명서 목록 → 기록 화면(칸·변경 이력 탭)
        try:
            page.goto('/app/r/qms/gauge')
            page.locator('.ant-table-tbody tr', has_text='E2E-G1').click()
            page.wait_for_url('**/app/r/qms/gauge/*')
            page.locator('.record-sections', has_text='E2E 마이크로미터').wait_for(timeout=5000)
            page.get_by_role('tab', name='변경 이력').click()
            page.get_by_text('생성').first.wait_for(timeout=5000)
            ok = True
        except Exception as e:
            ok, page_err = False, str(e)[:80]
        check('기록 화면: 계측기 목록 → 상세·변경 이력', ok, page.url if ok else page_err)

        # REC-05: 기록 화면에서 수정 → 저장 → 칸에 반영·변경 이력
        try:
            page.get_by_role('button', name='수정').click()
            name = page.locator('#name')
            name.fill('E2E 마이크로미터 2')
            page.get_by_role('button', name='저장').click()
            page.locator('.record-sections', has_text='E2E 마이크로미터 2').wait_for(timeout=5000)
            page.get_by_role('tab', name='변경 이력').click()
            page.locator('.record-side li', has_text='· 변경').first.wait_for(timeout=5000)
            ok = True
        except Exception as e:
            ok, page_err = False, str(e)[:80]
        check('기록 화면: 수정 → 저장', ok, page.url if ok else page_err)

        # REC-08: 부적합 기록 화면에서 MRB 처분(비밀번호) → 종결, 폐기는 보류 유지
        manage('shell', '-c', (
            "from core.models import Item, Lot, Nonconformance;"
            "i=Item.objects.create(code='E2E-NC', name='E2E 부적합 자재', item_type='RAW');"
            "Nonconformance.objects.create(lot=Lot.objects.create(number='E2E-NC-1', item=i), origin='INCOMING',"
            " description='E2E 찍힘', defect_type='외관', sorting_result='전수', contained_qty=1)"))
        try:
            page.goto('/app/r/core/nonconformance')
            page.locator('.ant-table-tbody tr', has_text='E2E-NC-1').click()
            page.wait_for_url('**/app/r/core/nonconformance/*')
            page.get_by_role('button', name='처분').click()
            page.locator('.ant-modal .ant-select').first.click()
            page.locator('.ant-select-item-option', has_text='폐기').click()
            page.locator('.ant-modal input[type=password]').fill('e2e-pass-123')
            page.get_by_role('button', name='처분 승인').click()
            page.locator('.record-sections', has_text='폐기').wait_for(timeout=5000)
            page.locator('.ant-table-tbody tr', has_text='E2E-NC-1').first.wait_for(timeout=5000)  # 보류 표
            ok, page_err = page.get_by_role('button', name='처분', exact=True).count() == 0, '처분 버튼이 남음'
        except Exception as e:
            ok, page_err = False, str(e)[:80]
        check('기록 화면: 부적합 MRB 처분', ok, page.url if ok else page_err)

        # W3: 기록 양식지(A4 한 장) — 상세의 버튼과 옛 /print/ 주소 둘 다 새 양식지로
        try:
            rec = re.search(r'/app/r/core/nonconformance/(\d+)', page.url).group(1)
            page.get_by_role('button', name='양식지 · 인쇄').click()
            page.wait_for_url(f'**/app/r/core/nonconformance/{rec}/print')
            page.locator('.doc-title', has_text='부적합 보고서').wait_for(timeout=5000)
            page.locator('.doc-h2', has_text='① ').first.wait_for(timeout=5000)
            page.goto(f'/print/core/nonconformance/{rec}/')
            page.wait_for_url(f'**/app/r/core/nonconformance/{rec}/print')
            page.locator('.doc-page', has_text='E2E 찍힘').wait_for(timeout=5000)
            ok, page_err = True, ''
        except Exception as e:
            ok, page_err = False, str(e)[:120]
        if os.environ.get('E2E_SHOTS'):
            page.screenshot(path=os.path.join(os.environ['E2E_SHOTS'], 'nc-sheet.png'), full_page=True)
        check('기록 양식지: 부적합 보고서(구역 표) · 옛 인쇄 주소 → 새 양식지', ok, page.url if ok else page_err)

        # W4: PPAP 요소에 문서·증적 기록을 새 화면에서 잇고, 요소 표에서 양식지로 연다
        out = manage('shell', '-c', (
            "from django.contrib.auth import get_user_model; from django.utils import timezone;"
            "from core.models import Item; from qms.models import ControlPlan, Document, PpapSubmission;"
            "i=Item.objects.create(code='E2E-PP', name='E2E PPAP 품번', item_type='FIN');"
            "ControlPlan.objects.create(item=i, stage='PRODUCTION', revision=1);"
            "Document.objects.create(number='E2E-DOC', title='E2E 외관 승인 보고서', doc_type='보고서');"
            "s=PpapSubmission.objects.create(item=i, customer='E2E 고객', reason='신규', level=1);"
            "print(s.pk, s.elements.get(number=13).pk)")).stdout.decode().split()
        try:
            sub_pk, el_pk = out[-2], out[-1]
            page.goto(f'/app/r/qms/ppapelement/{el_pk}')
            page.get_by_role('button', name='수정').click()
            page.locator('#document').click()
            page.locator('.ant-select-item-option', has_text='E2E-DOC').click()
            page.locator('#record').click()
            page.locator('.ant-select-item-option', has_text='관리계획서 · E2E-PP').click()
            page.get_by_role('button', name='저장').click()
            page.locator('.record-sections', has_text='E2E-DOC').wait_for(timeout=5000)
            page.goto(f'/app/r/qms/ppapsubmission/{sub_pk}')
            row = page.locator('.ant-table-tbody tr', has_text='외관 승인 보고서(AAR)')
            row.get_by_role('link', name='기록').wait_for(timeout=5000)
            with page.expect_popup() as pop:
                row.get_by_role('link', name='문서').click()
            sheet = pop.value
            sheet.wait_for_url('**/app/r/qms/document/*/print')
            sheet.locator('.doc-page', has_text='E2E 외관 승인 보고서').wait_for(timeout=5000)
            if os.environ.get('E2E_SHOTS'):
                page.screenshot(path=os.path.join(os.environ['E2E_SHOTS'], 'ppap-elements.png'), full_page=True)
            sheet.close()
            ok, page_err = True, ''
        except Exception as e:
            ok, page_err = False, str(e)[:120]
        check('PPAP 요소: 문서·증적 기록 잇기 → 요소 표에서 양식지 열기', ok, page.url if ok else page_err)

        # 한눈에 보기(P3): 기한 지난 CAPA → 상태 보드 CAPA 줄의 빨간 「지연 N」 칸 → 누르면 지연 탭
        manage('shell', '-c', (
            "import datetime; from django.contrib.auth import get_user_model; from django.utils import timezone;"
            "from qms.models import Capa;"
            "Capa.objects.create(title='E2E 늦은 대책', source='OTHER', action='x', owner=get_user_model().objects.get(username='boss'),"
            " due_date=timezone.localdate() - datetime.timedelta(days=5))"))
        try:
            page.goto('/app/hub/품질보증 및 개선')
            page.locator('.hub-tile-late', has_text='시정조치(CAPA)').wait_for(timeout=8000)
            if os.environ.get('E2E_SHOTS'):
                page.screenshot(path=os.path.join(os.environ['E2E_SHOTS'], 'hub.png'), full_page=True)
            row = page.locator('.hub-row', has_text='시정조치(CAPA)')
            row.locator('.hub-chip-late').click(timeout=8000)
            page.wait_for_url('**/app/r/qms/capa?tab=late')
            page.locator('.ant-table-tbody tr', has_text='E2E 늦은 대책').wait_for(timeout=5000)
            ok, page_err = True, ''
        except Exception as e:
            ok, page_err = False, str(e)[:120]
        check('한눈에 보기: 지연 칸·상태 보드 「지연 N」 → 지연 탭', ok, page.url if ok else page_err)

        # 문서 열람 확인: 승인된 개정 → 「읽었음」 → 열람 확인 표에 내 이름, 버튼 사라짐
        rev_pk = manage('shell', '-c', (
            "from django.contrib.auth import get_user_model; from django.utils import timezone;"
            "from qms.models import Document, DocumentRevision;"
            "d = Document.objects.create(number='E2E-WI-01', title='E2E 작업표준');"
            "r = DocumentRevision.objects.create(document=d, change_note='제정', body='본문',"
            " approved_by=get_user_model().objects.get(username='boss'), approved_at=timezone.now());"
            "print(r.pk)")).stdout.decode().split()[-1]  # shell이 앞에 자동 import 안내를 찍는다
        try:
            page.goto(f'/app/r/qms/documentrevision/{rev_pk}')
            page.get_by_role('button', name='읽었음 (열람 확인)').click(timeout=8000)
            page.locator('section', has_text='열람 확인').locator('.ant-table-tbody tr', has_text='boss').wait_for(timeout=5000)
            ok = page.get_by_role('button', name='읽었음 (열람 확인)').count() == 0
            page_err = '' if ok else '버튼이 남음'
        except Exception as e:
            ok, page_err = False, str(e)[:120]
        check('문서 열람 확인: 「읽었음」 → 열람 확인 표', ok, page.url if ok else page_err)

        # 문서 절 일괄 가져오기: 워드에서 복사한 글을 붙여 넣으면 번호 줄이 절 제목, 탭 줄이 표가 된다
        draft_pk = manage('shell', '-c', (
            "from qms.models import Document, DocumentRevision;"
            "d = Document.objects.create(number='E2E-WI-02', title='E2E 붙여넣기 표준');"
            "print(DocumentRevision.objects.create(document=d, change_note='제정').pk)")).stdout.decode().split()[-1]
        try:
            page.goto(f'/app/r/qms/documentrevision/{draft_pk}')
            page.get_by_role('button', name='수정').click()
            page.get_by_role('button', name='글 붙여 넣어 절 만들기').click()
            page.get_by_label('붙여 넣을 문서 글').fill('1. 목적\n이 표준은 예시다.\n2. 책임\n부서\t책임\n품질\t승인\n1.1 세부는 글로 남는다')
            page.get_by_role('button', name='절 2개 뒤에 붙이기').click()
            page.get_by_role('button', name='저장').click()
            page.get_by_role('button', name='수정').wait_for(timeout=8000)
            got = manage('shell', '-c', (
                f"from qms.models import DocumentRevision; import json; print(json.dumps(DocumentRevision.objects.get(pk={draft_pk}).sections))"
            )).stdout.decode().strip().splitlines()[-1]
            secs = json.loads(got)
            ok = [(x['title'], x['columns'], x['rows']) for x in secs] == [('1. 목적', [], []), ('2. 책임', ['부서', '책임'], [['품질', '승인']])] \
                and secs[1]['text'] == '1.1 세부는 글로 남는다'
            page_err = got[:120]
        except Exception as e:
            ok, page_err = False, str(e)[:120]
        check('문서 절 일괄 가져오기: 붙여 넣은 글 → 절·표', ok, page_err)

        # 규격 조항 매트릭스(C1): 근거 문서 없는 조항은 「빈칸」 → 상태 거름 → 「문서 연결」은 조항을 채운 새 연결 화면
        manage('shell', '-c', (
            "from qms.models import Clause, ClauseDocument, Document, Standard;"
            "s = Standard.objects.create(code='E2E-ISO', name='E2E 인증 규격');"
            "Clause.objects.create(standard=s, number='8.4', title='E2E 외부 제공');"
            "c = Clause.objects.create(standard=s, number='7.1.5', title='E2E 측정 자원');"
            "ClauseDocument.objects.create(clause=c, document=Document.objects.create(number='E2E-QP-71', title='E2E 계측기 절차'));"
            "import datetime; from qms.models import Certificate; t = datetime.date.today();"
            "Certificate.objects.create(standard=s, certifier='E2E 인증원', cert_no='E2E-C-1', issued_on=t, valid_until=t + datetime.timedelta(days=30))"))
        try:
            page.goto('/app/clauses')
            page.locator('.ant-table-row', has_text='E2E 외부 제공').wait_for(timeout=8000)
            if os.environ.get('E2E_SHOTS'):
                page.screenshot(path=os.path.join(os.environ['E2E_SHOTS'], 'clauses.png'), full_page=True)
            menu = page.locator('.ant-menu-item-selected').first.inner_text().strip()
            cert = page.locator('.ant-tag', has_text='E2E-C-1').inner_text().strip()  # 회사 인증서(C2) D-day
            page.locator('.ant-tag-checkable', has_text='빈칸').click()
            rows = page.locator('.ant-table-row').count()
            page.get_by_role('link', name='문서 연결', exact=True).click()
            page.wait_for_url(re.compile(r'/app/r/qms/clausedocument/new\?clause=\d+$'), timeout=8000)
            ok = (menu, rows) == ('규격 조항 매트릭스', 1) and 'D-30' in cert
            page_err = f'메뉴 {menu!r} 줄 {rows} 인증서 {cert!r}'
        except Exception as e:
            ok, page_err = False, str(e)[:120]
        check('규격 조항 매트릭스: 인증서 D-day·빈칸 거름 → 문서 연결', ok, page.url if ok else page_err)

        # 인증서 PDF를 올리면 서버가 읽어(저장 안 함) 규격·번호·기관·범위·발행일·유효기한 칸을 채운다
        cert_pdf = os.path.join(tempfile.gettempdir(), 'e2e-cert-read.pdf')
        manage('shell', '-c', (
            "from personal.tests_pdf import make_pdf;"
            f"open(r'{cert_pdf}', 'wb').write(make_pdf([(50, 700, '인증번호 : E2E-Q-777'), (50, 680, '인증규격 : E2E-ISO'),"
            "(50, 660, '인증범위 : E2E 부품 생산'), (50, 640, '유효기간 : 2026.01.01 ~ 2029.12.31'), (50, 620, '인증기관 : E2E 인증원')]))"))
        try:
            page.goto('/app/r/qms/certificate/new')
            page.locator('input[type=file]').set_input_files(cert_pdf)
            page.get_by_text('칸을 읽어 채웠습니다').wait_for(timeout=8000)
            got = (page.locator('#cert_no').input_value(), page.locator('#valid_until').input_value(), page.locator('#issued_on').input_value())
            ok = got == ('E2E-Q-777', '2029-12-31', '2026-01-01')
            page_err = repr(got)
        except Exception as e:
            ok, page_err = False, str(e)[:120]
        check('회사 인증서: PDF 올리면 인증 내용 자동 채움', ok, page.url if ok else page_err)

        # 문서 체계(P6a): 부서별 결재서 × 입력·출력 양식 칩 → 대장 연결 칩을 누르면 관리대장(수입검사)
        manage('shell', '-c', (
            "from core.models import Department; from qms.models import Document, DocumentForm;"
            "dep = Department.objects.create(code='E2E-QA', name='E2E 품질팀');"
            "d = Document.objects.create(number='E2E-PQ-07', title='E2E 수입검사 절차', department=dep);"
            "DocumentForm.objects.create(document=d, code='E2E-PQ-07-01', name='수입검사 의뢰서', direction='IN',"
            " fields=[{'name': '의뢰 내용', 'kind': 'text', 'required': True}, {'name': '수량', 'kind': 'number'}]);"
            "DocumentForm.objects.create(document=d, code='E2E-PQ-07-02', name='수입검사 관리대장', direction='OUT', target='ledger:INCOMING')"))
        try:
            page.goto('/app/documents')
            card = page.locator('.ant-card', has_text='E2E 품질팀')
            card.locator('.form-chip', has_text='E2E-PQ-07-01').wait_for(timeout=8000)
            if os.environ.get('E2E_SHOTS'):
                page.screenshot(path=os.path.join(os.environ['E2E_SHOTS'], 'documents.png'), full_page=True)
            menu = page.locator('.ant-menu-item-selected').first.inner_text().strip()
            card.locator('.form-chip', has_text='E2E-PQ-07-02').click()
            page.wait_for_url('**/app/ledger?type=INCOMING', timeout=8000)
            ok, page_err = menu == '문서 체계', f'메뉴 {menu!r}'
        except Exception as e:
            ok, page_err = False, str(e)[:120]
        check('문서 체계: 부서 카드·양식 칩 → 관리대장', ok, page.url if ok else page_err)

        # 양식 기록(P6b): 연결 기록 없는 양식 칩 → 양식 대장 → 새 기록 → 항목대로 입력·저장 → 대장에 한 줄
        try:
            page.goto('/app/documents')
            page.locator('.form-chip', has_text='E2E-PQ-07-01').click()
            page.wait_for_url(re.compile(r'/app/documents/forms/\d+$'), timeout=8000)
            page.get_by_role('button', name='새 기록').click()
            page.get_by_label('의뢰 내용').fill('E2E 의뢰')
            page.get_by_label('수량').fill('3')
            page.locator('.ant-drawer-footer').get_by_role('button', name='저장').click()
            page.locator('.ant-table-row', has_text='E2E 의뢰').wait_for(timeout=8000)
            if os.environ.get('E2E_SHOTS'):
                page.screenshot(path=os.path.join(os.environ['E2E_SHOTS'], 'form-ledger.png'), full_page=True)
            menu = page.locator('.ant-menu-item-selected').first.inner_text().strip()
            ok, page_err = menu == '문서 체계', f'메뉴 {menu!r}'
        except Exception as e:
            ok, page_err = False, str(e)[:120]
        check('양식 기록: 양식 칩 → 대장 → 새 기록 저장', ok, page.url if ok else page_err)

        # 양식 기록 엑셀 붙여넣기(여러 건 한꺼번에) → 기록 열어 양식지 인쇄
        try:
            page.get_by_role('button', name='엑셀에서 붙여넣기').click()
            page.locator('.ant-modal textarea').fill('의뢰 내용\t수량\nE2E 붙여1\t1\nE2E 붙여2\t2')
            page.locator('.ant-modal').get_by_role('button', name='저장').click()
            page.locator('.ant-table-row', has_text='E2E 붙여2').wait_for(timeout=8000)
            page.locator('.ant-table-row', has_text='E2E 붙여1').click()
            page.locator('.ant-drawer-extra').get_by_role('link', name='인쇄').click()
            page.wait_for_url(re.compile(r'/app/r/qms/formrecord/\d+/print$'), timeout=8000)
            page.locator('.doc-title', has_text='수입검사 의뢰서').wait_for(timeout=5000)
            page.locator('.doc-page', has_text='E2E 붙여1').wait_for(timeout=5000)
            ok, page_err = True, ''
        except Exception as e:
            ok, page_err = False, str(e)[:120]
        check('양식 기록: 엑셀 붙여넣기 2건 → 양식지 인쇄', ok, page.url if ok else page_err)

        # 기록 화면 새로 만들기: 목록 「새로 만들기」 → 입력 → 저장 → 새 기록 화면
        try:
            page.goto('/app/r/core/department')
            page.get_by_role('link', name='새로 만들기').click()
            page.wait_for_url('**/app/r/core/department/new')
            page.locator('#code').fill('E2E-DEPT')
            page.locator('#name').fill('E2E 부서')
            page.get_by_role('button', name='저장').click()
            page.wait_for_url(re.compile(r'/app/r/core/department/\d+$'))
            page.locator('.record-sections', has_text='E2E 부서').wait_for(timeout=5000)
            ok = True
        except Exception as e:
            ok, page_err = False, str(e)[:80]
        check('기록 화면: 새로 만들기', ok, page.url if ok else page_err)

        # 메뉴 「부적합 등록」 → 새 화면 → 등록 → 보류 안내와 상세 링크
        try:
            page.goto('/app/todo')
            page.locator('.ant-menu-submenu-title', has_text='품질보증').click()
            page.get_by_role('menuitem', name='부적합(NCR)', exact=True).click()
            page.get_by_role('tab', name='부적합 등록', exact=True).click()  # 하위 메뉴는 화면 위 탭
            page.wait_for_url('**/app/nc-new')
            page.get_by_placeholder('스캔하거나 번호·품번 일부 입력').fill('RAW-2611-001')
            page.get_by_label('부적합 내용').fill('E2E 간편 등록')
            page.get_by_role('button', name='등록', exact=True).click()
            page.get_by_text('LOT RAW-2611-001 보류').wait_for(timeout=5000)
            page.get_by_role('link', name='부적합 상세 열기').click()
            page.wait_for_url(re.compile(r'/app/r/core/nonconformance/\d+$'))
            ok, page_err = True, ''
        except Exception as e:
            ok, page_err = False, str(e)[:80]
        check('부적합 등록 새 화면 → 보류 → 상세', ok, page.url if ok else page_err)

        # 사용자 정의 칸: 새 기록 화면에서 선택지를 Enter로 넣어 저장 (1단계 시스템 관리)
        try:
            page.goto('/app/r/core/fielddef/new')
            page.locator('#target').click()
            page.keyboard.type('부서')
            page.keyboard.press('Enter')
            page.locator('#key').fill('e2e_bank')
            page.locator('#label').fill('E2E 은행')
            page.locator('#kind').click()
            page.keyboard.type('선택')
            page.keyboard.press('Enter')
            page.locator('#choices').click()
            for t in ('국민', '신한'):
                page.keyboard.type(t)
                page.keyboard.press('Enter')
            page.get_by_role('button', name='저장').click()
            page.wait_for_url(re.compile(r'/app/r/core/fielddef/\d+$'))
            page.get_by_text('국민, 신한').wait_for(timeout=5000)
            ok, page_err = True, ''
        except Exception as e:
            ok, page_err = False, str(e)[:120]
        check('사용자 정의 칸 새로 만들기 → 선택지 Enter 입력 → 상세 "국민, 신한"', ok, page.url if ok else page_err)

        # 옛 서버 화면을 대신한 새 화면(W2-2): 모듈 설정 표, 심사 자료 출력 품번 선택
        try:
            page.goto('/app/modules')
            page.get_by_role('switch', name='QMS 품질관리 켜짐').wait_for(timeout=5000)
            page.goto('/app/audit-pack')
            page.get_by_text('품번을 고르면').wait_for(timeout=5000)
            item = api_get(page, '/api/qms/audit-pack/')['items'][0]['id']
            page.goto(f'/app/audit-pack?item={item}')
            page.get_by_role('heading', name='1. 검사 요약').wait_for(timeout=5000)
            ok, page_err = True, ''
        except Exception as e:
            ok, page_err = False, str(e)[:120]
        if os.environ.get('E2E_SHOTS'):
            page.screenshot(path=os.path.join(os.environ['E2E_SHOTS'], 'audit-pack.png'), full_page=True)
        check('모듈 설정·심사 자료 출력 새 화면', ok, page.url if ok else page_err)

        # 파일·JSON 칸 양식도 관리 화면 대신 새 화면에서 만든다(W2-3): 엑셀 보고서 양식
        try:
            page.goto('/app/r/qms/exceltemplate/new')
            page.locator('#name').fill('E2E 양식')
            page.locator('#target').click()
            page.keyboard.type('부적합')
            page.keyboard.press('Enter')
            page.locator('input[type=file]').set_input_files({'name': 'e2e-template.xlsx', 'buffer': b'x',
                                                              'mimeType': 'application/octet-stream'})
            page.locator('#mapping').fill('{"B3": "number"}')
            page.get_by_role('button', name='저장').click()
            page.wait_for_url(re.compile(r'/app/r/qms/exceltemplate/\d+$'))
            page.get_by_text('e2e-template').first.wait_for(timeout=5000)
            ok, page_err = True, ''
        except Exception as e:
            ok, page_err = False, str(e)[:120]
        check('엑셀 보고서 양식 새로 만들기 → 파일·셀 매핑 저장', ok, page.url if ok else page_err)

        # 리스크·기회 등록부(H1): 새 화면에서 발생가능성·영향을 고르면 서버가 점수·등급을 매긴다
        try:
            page.goto('/app/r/qms/risk/new')
            page.locator('#title').fill('E2E 단일 공급사 의존')
            for f, v in (('likelihood', '2'), ('impact', '3')):
                page.locator(f'#{f}').click()
                page.keyboard.type(v)
                page.keyboard.press('Enter')
            page.get_by_role('button', name='저장').click()
            page.wait_for_url(re.compile(r'/app/r/qms/risk/\d+$'))
            page.get_by_text('보통', exact=True).first.wait_for(timeout=5000)
            ok, page_err = True, ''
        except Exception as e:
            ok, page_err = False, str(e)[:120]
        check('리스크·기회 새로 만들기 → 점수·등급(보통)', ok, page.url if ok else page_err)

        # 문서 체계(B): 승인된 옛 개정 배포본 + 새 개정 승인 → 문서 화면 상태 「시행」·다음 검토일, 배포는 「회수 필요」
        dist_pk = manage('shell', '-c', (
            "from django.contrib.auth import get_user_model; from django.utils import timezone;"
            "from qms.models import Document, DocumentDistribution, DocumentRevision;"
            "u = get_user_model().objects.get(username='boss');"
            "d = Document.objects.create(number='E2E-QP-B', title='E2E 문서 관리 절차서', level='PROC', review_months=12);"
            "old = DocumentRevision.objects.create(document=d, change_note='제정', body='본문');"
            "DocumentRevision.objects.filter(pk=old.pk).update(approved_by=u, approved_at=timezone.now());"
            "c = DocumentDistribution.objects.create(revision=old, user=u, copy_no='E2E-C1');"
            "new = DocumentRevision.objects.create(document=d, change_note='개정', body='본문2');"
            "DocumentRevision.objects.filter(pk=new.pk).update(approved_by=u, approved_at=timezone.now()); print(d.pk, c.pk)")
        ).stdout.decode().split()[-2:]
        try:
            page.goto(f'/app/r/qms/document/{dist_pk[0]}')
            page.get_by_text('다음 검토일').first.wait_for(timeout=5000)
            page.get_by_text('시행', exact=True).first.wait_for(timeout=5000)
            page.goto('/app/r/qms/documentdistribution')
            page.get_by_text('회수 필요').first.click()
            page.get_by_text('E2E-C1').first.wait_for(timeout=5000)
            ok, page_err = True, ''
        except Exception as e:
            ok, page_err = False, str(e)[:120]
        check('문서 체계 → 시행·다음 검토일, 옛 배포본 회수 필요', ok, page.url if ok else page_err)

        # 품질목표(H2): 목표(2건 이하) + 월 실적 5건 → 기록 화면 상태 「미달」, 월 실적 표
        obj_pk = manage('shell', '-c', (
            "from django.contrib.auth import get_user_model; from django.utils import timezone;"
            "from qms.models import ObjectiveResult, QualityObjective;"
            "t = timezone.localdate();"
            "o = QualityObjective.objects.create(year=t.year, title='E2E 클레임 줄이기', direction='LE', target=2, unit='건',"
            " plan='출하검사 강화', owner=get_user_model().objects.get(username='boss'), due_date=t);"
            "ObjectiveResult.objects.create(objective=o, month=t, actual=5, note='E2E 실적'); print(o.pk)")).stdout.decode().split()[-1]
        try:
            page.goto(f'/app/r/qms/qualityobjective/{obj_pk}')
            page.get_by_text('미달', exact=True).first.wait_for(timeout=5000)
            page.get_by_text('E2E 실적').first.wait_for(timeout=5000)
            ok, page_err = True, ''
        except Exception as e:
            ok, page_err = False, str(e)[:120]
        check('품질목표 기록 → 상태(미달)·월 실적 표', ok, page.url if ok else page_err)

        # 교육·역량(H3): 만료된 역량 평가 → 역량 매트릭스 칸 「만료」, 교육 기록 → 참석자 표
        tr_pk = manage('shell', '-c', (
            "import datetime; from django.contrib.auth import get_user_model; from django.utils import timezone;"
            "from core.models import Process; from qms.models import Competency, Training, TrainingAttendance;"
            "t = timezone.localdate(); boss = get_user_model().objects.get(username='boss');"
            "Competency.objects.create(employee=boss, skill='E2E 용접', level=3, assessed_on=t, assessor=boss,"
            " valid_until=t - datetime.timedelta(days=1));"
            "tr = Training.objects.create(title='E2E SPC 기초', held_on=t, hours=4, trainer='사내 강사');"
            "TrainingAttendance.objects.create(training=tr, employee=boss, score=95, note='E2E 참석'); print(tr.pk)")).stdout.decode().split()[-1]
        try:
            page.goto('/app/skills')
            page.get_by_text('E2E 용접').first.wait_for(timeout=5000)
            page.get_by_text('3 만료', exact=True).first.wait_for(timeout=5000)
            page.goto(f'/app/r/qms/training/{tr_pk}')
            page.get_by_text('E2E 참석').first.wait_for(timeout=5000)
            ok, page_err = True, ''
        except Exception as e:
            ok, page_err = False, str(e)[:120]
        check('역량 매트릭스 만료 칸 · 교육 기록 참석자 표', ok, page.url if ok else page_err)

        # 고객만족·OTD(H4): 납기 지난 출하 + 만족도 65점 → 고객 평가 표에 OTD 0 (1건)·만족도 65
        manage('shell', '-c', (
            "import datetime; from django.utils import timezone; from core.models import Item, Lot, Partner, Shipment;"
            "from qms.models import CustomerSatisfaction; t = timezone.localdate();"
            "p = Partner.objects.create(name='E2E OTD고객', is_customer=True);"
            "i = Item.objects.create(code='E2E-OTD', name='E2E 납기품', item_type='FIN');"
            "Shipment.objects.create(lot=Lot.objects.create(number='E2E-OTD-1', item=i), customer=p.name, partner=p, qty=5,"
            " due_date=t - datetime.timedelta(days=3), premium_freight=True);"
            "CustomerSatisfaction.objects.create(partner=p, surveyed_on=t, source='SURVEY', score=65)"))
        try:
            page.goto('/app/customers')
            row = page.locator('tr', has_text='E2E OTD고객')
            row.wait_for(timeout=5000)
            ok = '0 (1건)' in row.inner_text() and '65 ' in row.inner_text()
            page_err = '' if ok else row.inner_text()[:120]
        except Exception as e:
            ok, page_err = False, str(e)[:120]
        check('고객 평가: 납기 준수율·특별 운송·만족도 표', ok, page.url if ok else page_err)

        # 수주(I1): 납기 지난 미출하 줄 → 수주 「납기 지연」 탭 → 수주 기록에 상태 「접수」·품목 줄
        so_no = manage('shell', '-c', (
            "import datetime; from django.utils import timezone; from core.models import Item, Partner, SalesOrder, SalesOrderLine;"
            "t = timezone.localdate(); p = Partner.objects.create(name='E2E 수주고객', is_customer=True);"
            "i = Item.objects.create(code='E2E-SO', name='E2E 수주품', item_type='FIN');"
            "so = SalesOrder.objects.create(customer=p, customer_po_no='E2E-PO-1');"
            "SalesOrderLine.objects.create(order=so, item=i, qty=10, requested_on=t - datetime.timedelta(days=1)); print(so.number)")).stdout.decode().split()[-1]
        try:
            page.goto('/app/r/core/salesorder?tab=late')
            page.get_by_text(so_no).first.click(timeout=5000)
            page.get_by_text('접수', exact=True).first.wait_for(timeout=5000)
            page.get_by_text('E2E-SO').first.wait_for(timeout=5000)
            ok, page_err = True, ''
        except Exception as e:
            ok, page_err = False, str(e)[:120]
        check('수주: 납기 지연 탭 → 수주 기록 상태·품목 줄', ok, page.url if ok else page_err)

        # 발주·입고(I2): 입고 납기 지난 줄 + 일부 입고 LOT → 「입고 지연」 탭 → 발주 상태 「일부 입고」 → 발주 품목 기록의 입고 LOT
        po_no, pol_pk = manage('shell', '-c', (
            "import datetime; from django.utils import timezone; from core.models import Item, Lot, Partner, PurchaseOrder, PurchaseOrderLine;"
            "t = timezone.localdate(); p = Partner.objects.create(name='E2E 공급사', is_supplier=True);"
            "i = Item.objects.create(code='E2E-PO', name='E2E 구매품', item_type='RAW');"
            "po = PurchaseOrder.objects.create(supplier=p);"
            "ln = PurchaseOrderLine.objects.create(order=po, item=i, qty=10, due_on=t - datetime.timedelta(days=1));"
            "Lot.objects.create(number='E2E-POL-1', item=i, qty=4, po_line=ln); print(po.number, ln.pk)")).stdout.decode().split()[-2:]
        try:
            page.goto('/app/r/core/purchaseorder?tab=late')
            page.get_by_text(po_no).first.click(timeout=5000)
            page.get_by_text('일부 입고', exact=True).first.wait_for(timeout=5000)
            page.goto(f'/app/r/core/purchaseorderline/{pol_pk}')
            page.get_by_text('E2E-POL-1').first.wait_for(timeout=5000)
            ok, page_err = True, ''
        except Exception as e:
            ok, page_err = False, str(e)[:120]
        check('발주: 입고 지연 탭 → 발주 상태 → 발주 품목의 입고 LOT', ok, page.url if ok else page_err)

        # 비가동(J1): 진행 중 정지 → 「진행 중」 탭 → 설비 기록 아래 「비가동」 표
        eq_pk = manage('shell', '-c', (
            "from core.models import Downtime, Equipment; e = Equipment.objects.create(code='E2E-EQ-D', name='E2E 비가동 설비');"
            "Downtime.objects.create(equipment=e, reason='BREAKDOWN', note='E2E 정지'); print(e.pk)")).stdout.decode().split()[-1]
        try:
            page.goto('/app/r/core/downtime?tab=open')
            page.get_by_text('E2E-EQ-D').first.wait_for(timeout=5000)
            page.goto(f'/app/r/core/equipment/{eq_pk}')
            page.get_by_text('비가동', exact=True).first.wait_for(timeout=5000)
            page.get_by_text('고장', exact=True).first.wait_for(timeout=5000)
            ok, page_err = True, ''
        except Exception as e:
            ok, page_err = False, str(e)[:120]
        check('비가동: 진행 중 탭 → 설비 기록의 비가동 표', ok, page.url if ok else page_err)

        # 생산실적 확장(J2): 역량 평가가 없는 작업자의 실적 → 기록 위 경고 띠(저장은 됨)
        wr_pk = manage('shell', '-c', (
            "from django.contrib.auth.models import User; from core.models import Item, Process, RoutingStep, WorkOrder, WorkResult;"
            "i = Item.objects.create(code='E2E-WR-I', name='E2E 실적 품목', item_type=Item.FINISHED);"
            "p = Process.objects.create(code='E2E-WR-P', name='E2E 실적 공정'); s = RoutingStep.objects.create(item=i, seq=10, process=p);"
            "w = WorkOrder.objects.create(number='E2E-WR-WO', item=i, planned_qty=5); u = User.objects.create_user('e2e-wr-op');"
            "r = WorkResult.objects.create(work_order=w, step=s, input_qty=5, good_qty=3, defect_qty=2, operator=u, shift='DAY', rework_qty=1);"
            "from core.models import DefectEntry; DefectEntry.objects.create(work_result=r, defect_type='E2E치수', qty=1);"
            "print(r.pk)")).stdout.decode().split()[-1]
        try:
            page.goto(f'/app/r/core/workresult/{wr_pk}')
            page.get_by_text('역량 평가가 없습니다', exact=False).first.wait_for(timeout=5000)
            page.get_by_text('주간', exact=True).first.wait_for(timeout=5000)
            ok, page_err = True, ''
        except Exception as e:
            ok, page_err = False, str(e)[:120]
        check('생산실적: 근무조 표시 + 역량 미평가 작업자 경고 띠', ok, page.url if ok else page_err)

        # 불량 유형별 수량(J3): 실적 아래 불량 유형 표 + 나뉘지 않은 불량 수량 경고 띠
        try:
            page.get_by_text('E2E치수', exact=True).first.wait_for(timeout=5000)
            page.get_by_text('불량 유형으로 나뉘지 않았습니다', exact=False).first.wait_for(timeout=5000)
            ok, page_err = True, ''
        except Exception as e:
            ok, page_err = False, str(e)[:120]
        check('생산실적: 불량 유형 표 + 미분류 불량 경고 띠', ok, page.url if ok else page_err)

        # 설계변경(G): 승인된 ECO인데 시행 뒤 초품 합격 검사가 없음 → 경고 띠 + 승인 시점 BOM
        eco_pk = manage('shell', '-c', (
            "from django.contrib.auth.models import User; from django.utils import timezone; from core.models import Item, EngineeringChange;"
            "i = Item.objects.create(code='E2E-ECO-I', name='E2E 설계변경 품목', item_type=Item.FINISHED);"
            "e = EngineeringChange.objects.create(number='E2E-ECO-1', item=i, reason='E2E 사유', description='E2E 내용');"
            "e.approved_by = User.objects.filter(is_superuser=True).first(); e.approved_at = timezone.now(); e.save();"
            "print(e.pk)")).stdout.decode().split()[-1]
        try:
            page.goto(f'/app/r/core/engineeringchange/{eco_pk}')
            page.get_by_text('초품(FAI) 합격 검사가 없습니다', exact=False).first.wait_for(timeout=5000)
            page.get_by_text('(BOM 없음)', exact=False).first.wait_for(timeout=5000)
            ok, page_err = True, ''
        except Exception as e:
            ok, page_err = False, str(e)[:120]
        check('설계변경(ECO): 승인 후 초품 미확인 경고 띠 + 승인 시점 BOM', ok, page.url if ok else page_err)

        # FAI 양식 3 표 바로 입력: 측정 결과를 넣고 「결과 저장」 → 규격으로 자동 판정
        fai_pk = manage('shell', '-c', (
            "from decimal import Decimal; from core.models import Item, Lot, WorkOrder; from qms.models import FaiReport, FaiCharacteristic;"
            "i = Item.objects.create(code='E2E-FAI-I', name='E2E FAI 품목', item_type=Item.FINISHED);"
            "l = Lot.objects.create(number='E2E-FAI-L', item=i, work_order=WorkOrder.objects.create(number='E2E-FAI-WO', item=i, planned_qty=1));"
            "f = FaiReport.objects.create(item=i, lot=l, reason='NEW', kind='FULL');"
            "FaiCharacteristic.objects.create(fai=f, char_no=1, requirement='E2E 길이', lsl=Decimal('9.9'), usl=Decimal('10.1'));"
            "print(f.pk)")).stdout.decode().split()[-1]
        try:
            page.goto(f'/app/r/qms/faireport/{fai_pk}')
            page.locator('.child-table input.ant-input').first.fill('10.0')
            page.get_by_role('button', name='결과 저장 (1줄)').click()
            page.get_by_text('1줄을 저장했습니다', exact=False).first.wait_for(timeout=5000)
            saved = manage('shell', '-c', f"from qms.models import FaiCharacteristic as C; c = C.objects.get(fai_id={fai_pk}); print(c.result_value, c.ok)").stdout.decode().split()
            ok, page_err = saved[-2:] == ['10.0', 'True'], ' '.join(saved[-2:])
        except Exception as e:
            ok, page_err = False, str(e)[:120]
        check('FAI 양식 3: 표에서 측정 결과 입력 → 결과 저장 → 자동 합격', ok, page_err)

        # FMEA 조치(K1): 기한 지난 조치 → 지연 탭 목록 + 기록 화면 조치 전 AP
        fa_pk = manage('shell', '-c', (
            "import datetime; from django.contrib.auth.models import User; from django.utils import timezone; from core.models import Item, Process;"
            "from qms.models import ControlPlan, ControlPlanLine, FmeaAction;"
            "i = Item.objects.create(code='E2E-FMEA-I', name='E2E FMEA 품목', item_type=Item.FINISHED);"
            "l = ControlPlanLine.objects.create(plan=ControlPlan.objects.create(item=i), process=Process.objects.create(code='E2E-FMEA-P', name='E2E 프레스'), characteristic='E2E 두께',"
            " failure_mode='E2E 두께 미달', severity=9, occurrence=5, detection=6);"
            "a = FmeaAction.objects.create(line=l, action='E2E 금형 보정', owner=User.objects.filter(is_superuser=True).first(),"
            " due_date=timezone.localdate() - datetime.timedelta(days=1));"
            "print(a.pk)")).stdout.decode().split()[-1]
        try:
            page.goto('/app/r/qms/fmeaaction?tab=late')
            page.get_by_text('E2E 금형 보정', exact=False).first.wait_for(timeout=5000)
            page.goto(f'/app/r/qms/fmeaaction/{fa_pk}')
            page.get_by_text('조치 전 AP', exact=False).first.wait_for(timeout=5000)
            ok, page_err = True, ''
        except Exception as e:
            ok, page_err = False, str(e)[:120]
        check('FMEA 조치: 지연 탭 목록 + 조치 전 AP', ok, page.url if ok else page_err)

        # LPA(K2): 1층 감사(2일 전) → 기록 화면 질문별 결과
        lpa_pk = manage('shell', '-c', (
            "import datetime; from django.contrib.auth.models import User; from django.utils import timezone; from core.models import Process;"
            "from qms.models import AuditChecklist, AuditItem, LpaAudit;"
            "cl = AuditChecklist.objects.create(name='E2E LPA 점검표'); AuditItem.objects.create(checklist=cl, clause='1', requirement='E2E 작업표준 게시');"
            "a = LpaAudit.objects.create(layer=1, process=Process.objects.create(code='E2E-LPA-P', name='E2E 용접'), checklist=cl,"
            " auditor=User.objects.filter(is_superuser=True).first(), audited_on=timezone.localdate() - datetime.timedelta(days=2));"
            "print(a.pk)")).stdout.decode().split()[-1]
        try:
            page.goto(f'/app/r/qms/lpaaudit/{lpa_pk}')
            page.get_by_text('질문별 결과', exact=False).first.wait_for(timeout=5000)
            page.get_by_text('E2E 작업표준 게시', exact=False).first.wait_for(timeout=5000)
            ok, page_err = True, ''
        except Exception as e:
            ok, page_err = False, str(e)[:120]
        check('LPA: 감사 기록 질문별 결과', ok, page.url if ok else page_err)

        # 품질비용(K3): 특별 운송 비용 → 품질 KPI 화면 COPQ 표
        manage('shell', '-c', "from qms.models import QualityCost; QualityCost.objects.create(kind='FREIGHT', amount=123456, description='E2E 긴급 항공')")
        try:
            page.goto('/app/kpi')
            page.get_by_text('품질비용(COPQ)', exact=False).first.wait_for(timeout=5000)
            page.get_by_text('123,456', exact=False).first.wait_for(timeout=5000)
            ok, page_err = True, ''
        except Exception as e:
            ok, page_err = False, str(e)[:120]
        check('품질비용: KPI 화면 COPQ 표', ok, page.url if ok else page_err)

        # KPI 지표 고르기: 8D 봉쇄 기한 준수 칸을 더하고 기본으로 되돌린다
        try:
            page.get_by_role('button', name='지표 고르기').click()
            page.get_by_role('checkbox', name='8D 봉쇄 기한 준수', exact=False).click()  # 값은 서버 저장 뒤 바뀐다
            page.locator('.kpi-tile', has_text='8D 봉쇄 기한 준수').wait_for(timeout=5000)
            page.get_by_role('button', name='기본으로').click()
            page.locator('.kpi-tile', has_text='8D 봉쇄 기한 준수').wait_for(state='detached', timeout=5000)
            page.keyboard.press('Escape')
            ok, page_err = True, ''
        except Exception as e:
            ok, page_err = False, str(e)[:120]
        check('KPI: 지표 고르기·기본으로', ok, page.url if ok else page_err)

        # SCM 납기 준수: 납기 지난 미입고 발주 줄 → 공급자 평가 화면 납기 열
        manage('shell', '-c', "import datetime; from django.utils import timezone; from core.models import Item, Partner, PurchaseOrder, PurchaseOrderLine; "
               "i, _ = Item.objects.get_or_create(code='E2E-R', defaults={'name': 'E2E 원판', 'item_type': Item.RAW}); "
               "p = Partner.objects.create(name='E2E 납기공급', is_supplier=True); "
               "PurchaseOrderLine.objects.create(order=PurchaseOrder.objects.create(supplier=p), item=i, qty=5, due_on=timezone.localdate() - datetime.timedelta(days=1)); "
               "from qms.models import AuditFinding, InternalAudit; "
               "a = InternalAudit.objects.create(name='E2E 공급자 심사', kind='SUPPLIER', supplier=p, planned_date=timezone.localdate(), performed_at=timezone.localdate(), auditor='E2E'); "
               "AuditFinding.objects.create(audit=a, grade='MAJOR', description='E2E 지적')")
        try:
            page.goto('/app/suppliers')
            page.get_by_text('납기 준수(%)', exact=False).first.wait_for(timeout=5000)
            page.locator('tr', has_text='E2E 납기공급').filter(has_text='미조치 1').first.wait_for(timeout=5000)
            ok, page_err = True, ''
        except Exception as e:
            ok, page_err = False, str(e)[:120]
        check('SCM: 공급자 평가 납기 준수·공급자 심사 열', ok, page.url if ok else page_err)

        # 재고 현황(I3): 품목별 재고 표
        try:
            page.goto('/app/inventory')
            page.get_by_role('heading', name='재고 현황').wait_for(timeout=5000)
            page.get_by_text('재고 부족 LOT', exact=False).first.wait_for(timeout=5000)
            ok, page_err = True, ''
        except Exception as e:
            ok, page_err = False, str(e)[:120]
        check('ERP: 재고 현황', ok, page.url if ok else page_err)

        # 공정 현황: 진행 중 작업지시 품목의 공정 카드(없으면 빈 안내)
        try:
            page.goto('/app/process-monitor')
            page.get_by_role('heading', name='공정 현황').wait_for(timeout=5000)
            page.locator('section[data-item], .ant-empty').first.wait_for(timeout=5000)
            ok, page_err = True, f"품목 {page.locator('section[data-item]').count()}개"
            card = page.locator('[data-step]').first
            if card.count():  # 공정 카드를 누르면 오른쪽 창에 그 공정의 최근 실적이 보인다
                card.locator('.ant-card-head').click()
                page.locator('.ant-drawer').get_by_text('최근 실적', exact=True).wait_for(timeout=8000)
                page.keyboard.press('Escape')
                page_err += ' · 공정 상세 창 열림'
        except Exception as e:
            ok, page_err = False, str(e)[:120]
        check('MES: 공정 현황', ok, page_err)

        # 목록 열 설정: 수주 목록에서 창 열고 닫기(저장은 안 함)
        try:
            page.goto('/app/r/core/salesorder')
            page.get_by_role('button', name='열 설정').click(timeout=5000)
            page.get_by_role('dialog', name='열 설정').wait_for(timeout=5000)
            page.keyboard.press('Escape')
            ok, page_err = True, ''
        except Exception as e:
            ok, page_err = False, str(e)[:120]
        check('목록 열 설정 창', ok, page.url if ok else page_err)

        # 사용자·조직도(W5·P4): 새 부서(오른쪽 창) → 새 사용자 → 관리자 비밀번호 확인 → 조직도 상자에 나타남
        try:
            page.goto('/app/users')
            page.locator('.org-chart').wait_for(timeout=5000)
            page.get_by_role('button', name='부서 추가').click()
            page.get_by_label('부서 이름', exact=True).fill('E2E 검사팀')
            page.get_by_label('부서 코드', exact=True).fill('E2EQC')
            page.get_by_role('button', name='만들기').click()
            page.locator('.org-node', has_text='E2E 검사팀').wait_for(timeout=5000)
            page.keyboard.press('Escape')  # 오른쪽 창을 닫아야 위 단추를 누를 수 있다
            if os.environ.get('E2E_SHOTS'):
                page.locator('.ant-drawer-open').wait_for(state='detached', timeout=5000)
                page.screenshot(path=os.path.join(os.environ['E2E_SHOTS'], 'org-chart.png'), full_page=True)
            page.get_by_role('button', name='사용자 추가').click()
            page.get_by_label('아이디', exact=True).fill('e2e-kim')
            page.get_by_label('성', exact=True).fill('김')
            page.get_by_label('이름', exact=True).fill('검사')
            page.get_by_label('초기 비밀번호', exact=True).fill('Qms!2026long')
            page.get_by_label('역할', exact=True).click()  # 역할은 찾아 고르는 칸
            page.keyboard.type('검사원')
            page.locator('.ant-select-item-option', has_text='검사원').first.click()
            page.get_by_label('아이디', exact=True).click()  # 목록 닫기(Esc는 오른쪽 창까지 닫는다)
            page.get_by_role('button', name='만들기').click()
            page.locator('.ant-modal input[type=password]').fill('e2e-pass-123')
            page.get_by_role('button', name='서명').click()
            page.wait_for_url(re.compile(r'/app/users/\d+$'))
            page.locator('.org-chart', has_text='김검사').wait_for(timeout=5000)
            page.get_by_text('계정 생성 (역할: 검사원)').wait_for(timeout=5000)
            # 조직도에서 사람을 끌어 부서 상자에 놓으면 그 부서로 옮겨진다
            page.goto('/app/users')
            page.locator('.org-chart').wait_for(timeout=5000)
            box = page.locator('.org-node', has_text='E2E 검사팀')
            assert box.locator('.org-person', has_text='김검사').count() == 0
            # 마우스로 끌기: Chromium은 놓을 곳 위에서 한 번 더 움직여야 dragover가 난다
            page.locator('.org-person', has_text='김검사').hover()
            page.mouse.down()
            box.locator('.org-dept').hover()
            box.locator('.org-dept').hover(position={'x': 12, 'y': 8})
            page.mouse.up()
            try:
                box.locator('.org-person', has_text='김검사').wait_for(timeout=5000)
            except Exception:
                raise AssertionError('끌어 옮기기 실패: ' + ' '.join(page.locator('.ant-message').all_inner_texts()))
            ok, page_err = True, ''
        except Exception as e:
            ok, page_err = False, str(e)[:120]
        if os.environ.get('E2E_SHOTS'):
            page.screenshot(path=os.path.join(os.environ['E2E_SHOTS'], 'users.png'), full_page=True)
        check('사용자·조직도: 새 부서·새 사용자 만들기(관리자 비밀번호 확인) → 조직도·변경 기록 → 끌어서 부서 옮기기', ok, page.url if ok else page_err)

        # P2: 출하 기록 → 출하 여정·검사 근거·투입 LOT과 「출하성적서」 주 버튼
        manage('shell', '-c', (
            "from core.models import Item, Lot, Shipment;"
            "i=Item.objects.create(code='E2E-SH', name='E2E 출하품', item_type='FIN');"
            "print(Shipment.objects.create(lot=Lot.objects.create(number='E2E-SH-1', item=i), customer='E2E고객', qty=3).pk)"))
        try:
            page.goto('/app/r/core/shipment')
            page.locator('.ant-table-tbody tr', has_text='E2E-SH-1').click()
            page.wait_for_url('**/app/r/core/shipment/*')
            page.get_by_role('heading', name='출하 여정').wait_for(timeout=5000)
            page.locator('.flow-box', has_text='출하검사').get_by_text('없음').wait_for(timeout=5000)
            page.get_by_role('button', name='출하성적서').click()
            page.wait_for_url('**/app/r/core/shipment/*/print')
            page.get_by_text('검사 근거').first.wait_for(timeout=5000)
            ok, page_err = True, ''
        except Exception as e:
            ok, page_err = False, str(e)[:120]
        check('출하 기록: 출하 여정(빠진 출하검사 「없음」) → 출하성적서 양식지', ok, page.url if ok else page_err)

        # 업무 흐름은 홈 묶음에서 연다(영업·생산·품질 공통)
        try:
            page.goto('/app/overview')
            page.locator('.ant-menu-item', has_text='업무 흐름').first.click()
            page.wait_for_url('**/app/flow', timeout=5000)
            page.locator('.flow-product, .ant-empty').first.wait_for(timeout=5000)
            if page.locator('.flow-product').count():  # 완제품을 누르면 수주 흐름·부품 상세가 펼쳐진다
                page.locator('.flow-product-head').first.click()
                page.locator('.flow-product-body').first.wait_for(timeout=5000)
            ok, why = True, page.url
        except Exception as e:
            ok, why = False, str(e)[:120]
        check('홈 → 업무 흐름', ok, why)

        # 세션이 끊기면 API를 부르는 화면이 로그인으로 보내야 한다 (client.ts 의 403 처리)
        page.context.clear_cookies()
        page.goto('/app/overview')
        try:
            page.wait_for_url('**/app/login?next=*')
        except Exception:
            pass
        check('세션 끊김 → 로그인 화면으로 이동', page.url.endswith('/app/login?next=%2Fapp%2Foverview'), page.url)
        browser.close()
finally:
    server.terminate()

print(f'\n{sum(results)}/{len(results)} 통과')
sys.exit(0 if results and all(results) else 1)
