#!/usr/bin/env python3
"""해볼락 재고 PWA 로컬 검증 (실서비스 `/api` 모드) — 로컬 HTTP 서버 + 모의 /api + Playwright.

- 토큰 게이트 없음 · /api(me·listItems·listLog·createItem·updateItem·stockIn·stockOut·adjustStock·archiveItem) 연동
- 재고(내부값 `자산` — 화면 라벨만 `재고`) / 비회계 / 유형자산(수기 감가상각누계액·장부가액) 구분 · 품목 0종 빈 상태 UX
- 입고 · 판매 · 위탁 · 위탁 정산 · 실사 · 품목 수정 · 보관 · 이력 · 월말 4숫자(CSV)
- 접근 권한 없음(FORBIDDEN) · 네트워크 오류 · 320px / 1280px 레이아웃
"""
import json, os, re, sys, threading, functools
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from playwright.sync_api import sync_playwright

ROOT = '/workspace/haebollag-stock'
sys.path.insert(0, os.path.join(ROOT, 'test'))
from mock_stock_api import MockStockApi, TODAY

PORT = 8199
BASE = f'http://127.0.0.1:{PORT}'
PREVIEW = os.path.join(ROOT, 'preview')
os.makedirs(PREVIEW, exist_ok=True)


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def serve():
    h = functools.partial(Quiet, directory=ROOT)
    srv = ThreadingHTTPServer(('127.0.0.1', PORT), h)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


class T:
    def __init__(self):
        self.p = 0
        self.f = 0
        self.fails = []

    def ok(self, cond, msg):
        if cond:
            self.p += 1
        else:
            self.f += 1
            self.fails.append(msg)
            print('  FAIL:', msg)


t = T()


def make_route(mock, state):
    def handler(route):
        req = route.request
        if state.get('abort'):
            route.abort()
            return
        try:
            body = json.loads(req.post_data or '{}')
        except Exception:
            body = {}
        status, obj = mock.handle(body)
        route.fulfill(status=status, headers={'content-type': 'application/json; charset=utf-8'},
                      body=json.dumps(obj, ensure_ascii=False))
    return handler


def wait_loaded(page):
    page.wait_for_function(
        "() => document.querySelector('#app .main') && !document.querySelector('#app .main.loading')", timeout=10000)


def toast_text(page):
    return page.inner_text('#toast')


def card_text(page, name):
    return page.evaluate("""(name) => {
        const cards = [...document.querySelectorAll('.card.item')];
        const c = cards.find(x => x.querySelector('h3') && x.querySelector('h3').textContent === name);
        return c ? c.innerText.replace(/\\n/g, ' | ') : null;
    }""", name)


def click_act(page, act, **sel):
    extra = ''.join(f'[{k.replace("_", "-")}="{v}"]' for k, v in sel.items())
    page.click(f'[data-act="{act}"]{extra}')


def submit_and_wait(page, act):
    page.click(f'[data-act="{act}"]')
    page.wait_for_function("() => document.getElementById('sheetRoot').innerHTML === ''", timeout=10000)
    wait_loaded(page)


def last_req(mock, action):
    for a, p in reversed(mock.requests):
        if a == action:
            return p
    return None


srv = serve()

# ── 정적 파일 검사 ────────────────────────────────────────────
html_src = open(os.path.join(ROOT, 'index.html'), encoding='utf-8').read()
sw_src = open(os.path.join(ROOT, 'sw.js'), encoding='utf-8').read()
headers_src = open(os.path.join(ROOT, '_headers'), encoding='utf-8').read()
worker_src = open(os.path.join(ROOT, '_worker.js'), encoding='utf-8').read()
proxy_src = open(os.path.join(ROOT, 'cloudflare', 'proxy-function.js'), encoding='utf-8').read()
routes_src = open(os.path.join(ROOT, '_routes.json'), encoding='utf-8').read()

print('== [0] 정적 파일 · 워커 보존 ==')
t.ok('monday' not in html_src.lower(), 'index.html: monday 잔재 0')
t.ok('API 토큰을 입력' not in html_src and 'tokenUrl' not in html_src and 'gateToken' not in html_src, 'index.html: 토큰 게이트 코드 제거')
t.ok("fetch(API_URL" in html_src or "fetch(API_URL," in html_src, 'index.html: /api fetch 사용')
t.ok('api.monday.com' not in sw_src and "haebollag-stock-v11" in sw_src and "haebollag-stock-v10" not in sw_src and "haebollag-stock-v9" not in sw_src and "haebollag-stock-v8" not in sw_src and "haebollag-stock-v7" not in sw_src, 'sw.js: 캐시 v11 · monday 제거')
t.ok("/api" in sw_src and "url.pathname === '/api'" in sw_src, 'sw.js: /api 캐시 제외')
t.ok("connect-src 'self'" in headers_src and 'monday' not in headers_src, "_headers: CSP connect-src 'self'")
t.ok(worker_src.startswith(proxy_src), '_worker.js: cloudflare/proxy-function.js 소스 그대로 포함')
t.ok('onRequestPost' in worker_src and 'onRequestGet' in worker_src and 'export default' in worker_src, '_worker.js: Advanced Mode 진입점 포함')
t.ok('env.ASSETS.fetch' in worker_src and "/api" in worker_src, '_worker.js: /api 외 요청은 ASSETS 로')
t.ok(json.loads(routes_src) == {'version': 1, 'include': ['/api', '/api/*'], 'exclude': []}, '_routes.json: /api · /api/* 만 Worker')
wf = open(os.path.join(ROOT, '.github/workflows/deploy-cloudflare-pages.yml'), encoding='utf-8').read()
t.ok("-name '*.js'" in wf and "-name '*.json'" in wf and 'dist/index.html' in wf and 'dist/_headers' in wf and '! -name \'staticwebapp.config.json\'' in wf,
     'workflow: 루트 *.js·*.json 복사(_worker.js·_routes.json 포함) · index.html·_headers 필수 확인 · 배포 전 내부 파일 차단')
# 회계구분 라벨: 내부 값·시트 호환 '자산' 유지, 화면 라벨만 '재고'
t.ok("var ACCT_LABELS = { '자산': '재고' };" in html_src and 'function acctLabel(t){ return ACCT_LABELS[t] || t; }' in html_src, 'index.html: ACCT_LABELS 자산→재고 표시 매핑')
t.ok("ACCT_FILTERS = ['전체','자산','비회계','유형자산']" in html_src and "accountingTypes: ['자산','비회계','유형자산']" in html_src, 'index.html: 필터·설정 내부 값은 자산 그대로 (API·시트 호환)')
t.ok('회계구분 자산' not in html_src and '회계구분 재고' in html_src, 'index.html: 안내문 회계구분 자산 → 재고')
t.ok('회계구분 재고만' in html_src and '회계구분 자산만' not in html_src, 'index.html: 월말 안내 회계구분 재고만')
t.ok('유형자산' in html_src and "'유형자산'" in html_src, 'index.html: 유형자산 용어 보존')
t.ok("var UNIT_PRESETS = ['개','박스','세트','장','롤','g'];" in html_src and 'id="addUnitChips"' in html_src and 'id="editUnitChips"' in html_src, 'index.html: 단위 원터치 칩 상수·추가/수정 시트 칩 컨테이너')
# 수량 오류 정정(로스 제외) · 단위 빈칸 시작
t.ok('id="qtyCorrBox"' in html_src and '수량 오류 정정 (로스 제외)' in html_src and 'data-act="submitCorrect"' in html_src, 'index.html: 품목 수정 시트에 「수량 오류 정정 (로스 제외)」 접이식 영역 · 저장 버튼')
t.ok("api('adjustStock', { itemId: itco.id, mode: 'set', remaining: newQty, reason: reasonC" in html_src, 'index.html: 정정 저장은 adjustStock mode=set(사유 필수) 호출')
t.ok("id=\"addUnit\" type=\"text\" autocomplete=\"off\" value=\"\" placeholder=\"직접 입력 또는 아래 칩 선택\"" in html_src and "unitChipsHtml('pickAddUnit', '')" in html_src, 'index.html: 품목 추가 단위 입력칸 빈칸 시작 · placeholder · 선택 칩 없음')
t.ok("readVal('addUnit') || (state.settings.defaultUnits" not in html_src and "uEl.value = nextUnit" not in html_src, 'index.html: 추가 폼 단위 자동 대입(기본값·카테고리 변경) 제거')
t.ok("if(!anUnit){ toast('단위를 선택하거나 입력해 주세요')" in html_src, 'index.html: 단위 빈칸 저장 시 친절한 안내')
gas_src = open('/workspace/haebollag-stock-sheets/gas/Code.gs', encoding='utf-8').read()
t.ok("var unit = trimStr_(payload.unit, 10); if (!unit) throw apiErr_('VALIDATION', '단위를 선택하거나 입력해 주세요.');" in gas_src, 'Code.gs: createItem 단위 빈칸 → VALIDATION (기본값 자동 대입 없음 · 프런트와 일치)')
# 보관함 보기·복원 · 보관 품목 중복 이름 제외 (2026-12-30)
t.ok('id="archiveBtn"' in html_src and 'data-act="toggleArchive"' in html_src and 'id="archivePanel"' in html_src and 'data-act="submitRestore"' in html_src and '복원 (목록으로 꺼내기)' in html_src, 'index.html: 상단 알약 보관함 버튼 · 보관함 패널 · 복원 버튼')
t.ok("api('listItems', { includeArchived: true })" in html_src and "it.status !== 'archived'" in html_src and "it.status === 'archived'" in html_src, 'index.html: listItems includeArchived 로 받아 활성/보관 분리 (홈 목록·합계에 섞지 않음)')
t.ok("api('restoreItem', { itemId: itrs.id })" in html_src and "window.confirm('‘' + itrs.name" in html_src, 'index.html: 복원 confirm → restoreItem 호출')
t.ok("'입고','판매','위탁','행사','증정','파손','실사','조정','품목생성','품목수정','보관','복원']" in html_src and '.t-복원{' in html_src, 'index.html: 이력 HIST_TYPES·배지 스타일(라이트/다크)에 복원 추가')
t.ok("state.items = allItems.filter(function(it){ return it.status !== 'archived'; });" in html_src and "state.archivedItems = allItems.filter(function(it){ return it.status === 'archived'; });" in html_src, 'index.html: 보관 품목은 state.archivedItems 로 분리')
# 카테고리 5종 · 카테고리 필터 · 플로팅 추가 버튼(FAB) (2026-12-31)
t.ok("categories: ['완제품','원자재','사무','행사','기타']" in html_src and "value: '완제품,원자재,사무,행사,기타'" in gas_src, 'index.html·Code.gs 기본 카테고리 5종 (완제품·원자재·사무·행사·기타)')
t.ok('class="cat-chips"' in html_src and 'data-act="switchCat"' in html_src and "aria-label=\"카테고리 필터\"" in html_src, 'index.html: 홈 카테고리 필터 칩 줄(cat-chips · switchCat)')
t.ok('function filterCategories()' in html_src and 'function activeCatFilter()' in html_src, 'index.html: 카테고리 필터는 설정 + 기존 품목 카테고리 값(호환)을 함께 보여줌')
t.ok('catChipsHtml(\'pickEditCat\', currentEdit.category, true)' in html_src and "if(ec !== currentEdit.category && state.settings.categories.indexOf(ec) < 0) return;" in html_src, 'index.html: 품목 수정은 예전 카테고리 값도 현재 선택으로 유지·호환')
t.ok("if (category !== item.category && s.categories.indexOf(category) < 0) throw apiErr_('VALIDATION'" in gas_src, 'Code.gs: updateItem 은 현재 카테고리 값을 그대로 두면 목록 밖 예전 값도 허용')
t.ok('id="fabAdd"' in html_src and 'class="fab"' in html_src and "function fabHtml()" in html_src, 'index.html: 플로팅 품목 추가 버튼(FAB · fabAdd)')
t.ok('.fab{position:fixed' in html_src and 'bottom:calc(70px + env(safe-area-inset-bottom, 0px))' in html_src and 'body.no-scroll .fab{display:none}' in html_src, 'index.html: FAB 고정 위치 · 홈바 safe-area 여백 · 시트 열림 시 숨김')
t.ok('padding:14px 14px calc(156px + env(safe-area-inset-bottom, 0px))' in html_src, 'index.html: 하단 목록이 FAB 에 가리지 않도록 main 하단 padding 확보')
t.ok('function planRestoreItem_' in gas_src and "case 'restoreItem': return handleRestoreItem_(payload, ctx);" in gas_src and "if (lower_(it.status) === 'archived') continue;" in gas_src and "'보관', '복원']" in gas_src and "var APP_VERSION = '0.6-2026-12-31';" in gas_src, 'Code.gs: restoreItem · 보관 품목 중복 이름 제외 · 복원 세부유형 · 버전 0.6')
# 0 정정+보관 · 중복 이름 충돌 안내 (2026-12-31)
t.ok('function nameKey_(v)' in gas_src and 'function dupNameErr_(name, it, code)' in gas_src and "{ conflict: { id: it.id, name: it.name, totalQty: t, unit: it.unit, status: it.status || 'active' } }" in gas_src and "if (err && err.apiCode) return fail_(err.apiCode, err.message, err.details);" in gas_src, 'Code.gs: 중복 이름 오류에 충돌 품목(id·name·totalQty·unit·status) details 포함 · 응답 error.details 전달')
t.ok('var zeroOut = !!(payload && payload.zeroOut === true);' in gas_src and 'var zeroOutLogs = null;' in gas_src and "detailType: '조정'" in gas_src and 'res.zeroOutLogs' in gas_src and 'logsToWrite.forEach' in gas_src, 'Code.gs: archiveItem zeroOut — 0 정정(조정) 로그 + 보관 로그를 한 트랜잭션으로 기록')
t.ok('function nameKey(s){' in html_src and 'function dupConflictHtml(c){' in html_src and 'function conflictFromErr(err, name){' in html_src and 'function showInlineDup(boxId, c){' in html_src, 'index.html: nameKey·중복 충돌 인라인 안내 헬퍼')
t.ok('품목 보관 (0으로 정정 후 숨김)' in html_src and '현재 재고 ' + "' + fmt(tqA) + ita.unit + '" + '를 0으로 정정(로스 제외)하고 보관함으로 이동합니다. 기록은 남고, 같은 이름으로 다시 등록할 수 있어요.' in html_src, 'index.html: 재고 있는 품목도 수정 시트에서 0 정정 후 보관 · 확인창 문구')
t.ok("api('archiveItem', { itemId: ita.id, zeroOut: true, reason: '품목 보관 정리 (0 정정 · 로스 제외)', zeroMemo: '보관 정리 — 재고 0 정정 (로스 제외)' })" in html_src, 'index.html: 재고 있는 품목 보관은 archiveItem zeroOut:true 한 번으로 호출')
t.ok('id="addDupBox"' in html_src and 'id="editDupBox"' in html_src and 'id="archiveDupBox"' in html_src and '>수정 열기</button>' in html_src, 'index.html: 품목 추가·수정·복원(보관함) 모두 중복 안내 + 「수정 열기」 버튼')
t.ok("err.details || null" in html_src and 'function ApiError(code, message, details)' in html_src, 'index.html: ApiError 가 서버 error.details 를 보존')

# 재고 출력 — 홈 🖨️ 출력 버튼 · 출력 선택 시트 · A4 인쇄/PDF · 현재 재고 목록 CSV (2026-12-31)
t.ok('id="exportBtn"' in html_src and 'data-act="openExport"' in html_src and '🖨️ 출력' in html_src and "class=\"addrow-actions\"" in html_src,
     'index.html: 홈 상단 .addrow 안 🖨️ 출력 버튼(openExport) · 보관함/+ 품목 추가와 한 줄')
t.ok('function openExportSheet()' in html_src and 'id="exportSheet"' in html_src and 'data-act="printStock"' in html_src and 'data-act="downloadStockCsv"' in html_src and '재고 현황표 인쇄 / PDF' in html_src and '현재 재고 목록 CSV' in html_src,
     'index.html: 출력 선택 시트(openExportSheet) — 재고 현황표 인쇄 / PDF · 현재 재고 목록 CSV 두 버튼')
t.ok('stockOutBox' not in html_src and 'stock-out' not in html_src and "data-act=\"downloadCsv\">전체 CSV 다운로드</button>" in html_src,
     'index.html: 월말 정산 탭에는 중복 출력 블록 없음 · 기존 4숫자 복사 + 전체 CSV 다운로드만 유지')
t.ok('id="printArea"' in html_src and '@media print{' in html_src and '@page{size:A4 landscape; margin:12mm}' in html_src and 'body>*:not(#printArea){display:none !important}' in html_src and 'thead{display:table-header-group}' in html_src and 'break-inside:avoid' in html_src,
     'index.html: #printArea + @media print(A4 가로 · 앱 UI 숨김 · thead 반복 · 행 잘림 방지)')
t.ok('function buildPrintHtml()' in html_src and 'function buildStockCsv(items)' in html_src and 'function downloadStockCsv()' in html_src and "'\\uFEFF' + lines.join('\\r\\n')" in html_src and "'해볼락_현재재고_' + (state.today || todayStr()) + '.csv'" in html_src,
     'index.html: 인쇄 DOM(buildPrintHtml) · 현재 재고 CSV(UTF-8 BOM · 해볼락_현재재고_YYYY-MM-DD.csv)')
t.ok("window.addEventListener('beforeprint', function(){ populatePrintArea(); })" in html_src and "if(act === 'printStock'){ closeSheet(); printStockView(); return; }" in html_src and "if(act === 'downloadStockCsv'){ closeSheet(); downloadStockCsv(); return; }" in html_src,
     'index.html: 인쇄 직전 DOM 갱신(beforeprint) · 출력 선택 후 시트 닫고 실행')

with sync_playwright() as pw:
    browser = pw.chromium.launch(headless=True)
    console_errors, page_errors = [], []

    mock = MockStockApi(email='himiki@haebollag.com', today=TODAY)
    rstate = {'abort': False}
    ctx = browser.new_context(viewport={'width': 390, 'height': 844}, color_scheme='light')
    ctx.grant_permissions(['clipboard-read', 'clipboard-write'], origin=BASE)
    page = ctx.new_page()
    page.on('console', lambda m: console_errors.append(m.text) if m.type == 'error' else None)
    page.on('pageerror', lambda e: page_errors.append(str(e)))
    page.on('dialog', lambda d: d.accept())
    page.route('**/api', make_route(mock, rstate))

    # ── S1. 첫 로드 · 품목 0종 빈 상태 ─────────────────────────
    print('== [1] 첫 로드 · 품목 0종 빈 상태 ==')
    page.goto(BASE + '/', wait_until='domcontentloaded')
    wait_loaded(page)
    body = page.inner_text('body')
    t.ok(mock.calls[:3] == ['me', 'listItems', 'listLog'], '첫 로드 호출 순서 me → listItems → listLog ' + str(mock.calls[:3]))
    t.ok('아직 등록된 품목이 없어요' in body, '품목 0종: 빈 상태 문구')
    t.ok('첫 품목 등록하기' in body, '품목 0종: CTA 버튼 문구')
    t.ok(page.locator('#emptyAll').count() == 1, '품목 0종: #emptyAll 표시')
    t.ok('API 토큰' not in body and 'monday' not in body.lower(), '토큰 게이트 문구·monday 없음')
    t.ok(page.locator('.gate-card').count() == 0, '게이트 카드 없음')
    t.ok(page.locator('.topbar .back').count() == 1 and page.get_attribute('.topbar .back', 'href') == 'https://work.haebollag.com', '헤더 ‹ 업무 포털 복귀 버튼')
    t.ok(page.inner_text('#heroInventory').strip() == '₩0', '히어로 재고자산 ₩0')
    t.ok(page.inner_text('#heroFixedBook').strip() == '₩0', '히어로 유형자산 장부가액 ₩0')
    chips = page.locator('.acct-chips .chip').all_inner_texts()
    t.ok([x.split()[0] for x in chips] == ['전체', '재고', '비회계', '유형자산'], '회계구분 필터 칩 4개 라벨: 전체/재고/비회계/유형자산 ' + str(chips))
    t.ok(page.locator('.acct-chips .chip[data-act="switchAcct"][data-acct="자산"]').inner_text().startswith('재고'), '재고 칩의 내부 data-acct 는 자산 유지')
    t.ok(page.locator('.acct-chips .chip', has_text=re.compile(r'^자산\b')).count() == 0, '필터 탭에 단독 자산 라벨 없음')
    t.ok('회계구분 재고' in page.inner_text('.hero-l'), '히어로 라벨 회계구분 재고: ' + page.inner_text('.hero-l'))
    t.ok(all(c.strip().endswith('0') for c in chips), '빈 장부: 칩 카운트 모두 0 ' + str(chips))
    page.screenshot(path=os.path.join(PREVIEW, 'local_01_empty_390x844.png'))

    # 설정 시트 (토큰 UI 없음 · 내 계정 표시)
    page.click('[data-act="openSettings"]')
    st = page.inner_text('.sheet')
    t.ok('내 계정' in st and '백승열' in st and 'himiki@haebollag.com' in st, '설정: 내 계정 표시 (백승열 · himiki@)')
    t.ok('토큰 입력' not in st and '보드 ID' not in st and 'monday' not in st.lower(), '설정: 토큰·보드 ID UI 없음')
    t.ok('정상 연결 · 품목 0종 (보관 0종)' in st.replace('\n', ' '), '설정: 연결 상태 문구')
    t.ok('모드 PROD' in st, '설정: 모드 PROD 표시')
    page.click('.sheet [data-act="closeSheet"]')

    # ── S2. 품목 추가 — 재고(내부값 자산 · 완제품) ────────────
    print('== [2] 품목 추가 — 재고(내부값 자산 · 완제품) ==')
    click_act(page, 'openAddItem')
    sheet = page.inner_text('.sheet')
    t.ok('회계구분' in sheet and '카테고리' in sheet, '추가 시트: 회계구분·카테고리 칩')
    accts = page.locator('.sheet .chip[data-act="pickAddAcct"]').all_inner_texts()
    t.ok([a.strip() for a in accts] == ['재고', '비회계', '유형자산'], '추가 시트 회계구분 칩 라벨 재고/비회계/유형자산 ' + str(accts))
    t.ok(page.locator('.sheet .chip[data-act="pickAddAcct"][data-acct="자산"]').inner_text().strip() == '재고', '추가 시트: 재고 칩 내부값 자산 유지')
    t.ok(page.locator('.sheet .chip[data-act="pickAddAcct"].on').inner_text().strip() == '재고', '추가 시트: 기본 선택 라벨 재고')
    # 단위 빈칸 시작 (기본값 '개' 자동 충전 없음)
    t.ok(page.input_value('#addUnit') == '', '추가 폼 단위 기본값 빈칸 시작: ' + repr(page.input_value('#addUnit')))
    t.ok(page.get_attribute('#addUnit', 'placeholder') == '직접 입력 또는 아래 칩 선택', '단위 placeholder 직접 입력 또는 아래 칩 선택')
    t.ok(page.locator('#addUnitChips .chip.on').count() == 0, '추가 폼 처음 열기: 선택된 단위 칩 없음')
    t.ok('단위 미입력' in page.inner_text('#addPrev'), '단위 빈칸 미리보기 단위 미입력: ' + page.inner_text('#addPrev').replace('\n', ' '))
    page.wait_for_timeout(400)
    page.screenshot(path=os.path.join(PREVIEW, 'local_10_add_item_empty_unit_390x844.png'))
    # 카테고리를 바꿔도 단위를 자동으로 채우지 않는다 (빈칸은 빈칸 그대로)
    page.click('.sheet .chip[data-act="pickAddCat"][data-cat="원자재"]')
    t.ok(page.input_value('#addUnit') == '' and page.locator('#addUnitChips .chip.on').count() == 0, '카테고리 원자재로 변경 → 단위 빈칸 유지 (롤 자동 안 채움)')
    page.click('.sheet .chip[data-act="pickAddCat"][data-cat="완제품"]')
    t.ok(page.input_value('#addUnit') == '', '카테고리 완제품 복귀 → 단위 빈칸 유지')
    # 단위 빈칸 저장 차단 (프런트 검증)
    page.fill('#addName', '단위 빈칸 테스트')
    calls_before = len(mock.requests)
    page.click('[data-act="submitAddItem"]')
    t.ok('단위를 선택하거나 입력해 주세요' in toast_text(page), '단위 빈칸 저장 → 친절한 안내 토스트')
    t.ok(len(mock.requests) == calls_before and page.locator('#sheetRoot .sheet').count() == 1, '단위 빈칸 저장: createItem 전송 없음 · 시트 유지')
    # 단위 원터치 선택 칩
    uchips = [a.strip() for a in page.locator('#addUnitChips .chip').all_inner_texts()]
    t.ok(uchips == ['개', '박스', '세트', '장', '롤', 'g'], '단위 원터치 칩 목록 개/박스/세트/장/롤/g ' + str(uchips))
    t.ok(page.locator('#addUnitChips').evaluate("(el) => el.previousElementSibling.contains(document.getElementById('addUnit'))"), '단위 칩은 단위 입력칸 바로 아래')
    page.click('#addUnitChips .chip[data-unit="박스"]')
    t.ok(page.input_value('#addUnit') == '박스', '단위 칩 박스 탭 → 입력칸 박스')
    t.ok(page.locator('#addUnitChips .chip.on').all_inner_texts() == ['박스'], '단위 칩: 박스만 선택 표시')
    t.ok('단위 박스' in page.inner_text('#addPrev'), '단위 칩 탭 → 미리보기 단위 갱신: ' + page.inner_text('#addPrev').replace('\n', ' '))
    page.click('.sheet .chip[data-act="pickAddCat"][data-cat="원자재"]')
    t.ok(page.input_value('#addUnit') == '박스' and page.locator('#addUnitChips .chip.on').all_inner_texts() == ['박스'], '카테고리 변경해도 사용자가 고른 단위 박스 유지')
    page.click('.sheet .chip[data-act="pickAddCat"][data-cat="완제품"]')
    t.ok(page.input_value('#addUnit') == '박스' and page.input_value('#addMin') == '5', '완제품 복귀: 단위 박스 유지 · 부족 기준 기본 5')
    page.fill('#addUnit', '권')
    t.ok(page.locator('#addUnitChips .chip.on').count() == 0, '단위 직접 입력 권 → 선택 칩 없음')
    t.ok('단위 권' in page.inner_text('#addPrev'), '단위 직접 입력 권 → 미리보기 반영')
    page.fill('#addUnit', '개')
    t.ok(page.locator('#addUnitChips .chip.on').all_inner_texts() == ['개'], '단위 직접 입력 개 → 개 칩 선택 표시')
    page.screenshot(path=os.path.join(PREVIEW, 'local_08_add_item_units_390x844.png'))
    # 단위 칩 한 줄(또는 두 줄) 배치 · 가로 넘침 0
    ubox = page.evaluate('''() => { const b = document.getElementById('addUnitChips'); const cs = [...b.querySelectorAll('.chip')]; const tops = [...new Set(cs.map(c => Math.round(c.getBoundingClientRect().top)))]; return {rows: tops.length, overflow: b.scrollWidth - b.clientWidth, minH: Math.min(...cs.map(c => Math.round(c.getBoundingClientRect().height)))}; }''')
    t.ok(ubox['rows'] <= 2 and ubox['overflow'] <= 0, '390px 단위 칩 1~2줄 · 가로 넘침 0 ' + str(ubox))
    t.ok(ubox['minH'] >= 32, '단위 칩 터치 높이 ≥ 32px ' + str(ubox))
    t.ok(page.input_value('#addUnit') == '개' and page.input_value('#addMin') == '5', '완제품 기본 단위 개 · 부족 기준 5')
    page.fill('#addName', '뾱뾱이 탐험대')
    page.fill('#addQty', '10')
    page.fill('#addPrice', '1000')
    page.fill('#addBase', '1200')
    page.fill('#addLoc', '사무국 2층 A선반')
    page.fill('#addNote', '테스트 메모')
    prev = page.inner_text('#addPrev')
    t.ok(prev.strip().startswith('재고 · 완제품'), '추가 미리보기 회계구분 라벨 재고: ' + prev.replace('\n', ' '))
    t.ok('초기' in prev and '₩1,000' in prev and '기준원가' in prev, '추가 미리보기 문구 ' + prev.replace('\n', ' '))
    submit_and_wait(page, 'submitAddItem')
    req = last_req(mock, 'createItem')
    t.ok(req is not None and req.get('name') == '뾱뾱이 탐험대' and req.get('accountingType') == '자산' and req.get('category') == '완제품'
         and req.get('unit') == '개' and req.get('minStock') == 5 and req.get('qty') == 10 and req.get('avg') == 1000
         and req.get('baseCost') == 1200 and req.get('location') == '사무국 2층 A선반' and req.get('note') == '테스트 메모', 'createItem payload ' + str(req))
    c1 = card_text(page, '뾱뾱이 탐험대')
    t.ok(c1 is not None, '재고(내부값 자산) 카드 표시')
    t.ok('사무실 | 10' in c1 and '위탁 | 0' in c1 and '총 | 10 개' in c1, '카드 수량 사무실 10 · 위탁 0 · 총 10 개: ' + str(c1)[:160])
    t.ok('평균 매입단가 ₩1,000' in c1 and '재고금액 ₩12,000' in c1, '카드 평균단가 ₩1,000 · 재고금액(기준원가 1200×10) ₩12,000')
    t.ok('기준원가 ₩1,200 적용' in c1 and '완제품' in c1 and '📍 사무국 2층 A선반' in c1, '카드 기준원가·카테고리·보관위치')
    t.ok(page.inner_text('#heroInventory').strip() == '₩12,000', '히어로 재고자산 ₩12,000')
    t.ok('부족 품목 없음' in page.inner_text('.hero'), '부족 품목 없음 (10 > 5)')

    # ── S3. 품목 추가 — 비회계(원자재) ────────────────────────
    print('== [3] 품목 추가 — 비회계 ==')
    click_act(page, 'openAddItem')
    page.click('.sheet .chip[data-act="pickAddAcct"][data-acct="비회계"]')
    page.click('.sheet .chip[data-act="pickAddCat"][data-cat="원자재"]')
    t.ok(page.input_value('#addUnit') == '' and page.input_value('#addMin') == '2', '원자재로 바꿔도 단위는 빈칸 유지 · 부족 기준만 2')
    page.click('#addUnitChips .chip[data-unit="롤"]')
    t.ok(page.input_value('#addUnit') == '롤', '단위 칩 롤 선택 → 입력칸 롤')
    page.fill('#addName', '지원사업 잔여 굿즈')
    page.fill('#addQty', '2')
    page.fill('#addPrice', '0')
    page.fill('#addNote', '비회계(기초이월)')
    prev = page.inner_text('#addPrev')
    t.ok('비회계' in prev and '집계에서 제외' in prev, '비회계 미리보기 문구')
    submit_and_wait(page, 'submitAddItem')
    req = last_req(mock, 'createItem')
    t.ok(req.get('accountingType') == '비회계' and req.get('category') == '원자재' and req.get('unit') == '롤' and req.get('minStock') == 2, '비회계 createItem payload ' + str(req))
    c2 = card_text(page, '지원사업 잔여 굿즈')
    t.ok(c2 is not None and '비회계' in c2 and '재고금액 ₩0 (비회계 · 집계 제외)' in c2, '비회계 카드: 재고금액 0원 · 집계 제외')
    t.ok('부족 · 기준 2' in c2, '비회계 카드: 부족 배지 (총 2 ≤ 기준 2)')
    t.ok(page.inner_text('#heroInventory').strip() == '₩12,000', '비회계는 재고자산 합계에서 제외 (₩12,000 유지)')
    chips = [c.split()[0] + ':' + c.split()[1] if len(c.split()) > 1 else c for c in page.locator('.acct-chips .chip').all_inner_texts()]
    t.ok(any(x.startswith('전체') and '2' in x for x in chips) and any(x.startswith('재고') and '1' in x for x in chips) and any(x.startswith('비회계') and '1' in x for x in chips), '칩 카운트 전체 2 / 재고 1 / 비회계 1 ' + str(chips))

    # ── S4. 품목 추가 — 유형자산(감가상각) ────────────────────
    print('== [4] 품목 추가 — 유형자산(감가상각) ==')
    click_act(page, 'openAddItem')
    t.ok(not page.locator('#addAssetWrap').is_visible(), '재고 선택 시 유형자산 입력칸 숨김')
    page.click('.sheet .chip[data-act="pickAddAcct"][data-acct="유형자산"]')
    t.ok(page.locator('#addAssetWrap').is_visible(), '유형자산 선택 시 감가상각 입력칸 표시')
    t.ok(page.input_value('#addMin') == '0', '유형자산: 부족 기준 0 자동')
    page.fill('#addName', '사무실 모니터')
    page.fill('#addQty', '1')
    page.fill('#addUnit', '대')
    t.ok(page.locator('#addUnitChips .chip.on').count() == 0 and '단위 대' in page.inner_text('#addPrev'), '유형자산 품목: 단위 직접 입력 대 → 칩 없음 · 미리보기 반영')
    page.fill('#addAcqDate', '2026-03-15')
    page.fill('#addAcqCost', '350000')
    page.fill('#addLife', '5년')
    page.fill('#addAccum', '120000')
    ap = page.inner_text('#addAssetPrev')
    t.ok('₩230,000' in ap, '장부가액 미리보기 ₩230,000 = 350,000 − 120,000: ' + ap.replace('\n', ' '))
    t.ok('₩52,500' in ap and '정액법 참고값' in ap, '정액법 참고값 9개월 ₩52,500: ' + ap.replace('\n', ' '))
    submit_and_wait(page, 'submitAddItem')
    req = last_req(mock, 'createItem')
    t.ok(req.get('accountingType') == '유형자산' and req.get('acquiredDate') == '2026-03-15' and req.get('acquisitionCost') == 350000
         and req.get('usefulLife') == '5년' and req.get('accumDepr') == 120000 and req.get('minStock') == 0 and req.get('unit') == '대', '유형자산 createItem payload ' + str(req))
    c3 = card_text(page, '사무실 모니터')
    t.ok(c3 is not None and '유형자산' in c3, '유형자산 카드 표시')
    t.ok('취득일 2026-03-15' in c3 and '내용연수 5년' in c3, '카드 취득일·내용연수: ' + str(c3)[:200])
    t.ok('취득가액 ₩350,000' in c3 and '감가상각누계액 ₩120,000' in c3, '카드 취득가액·감가상각누계액')
    t.ok('장부가액 ₩230,000' in c3 and '정액법 참고값 ₩52,500' in c3, '카드 장부가액 ₩230,000 · 정액법 참고값 ₩52,500')
    t.ok(page.inner_text('#heroFixedBook').strip() == '₩230,000', '히어로 유형자산 장부가액 ₩230,000')
    t.ok(page.inner_text('#heroInventory').strip() == '₩12,000', '재고자산에는 유형자산 미포함 (₩12,000)')

    # 회계구분 필터 (화면에 보이는 라벨 '재고' 클릭 → 내부값 '자산' 필터)
    for f, label, expect in [('유형자산', '유형자산', '사무실 모니터'), ('비회계', '비회계', '지원사업 잔여 굿즈'), ('자산', '재고', '뾱뾱이 탐험대'), ('전체', '전체', None)]:
        page.click(f'.acct-chips .chip[data-act="switchAcct"][data-acct="{f}"]')
        t.ok(page.locator(f'.acct-chips .chip[data-act="switchAcct"][data-acct="{f}"]').inner_text().split()[0] == label, f'필터 탭 라벨 {label}')
        names = page.locator('.card.item h3').all_inner_texts()
        if expect:
            t.ok(names == [expect], f'필터 {label} → {expect} 1개 ' + str(names))
        else:
            t.ok(sorted(names) == sorted(['뾱뾱이 탐험대', '지원사업 잔여 굿즈', '사무실 모니터']), '필터 전체 → 3개 ' + str(names))
    page.screenshot(path=os.path.join(PREVIEW, 'local_02_home_types_390x844.png'))

    # ── S5. 입고 ─────────────────────────────────────────────
    print('== [5] 입고 (stockIn) ==')
    page.click('.card.item[data-item="IT-0001"] [data-act="openReceive"]')
    page.fill('#fQty', '5')
    page.fill('#fPrice', '1600')
    page.fill('#fVendor', '호성동 로컬푸드')
    pv = page.inner_text('#prev')
    t.ok('₩1,200' in pv and '15개' in pv, '입고 미리보기: 평균 ₩1,200 · 15개 ' + pv.replace('\n', ' '))
    submit_and_wait(page, 'submitReceive')
    req = last_req(mock, 'stockIn')
    t.ok(req == {'itemId': 'IT-0001', 'qty': 5, 'unitPrice': 1600, 'vendor': '호성동 로컬푸드', 'memo': '', 'date': TODAY}, 'stockIn payload ' + str(req))
    c1 = card_text(page, '뾱뾱이 탐험대')
    t.ok('사무실 | 15' in c1 and '평균 매입단가 ₩1,200' in c1, '입고 후 사무실 15 · 평균 ₩1,200')
    t.ok('재고금액 ₩18,000' in c1, '입고 후 재고금액 (15×1200 기준원가) ₩18,000')
    t.ok(page.inner_text('#heroInventory').strip() == '₩18,000', '히어로 ₩18,000')

    # ── S6. 출고 — 판매 ───────────────────────────────────────
    print('== [6] 출고 — 판매 ==')
    page.click('.card.item[data-item="IT-0001"] [data-act="openOut"]')
    page.fill('#fQty', '3')
    page.fill('#fPrice', '3000')
    page.fill('#fMemo', '수업 판매')
    pv = page.inner_text('#prev')
    t.ok('₩5,400' in pv and '₩1,200' in pv, '판매 미리보기: 마진 ₩5,400 · 단가 ₩1,200 ' + pv.replace('\n', ' '))
    submit_and_wait(page, 'submitOut')
    req = last_req(mock, 'stockOut')
    t.ok(req.get('type') == '판매' and req.get('qty') == 3 and req.get('price') == 3000 and req.get('memo') == '수업 판매' and req.get('itemId') == 'IT-0001', 'stockOut 판매 payload ' + str(req))
    c1 = card_text(page, '뾱뾱이 탐험대')
    t.ok('사무실 | 12' in c1 and '재고금액 ₩14,400' in c1, '판매 후 사무실 12 · 재고금액 ₩14,400')

    # 초과 출고 차단 (클라이언트 + 서버 CONFLICT 문구)
    page.click('.card.item[data-item="IT-0001"] [data-act="openOut"]')
    page.fill('#fQty', '99')
    t.ok('많이 출고할 수 없어요' in page.inner_text('#prev'), '초과 출고 미리보기 경고')
    page.click('[data-act="submitOut"]')
    t.ok('많이 출고할 수 없어요' in toast_text(page), '초과 출고 토스트 차단')
    t.ok(page.locator('#sheetRoot .sheet').count() == 1, '초과 출고: 시트 유지 (전송 안 함)')
    page.click('.sheet [data-act="closeSheet"]')

    # ── S7. 출고 — 위탁 · 위탁 정산 ───────────────────────────
    print('== [7] 출고 — 위탁 · 위탁 정산 ==')
    page.click('.card.item[data-item="IT-0001"] [data-act="openOut"]')
    page.click('.sheet .chip[data-act="pickType"][data-type="위탁"]')
    t.ok(not page.locator('#priceField').is_visible(), '위탁 선택 시 판매가 칸 숨김')
    page.fill('#fQty', '4')
    pv = page.inner_text('#prev')
    t.ok('위탁 | 4' in pv.replace('\n', ' ').replace(' | ', ' | ') or ('위탁' in pv and '4' in pv and '유지' in pv), '위탁 미리보기: 총 재고 유지 ' + pv.replace('\n', ' '))
    submit_and_wait(page, 'submitOut')
    req = last_req(mock, 'stockOut')
    t.ok(req.get('type') == '위탁' and req.get('qty') == 4 and 'price' not in req, 'stockOut 위탁 payload (price 없음) ' + str(req))
    c1 = card_text(page, '뾱뾱이 탐험대')
    t.ok('사무실 | 8' in c1 and '위탁 | 4' in c1 and '총 | 12 개' in c1, '위탁 후 사무실 8 · 위탁 4 · 총 12')
    t.ok(page.locator('.acct-chips .chip[data-act="switchAcct"][data-acct="전체"]').get_attribute('aria-selected') == 'true', '위탁 후 필터 전체 유지')

    click_act(page, 'switchView', data_view='consign')
    cs = page.inner_text('.main')
    t.ok('위탁 정산' in cs and '뾱뾱이 탐험대' in cs and '위탁 4개' in cs, '위탁 탭: 위탁 4개 카드')
    page.click('[data-act="openSettle"]')
    page.fill('#fRemain', '1')
    page.fill('#fPrice', '2500')
    pv = page.inner_text('#prev')
    t.ok('₩3,600' in pv and '₩3,900' in pv and '3개' in pv, '위탁 정산 미리보기: 판매 3 · 매출원가 ₩3,600 · 마진 ₩3,900 ' + pv.replace('\n', ' '))
    submit_and_wait(page, 'submitSettle')
    req = last_req(mock, 'adjustStock')
    t.ok(req.get('mode') == 'consignSettle' and req.get('remaining') == 1 and req.get('price') == 2500 and req.get('itemId') == 'IT-0001', 'adjustStock consignSettle payload ' + str(req))
    t.ok('위탁 1개' in page.inner_text('.main'), '정산 후 위탁 1개 유지')
    click_act(page, 'switchView', data_view='home')
    c1 = card_text(page, '뾱뾱이 탐험대')
    t.ok('사무실 | 8' in c1 and '위탁 | 1' in c1 and '총 | 9 개' in c1, '정산 후 사무실 8 · 위탁 1 · 총 9')

    # ── S8. 실사 ─────────────────────────────────────────────
    print('== [8] 실사 (adjustStock count) ==')
    page.click('.card.item[data-item="IT-0001"] [data-act="openCount"]')
    page.fill('#fRemain', '7')
    page.fill('#fMemo', '실패 인쇄')
    pv = page.inner_text('#prev')
    t.ok('−1개' in pv.replace(' ', '') or '−1' in pv, '실사 미리보기 감소 −1')
    submit_and_wait(page, 'submitCount')
    req = last_req(mock, 'adjustStock')
    t.ok(req.get('mode') == 'count' and req.get('remaining') == 7 and req.get('memo') == '실패 인쇄', 'adjustStock count payload ' + str(req))
    c1 = card_text(page, '뾱뾱이 탐험대')
    t.ok('사무실 | 7' in c1 and '총 | 8 개' in c1, '실사 후 사무실 7 · 총 8')

    # ── S9. 품목 수정 (updateItem) ────────────────────────────
    print('== [9] 품목 수정 (updateItem) ==')
    page.click('.card.item[data-item="IT-0001"] [data-act="openEdit"]')
    ed = page.inner_text('.sheet')
    t.ok('품목 수정' in ed and '변경 저장' in ed, '수정 시트 열림')
    eaccts = [a.strip() for a in page.locator('.sheet .chip[data-act="pickEditAcct"]').all_inner_texts()]
    t.ok(eaccts == ['재고', '비회계', '유형자산'], '수정 시트 회계구분 칩 라벨 재고/비회계/유형자산 ' + str(eaccts))
    t.ok(page.locator('.sheet .chip[data-act="pickEditAcct"].on').inner_text().strip() == '재고', '수정 시트: 현재 회계구분 라벨 재고 표시 (내부값 자산)')
    t.ok(page.locator('.sheet .chip[data-act="pickEditAcct"][data-acct="자산"]').count() == 1, '수정 시트: 재고 칩 내부값 자산 유지')
    euchips = [a.strip() for a in page.locator('#editUnitChips .chip').all_inner_texts()]
    t.ok(euchips == ['개', '박스', '세트', '장', '롤', 'g'], '수정 시트 단위 원터치 칩 목록 ' + str(euchips))
    t.ok(page.locator('#editUnitChips .chip.on').all_inner_texts() == ['개'], '수정 시트 단위 칩: 현재 단위 개 선택 표시')
    page.click('#editUnitChips .chip[data-unit="세트"]')
    t.ok(page.input_value('#eUnit') == '세트' and page.locator('#editUnitChips .chip.on').all_inner_texts() == ['세트'], '수정 시트 단위 칩 세트 탭 → 입력칸·선택 표시 세트')
    page.fill('#eUnit', '대')
    t.ok(page.locator('#editUnitChips .chip.on').count() == 0, '수정 시트 단위 직접 입력 대 → 선택 칩 없음')
    page.click('#editUnitChips .chip[data-unit="개"]')
    t.ok(page.input_value('#eUnit') == '개' and page.locator('#editUnitChips .chip.on').all_inner_texts() == ['개'], '수정 시트 단위 칩 개 탭 → 원래 단위 복귀')
    t.ok(page.locator('[data-act="submitArchive"]').count() == 1 and '품목 보관 (0으로 정정 후 숨김)' in page.inner_text('[data-act="submitArchive"]'), '재고 남은 품목: 수정 시트에 「품목 보관 (0으로 정정 후 숨김)」 버튼 표시')
    t.ok('지금 재고 8개' in page.inner_text('#archiveNote') and '0으로 정정(로스 제외)' in page.inner_text('#archiveNote') and '같은 이름으로 다시 등록할 수 있어요' in page.inner_text('#archiveNote'), '재고 남은 품목: 보관 안내 문구 (0 정정·로스 제외·재등록)')
    t.ok('수량·평균단가는 입고·출고·실사·수량 오류 정정으로만' in ed, '수정 시트 안내 문구')
    t.ok(page.locator('#qtyCorrBox').count() == 1 and not page.locator('#qtyCorrBox').evaluate('(el) => el.open'), '수정 시트: 「수량 오류 정정 (로스 제외)」 접이식 영역 (기본 접힘)')
    t.ok('수량 오류 정정 (로스 제외)' in page.inner_text('#qtyCorrBox summary'), '수정 시트: 정정 영역 제목 문구')
    page.fill('#eBase', '1500')
    page.fill('#eLoc', 'B선반')
    submit_and_wait(page, 'submitEdit')
    req = last_req(mock, 'updateItem')
    t.ok(req.get('id') == 'IT-0001' and req.get('baseCost') == 1500 and req.get('location') == 'B선반' and req.get('accountingType') == '자산'
         and req.get('minStock') == 5 and req.get('acquiredDate') == '' and req.get('acquisitionCost') == 0 and req.get('accumDepr') == 0, 'updateItem payload ' + str(req))
    c1 = card_text(page, '뾱뾱이 탐험대')
    t.ok('기준원가 ₩1,500 적용' in c1 and '재고금액 ₩12,000' in c1 and '📍 B선반' in c1, '수정 후 기준원가 ₩1,500 · 재고금액 ₩12,000 · 위치 B선반')

    # 바뀐 내용 없음 → 서버 VALIDATION 문구 토스트
    page.click('.card.item[data-item="IT-0001"] [data-act="openEdit"]')
    page.click('[data-act="submitEdit"]')
    page.wait_for_function("() => document.getElementById('toast').textContent.indexOf('바뀐 내용이 없어요') !== -1", timeout=5000)
    t.ok('바뀐 내용이 없어요' in toast_text(page), 'updateItem 변경 없음 → 서버 오류 문구 토스트')
    page.wait_for_function("() => !document.querySelector('[data-act=\"submitEdit\"]').disabled", timeout=5000)
    page.click('.sheet [data-act="closeSheet"]')

    # 유형자산 감가상각누계액 수정
    page.click('.card.item[data-item="IT-0003"] [data-act="openEdit"]')
    t.ok(page.locator('#editAssetWrap').is_visible(), '유형자산 수정: 감가상각 입력칸 표시')
    t.ok(page.input_value('#editAcqCost') == '350000' and page.input_value('#editAccum') == '120000' and page.input_value('#editLife') == '5년' and page.input_value('#editAcqDate') == '2026-03-15', '유형자산 수정: 기존 값 채워짐')
    page.fill('#editAccum', '200000')
    t.ok('₩150,000' in page.inner_text('#editAssetPrev'), '유형자산 수정: 장부가액 미리보기 ₩150,000')
    submit_and_wait(page, 'submitEdit')
    req = last_req(mock, 'updateItem')
    t.ok(req.get('id') == 'IT-0003' and req.get('accumDepr') == 200000 and req.get('accountingType') == '유형자산' and req.get('acquisitionCost') == 350000, '유형자산 updateItem payload ' + str(req))
    c3 = card_text(page, '사무실 모니터')
    t.ok('감가상각누계액 ₩200,000' in c3 and '장부가액 ₩150,000' in c3, '유형자산 수정 후 장부가액 ₩150,000')
    t.ok(page.inner_text('#heroFixedBook').strip() == '₩150,000', '히어로 유형자산 장부가액 ₩150,000')

    # 유형자산 → 비회계 전환 시 입력칸 숨김 (저장 안 함)
    page.click('.card.item[data-item="IT-0003"] [data-act="openEdit"]')
    page.click('.sheet .chip[data-act="pickEditAcct"][data-acct="비회계"]')
    t.ok(not page.locator('#editAssetWrap').is_visible(), '수정: 비회계로 바꾸면 감가상각 칸 숨김')
    page.click('.sheet [data-act="closeSheet"]')

    # ── S10. 이력 ─────────────────────────────────────────────
    print('== [10] 이력 (listLog) ==')
    click_act(page, 'switchView', data_view='history')
    ht = page.inner_text('.main')
    t.ok('입출고 이력' in ht, '이력 탭')
    rows = page.locator('.hrow').all_inner_texts()
    t.ok(len(rows) >= 10, '이력 행 개수 ≥ 10 ' + str(len(rows)))
    t.ok(any('+5' in r and '입고' in r and '거래처: 호성동 로컬푸드' in r and '백승열' in r for r in rows), '입고 행: +5 · 거래처 · 작업자 백승열')
    t.ok(any('−3' in r and '판매' in r and '판매가 ₩3,000' in r and '마진 ₩5,400' in r and '수업 판매' in r for r in rows), '판매 행: −3 · 판매가 · 마진 · 메모')
    t.ok(any('−4' in r and '위탁 +4' in r and '위탁' in r for r in rows), '위탁 출고 행: −4 · 위탁 +4')
    t.ok(any('위탁 −3' in r and '위탁 정산' in r and '마진 ₩3,900' in r for r in rows), '위탁 정산 행: 위탁 −3 · 위탁 정산 · 마진')
    t.ok(any('−1' in r and '실사' in r and '실패 인쇄' in r for r in rows), '실사 행: −1 · 실패 인쇄')
    t.ok(any('품목수정' in r and '기준원가' in r for r in rows), '품목수정 행: 기준원가 변경 요약')
    # 유형 필터
    page.select_option('#histFilter', '판매')
    rows2 = page.locator('.hrow').all_inner_texts()
    t.ok(len(rows2) == 2 and all('판매' in r for r in rows2), '이력 필터 판매 → 2건 ' + str(len(rows2)))
    page.select_option('#histFilter', '전체')
    t.ok(len(page.locator('.hrow').all_inner_texts()) == len(rows), '이력 필터 전체 복귀')

    # ── S11. 월말 정산 4숫자 + CSV ────────────────────────────
    print('== [11] 월말 정산 4숫자 · CSV ==')
    click_act(page, 'switchView', data_view='monthly')
    page.fill('#periodStart', '2026-12-01')
    page.dispatch_event('#periodStart', 'change')
    page.fill('#periodEnd', TODAY)
    page.dispatch_event('#periodEnd', 'change')
    mc = page.locator('.mcard').all_inner_texts()
    mt = ' | '.join(x.replace('\n', ' ') for x in mc)
    t.ok('매입액 ₩18,000' in mt, '매입액 ₩18,000 (입고 8,000 + 초기등록 10,000): ' + mt)
    t.ok('매출원가 ₩7,200' in mt, '매출원가 ₩7,200 (판매 3,600 + 위탁정산 3,600)')
    t.ok('기말재고 ₩12,000' in mt, '기말재고 ₩12,000 (자산만 · 기준원가 1,500×총 8)')
    t.ok('로스 ₩1,200' in mt, '로스 ₩1,200 (실사 −1 × 1,200)')
    defs = page.inner_text('.defs')
    t.ok('기말재고 = 지금 재고(사무실 + 위탁) × 기준원가(없으면 평균 매입단가) — 회계구분 재고만' in defs.replace('\n', ' '), '월말 안내: 회계구분 재고만: ' + defs.replace('\n', ' ')[:200])
    t.ok('유형자산 장부가액(참고) = ₩150,000' in defs and '취득가액 ₩350,000' in defs and '감가상각누계액 ₩200,000' in defs, '유형자산 장부가액 참고 줄 ' + defs.replace('\n', ' ')[:200])
    t.ok('매출 ₩16,500' in defs, '매출 ₩16,500 (9,000 + 7,500)')
    # 엑셀용 4숫자 복사
    page.click('[data-act="copy4"]')
    page.wait_for_function("() => document.getElementById('toast').classList.contains('show')", timeout=5000)
    clip = page.evaluate("() => navigator.clipboard.readText()")
    t.ok(clip.split('\n')[0] == '매입액\t18000' and '매출원가\t7200' in clip and '기말재고\t12000' in clip and '로스\t1200' in clip, '4숫자 TSV 클립보드 ' + repr(clip))
    # CSV 다운로드
    with page.expect_download() as dl:
        page.click('[data-act="downloadCsv"]')
    d = dl.value
    csv_path = os.path.join('/workspace/tmp', 'stock_test_export.csv')
    d.save_as(csv_path)
    raw = open(csv_path, 'rb').read()
    txt = raw.decode('utf-8-sig')
    lines = [l for l in txt.splitlines() if l.strip()]
    t.ok(raw.startswith(b'\xef\xbb\xbf'), 'CSV: UTF-8 BOM')
    t.ok(lines[0] == '날짜,유형,품목명,품목 ID,수량,매입단가 스냅샷,판매가,마진,거래처·메모,담당자', 'CSV 헤더 유지: ' + lines[0])
    t.ok(any('뾱뾱이 탐험대' in l and 'IT-0001' in l and '백승열' in l for l in lines[1:]), 'CSV 품목 행 포함')
    t.ok(d.suggested_filename.startswith('해볼락_재고_이력_2026-12-01_2026-12-29'), 'CSV 파일명 ' + d.suggested_filename)

    # ── S12. 설정 · 설치 안내 ─────────────────────────────────
    print('== [12] 설정 · 설치 안내 ==')
    page.click('[data-act="openSettings"]')
    st = page.inner_text('.sheet')
    t.ok('정상 연결 · 품목 3종 (보관 0종)' in st.replace('\n', ' '), '설정: 품목 3종 · 이력 ' + st.replace('\n', ' ')[:120])
    t.ok('관리자' in st and '백승열' in st, '설정: 관리자 표시')
    page.click('#btnInstall')
    t.ok(page.locator('#installGuide').is_visible(), '앱으로 설치 → 안내 시트 표시')
    t.ok('홈 화면에 추가' in page.inner_text('#installGuide'), '설치 안내 제목')
    page.click('#installGuide .ig-ok')
    t.ok(not page.locator('#installGuide').is_visible(), '설치 안내 닫기')
    page.screenshot(path=os.path.join(PREVIEW, 'local_03_settings_mobile.png'))
    page.click('.sheet [data-act="closeSheet"]')

    # ── S13. 보관 (archiveItem) ───────────────────────────────
    print('== [13] 보관 (archiveItem) ==')
    click_act(page, 'switchView', data_view='home')
    click_act(page, 'openAddItem')
    page.fill('#addName', '보관 테스트 품목')
    page.fill('#addQty', '0')
    page.click('#addUnitChips .chip[data-unit="개"]')
    submit_and_wait(page, 'submitAddItem')
    t.ok(card_text(page, '보관 테스트 품목') is not None, '초기 수량 0 품목 등록')
    page.click('.card.item[data-item="IT-0004"] [data-act="openEdit"]')
    t.ok(page.locator('[data-act="submitArchive"]').count() == 1, '재고 0 품목: 보관 버튼 표시')
    page.click('[data-act="submitArchive"]')
    page.wait_for_function("() => document.getElementById('sheetRoot').innerHTML === ''", timeout=10000)
    wait_loaded(page)
    req = last_req(mock, 'archiveItem')
    t.ok(req is not None and req.get('itemId') == 'IT-0004', 'archiveItem payload ' + str(req))
    t.ok(card_text(page, '보관 테스트 품목') is None, '보관 후 홈 목록에서 사라짐')
    t.ok('품목 3종' in page.inner_text('.hero-sub'), '보관 후 active 3종 ' + page.inner_text('.hero-sub'))
    page.screenshot(path=os.path.join(PREVIEW, 'local_04_home_390x844.png'))

    # 좁은 화면·넓은 화면 레이아웃
    page.set_viewport_size({'width': 320, 'height': 640})
    page.wait_for_timeout(150)
    sw_, iw_ = page.evaluate('() => [document.documentElement.scrollWidth, window.innerWidth]')
    t.ok(sw_ <= iw_, f'320px: 가로 넘침 0 ({sw_} <= {iw_})')
    page.screenshot(path=os.path.join(PREVIEW, 'local_05_home_320x640.png'))
    page.set_viewport_size({'width': 1280, 'height': 800})
    page.wait_for_timeout(150)
    sw_, iw_ = page.evaluate('() => [document.documentElement.scrollWidth, window.innerWidth]')
    t.ok(sw_ <= iw_, f'1280px: 가로 넘침 0 ({sw_} <= {iw_})')
    page.screenshot(path=os.path.join(PREVIEW, 'local_06_home_1280x800.png'))
    t.ok(len(console_errors) == 0 and len(page_errors) == 0, '콘솔/페이지 오류 0 ' + str(console_errors[:3]) + str(page_errors[:3]))
    ctx.close()

    # ── S14. 접근 권한 없음 (FORBIDDEN) ───────────────────────
    print('== [14] 접근 권한 없음 (FORBIDDEN) ==')
    mock2 = MockStockApi(email='outsider@haebollag.com', today=TODAY)
    ctx2 = browser.new_context(viewport={'width': 390, 'height': 844})
    p2 = ctx2.new_page()
    errs2 = []
    p2.on('pageerror', lambda e: errs2.append(str(e)))
    p2.route('**/api', make_route(mock2, {'abort': False}))
    p2.goto(BASE + '/', wait_until='domcontentloaded')
    p2.wait_for_selector('.gate-card', timeout=8000)
    gtxt = p2.inner_text('.gate-card')
    t.ok('접근 권한이 없어요' in gtxt and 'outsider@haebollag.com' in gtxt, 'FORBIDDEN: 권한 없음 카드 + 계정 메시지')
    t.ok('승인된 팀원만' in gtxt and 'Cloudflare Access' in gtxt, 'FORBIDDEN: 안내 문구')
    t.ok('API 토큰' not in gtxt and p2.locator('.tabbar').count() == 0, 'FORBIDDEN: 앱 UI·토큰 입력 없음')
    t.ok(p2.locator('.gate a.back').count() == 1, 'FORBIDDEN: ‹ 업무 포털 버튼')
    t.ok(len(errs2) == 0, 'FORBIDDEN: 페이지 오류 0')
    p2.screenshot(path=os.path.join(PREVIEW, 'local_07_forbidden_390x844.png'))
    ctx2.close()

    # ── S15. 네트워크 오류 → 다시 시도 ────────────────────────
    print('== [15] 네트워크 오류 → 다시 시도 ==')
    mock3 = MockStockApi(email='admin@haebollag.com', today=TODAY)
    rstate3 = {'abort': True}
    ctx3 = browser.new_context(viewport={'width': 390, 'height': 844})
    p3 = ctx3.new_page()
    p3.route('**/api', make_route(mock3, rstate3))
    p3.goto(BASE + '/', wait_until='domcontentloaded')
    p3.wait_for_selector('#loadError', timeout=8000)
    et = p3.inner_text('#loadError')
    t.ok('서버에 연결하지 못했어요' in et and '다시 시도' in et, '네트워크 오류: 오류 상자 + 다시 시도')
    rstate3['abort'] = False
    p3.click('#loadError [data-act="reload"]')
    wait_loaded(p3)
    t.ok(p3.locator('#emptyAll').count() == 1, '다시 시도 후 정상 로드 (빈 상태)')
    t.ok(mock3.calls[:3] == ['me', 'listItems', 'listLog'], '다시 시도: me → listItems → listLog 재호출 ' + str(mock3.calls[:3]))
    ctx3.close()

    # ── S16. '재고' 라벨 빈 필터 안내 · 유형자산 카드 라벨 보존 ──
    print("== [16] '재고' 빈 필터 안내 · 유형자산 카드 라벨 ==")
    mock4 = MockStockApi(email='himiki@haebollag.com', today=TODAY)
    rstate4 = {'abort': False}
    st4, _ = mock4.handle({'action': 'createItem', 'payload': {'name': '기초이월 물품', 'category': '완제품', 'unit': '개', 'qty': 1, 'avg': 0, 'accountingType': '비회계'}})
    st4b, _ = mock4.handle({'action': 'createItem', 'payload': {'name': '사무실 의자', 'category': '완제품', 'unit': '개', 'qty': 1, 'avg': 0, 'accountingType': '유형자산', 'acquiredDate': '2026-01-10', 'acquisitionCost': 100000, 'usefulLife': '5년', 'accumDepr': 20000}})
    t.ok(st4 == 200 and st4b == 200, 'S16 모의 품목 생성 (비회계·유형자산)')
    ctx4 = browser.new_context(viewport={'width': 390, 'height': 844})
    p4 = ctx4.new_page()
    p4.route('**/api', make_route(mock4, rstate4))
    p4.goto(BASE + '/', wait_until='domcontentloaded')
    wait_loaded(p4)
    p4.click('.acct-chips .chip[data-act="switchAcct"][data-acct="자산"]')
    emp = p4.inner_text('#emptyFilter')
    t.ok(emp.strip() == '‘재고’ 회계구분의 품목이 없어요.', '재고 필터 빈 안내 문구 재고 라벨: ' + emp)
    p4.click('.acct-chips .chip[data-act="switchAcct"][data-acct="비회계"]')
    t.ok(p4.locator('.card.item h3').all_inner_texts() == ['기초이월 물품'], '비회계 필터 동작 유지')
    p4.click('.acct-chips .chip[data-act="switchAcct"][data-acct="유형자산"]')
    c4 = card_text(p4, '사무실 의자')
    t.ok(c4 is not None and '유형자산' in c4, '유형자산 카드 배지 라벨 보존: ' + str(c4)[:120])
    t.ok('유형자산' in p4.inner_text('.hero-fa') or '유형자산 장부가액' in p4.inner_text('.hero'), '히어로 유형자산 장부가액 라벨 보존')
    ctx4.close()

    # ── S17. 수량 오류 정정 (로스 제외) · 0 정정 후 보관 ──────────
    print('== [17] 수량 오류 정정 (로스 제외) ==')
    mock5 = MockStockApi(email='himiki@haebollag.com', today=TODAY)
    st5, _ = mock5.handle({'action': 'createItem', 'payload': {'name': '초기수량 오입력 품목', 'category': '완제품', 'unit': '개', 'qty': 456, 'avg': 1000, 'accountingType': '자산'}})
    t.ok(st5 == 200, 'S17 모의 품목 생성 (초기 수량 456)')
    ctx5 = browser.new_context(viewport={'width': 390, 'height': 844}, color_scheme='light')
    p5 = ctx5.new_page()
    errs5, cerrs5 = [], []
    p5.on('pageerror', lambda e: errs5.append(str(e)))
    p5.on('console', lambda m: cerrs5.append(m.text) if m.type == 'error' else None)
    p5.on('dialog', lambda d: d.accept())
    p5.route('**/api', make_route(mock5, {'abort': False}))
    p5.goto(BASE + '/', wait_until='domcontentloaded')
    wait_loaded(p5)
    c5 = card_text(p5, '초기수량 오입력 품목')
    t.ok('사무실 | 456' in c5 and '총 | 456 개' in c5 and '재고금액 ₩456,000' in c5, '정정 전 카드: 사무실 456 · 총 456 · ₩456,000 ' + str(c5)[:140])
    p5.click('.card.item[data-item="IT-0001"] [data-act="openEdit"]')
    t.ok(p5.locator('#qtyCorrBox').count() == 1 and not p5.locator('#qtyCorrBox').evaluate('(el) => el.open'), '수정 시트: 정정 영역 접힌 상태로 열림')
    p5.click('#qtyCorrBox summary')
    t.ok(p5.locator('#qtyCorrBox').evaluate('(el) => el.open'), '정정 영역 펼침 (details open)')
    t.ok(p5.locator('#cQty').is_visible() and p5.locator('#cReason').is_visible() and p5.locator('[data-act="submitCorrect"]').is_visible(), '정정 영역: 올바른 사무실 수량·정정 사유 입력칸과 저장 버튼 노출')
    p5.fill('#cQty', '45.5')
    t.ok('0 이상 정수' in p5.inner_text('#corrPrev'), '정정 미리보기: 소수 입력 → 0 이상 정수 안내')
    p5.fill('#cQty', '456')
    t.ok('차이 없음' in p5.inner_text('#corrPrev'), '정정 미리보기: 같은 수량 → 차이 없음')
    p5.fill('#cQty', '500')
    pv5 = p5.inner_text('#corrPrev')
    t.ok('+44개' in pv5 and '로스 미포함' in pv5, '정정 미리보기 증가 +44개 → 로스 미포함 ' + pv5.replace('\n', ' '))
    p5.fill('#cQty', '45')
    pv5 = p5.inner_text('#corrPrev')
    t.ok('−411개' in pv5 and "로스 미포함('조정' 이력으로 기록)" in pv5, "정정 미리보기: 차이 −411개 → 로스 미포함('조정' 이력으로 기록) " + pv5.replace('\n', ' '))
    n5 = len(mock5.requests)
    p5.click('[data-act="submitCorrect"]')
    t.ok('정정 사유를 입력해 주세요' in toast_text(p5), '정정 사유 빈칸 → 안내 토스트')
    t.ok(len(mock5.requests) == n5 and p5.locator('#sheetRoot .sheet').count() == 1, '정정 사유 빈칸: adjustStock 전송 없음 · 시트 유지')
    p5.fill('#cReason', '초기수량 오입력 456→45')
    p5.locator('#qtyCorrBox').scroll_into_view_if_needed()
    p5.wait_for_function("() => { const t = document.getElementById('toast'); return !t.classList.contains('show') && parseFloat(getComputedStyle(t).opacity) === 0; }", timeout=6000)
    p5.wait_for_timeout(100)
    ov5 = p5.evaluate("() => { const s = document.querySelector('.sheet'); const b = document.getElementById('qtyCorrBox'); return {sheet: s.scrollWidth - s.clientWidth, box: b.scrollWidth - b.clientWidth, doc: document.documentElement.scrollWidth - window.innerWidth}; }")
    t.ok(ov5['sheet'] <= 0 and ov5['box'] <= 0 and ov5['doc'] <= 0, '390px 정정 영역 가로 넘침 0 ' + str(ov5))
    p5.screenshot(path=os.path.join(PREVIEW, 'local_09_correct_qty_390x844.png'))
    submit_and_wait(p5, 'submitCorrect')
    req = last_req(mock5, 'adjustStock')
    t.ok(req == {'itemId': 'IT-0001', 'mode': 'set', 'remaining': 45, 'reason': '초기수량 오입력 456→45', 'date': TODAY}, 'adjustStock mode=set payload ' + str(req))
    t.ok('수량 오류 정정 완료' in toast_text(p5) and '로스 미포함' in toast_text(p5), '정정 완료 토스트: ' + toast_text(p5))
    c5 = card_text(p5, '초기수량 오입력 품목')
    t.ok('사무실 | 45' in c5 and '총 | 45 개' in c5 and '재고금액 ₩45,000' in c5, '정정 후 카드: 사무실 45 · 총 45 · 재고금액 ₩45,000')
    click_act(p5, 'switchView', data_view='history')
    rows5 = p5.locator('.hrow').all_inner_texts()
    t.ok(any('−411' in r and '조정' in r and '초기수량 오입력 456→45' in r and '초기수량 오입력 품목' in r for r in rows5), '이력: 조정 행 차이 −411 · 사유 문구 ' + str([r.replace('\n', ' | ')[:90] for r in rows5[:3]]))
    t.ok(not any('−411' in r and '실사' in r for r in rows5), '이력: 정정은 실사로 남지 않음')
    p5.select_option('#histFilter', '조정')
    t.ok(len(p5.locator('.hrow').all_inner_texts()) == 1, '이력 유형 필터 조정 → 1건')
    p5.select_option('#histFilter', '전체')
    click_act(p5, 'switchView', data_view='monthly')
    p5.fill('#periodStart', '2026-12-01')
    p5.dispatch_event('#periodStart', 'change')
    p5.fill('#periodEnd', TODAY)
    p5.dispatch_event('#periodEnd', 'change')
    mcards5 = ' | '.join(x.replace('\n', ' ') for x in p5.locator('.mcard').all_inner_texts())
    t.ok('로스 ₩0' in mcards5, '월말 정산: 수량 오류 정정(−411)은 로스에서 제외 → 로스 ₩0 ' + mcards5)
    t.ok('매입액 ₩456,000' in mcards5 and '기말재고 ₩45,000' in mcards5, '월말 정산: 매입액 ₩456,000 · 기말재고 ₩45,000 ' + mcards5)
    defs5 = p5.inner_text('.defs')
    t.ok("로스 = 파손·실사 감소 수량 × 매입단가 스냅샷 (수량 오류 정정 '조정'은 제외)" in defs5.replace('\n', ' '), '월말 안내: 로스에서 수량 오류 정정 조정 제외 문구')
    click_act(p5, 'switchView', data_view='home')
    p5.click('.card.item[data-item="IT-0001"] [data-act="openEdit"]')
    p5.click('#qtyCorrBox summary')
    p5.fill('#cQty', '0')
    p5.fill('#cReason', '오입력 정정 후 보관')
    p5.click('[data-act="submitCorrect"]')
    p5.wait_for_selector('#sheetRoot .sheet [data-act="submitArchive"]', timeout=10000)
    wait_loaded(p5)
    t.ok(p5.locator('#sheetRoot .sheet [data-act="submitArchive"]').count() == 1, '0으로 정정 → 수정 시트가 다시 열리며 품목 보관 버튼 노출')
    req = last_req(mock5, 'adjustStock')
    t.ok(req == {'itemId': 'IT-0001', 'mode': 'set', 'remaining': 0, 'reason': '오입력 정정 후 보관', 'date': TODAY}, '0 정정 adjustStock payload ' + str(req))
    p5.screenshot(path=os.path.join(PREVIEW, 'local_09b_correct_zero_archive_390x844.png'))
    p5.click('[data-act="submitArchive"]')
    p5.wait_for_function("() => document.getElementById('sheetRoot').innerHTML === ''", timeout=10000)
    wait_loaded(p5)
    t.ok(last_req(mock5, 'archiveItem') is not None and last_req(mock5, 'archiveItem').get('itemId') == 'IT-0001', '정정 후 보관 archiveItem 호출')
    t.ok(p5.locator('#emptyAll').count() == 1, '보관 후 홈 빈 상태 (품목 0종)')
    t.ok(len(errs5) == 0 and len(cerrs5) == 0, 'S17 콘솔/페이지 오류 0 ' + str(cerrs5[:3]) + str(errs5[:3]))
    ctx5.close()

    # ── S18. 보관함 보기 · 복원 · 보관 품목과 같은 이름 신규 등록 (2026-12-30) ──
    print('== [18] 보관함 보기 · 복원 · 동명 신규 등록 ==')
    mock6 = MockStockApi(email='himiki@haebollag.com', today=TODAY)
    st6a, _ = mock6.handle({'action': 'createItem', 'payload': {'name': '활성 품목', 'category': '완제품', 'unit': '개', 'qty': 3, 'avg': 1000, 'accountingType': '자산'}})
    st6b, _ = mock6.handle({'action': 'createItem', 'payload': {'name': '다시 쓸 품목', 'category': '완제품', 'unit': '개', 'qty': 0, 'avg': 1000, 'accountingType': '비회계'}})
    st6c, _ = mock6.handle({'action': 'createItem', 'payload': {'name': '복원할 품목', 'category': '원자재', 'unit': '롤', 'qty': 0, 'avg': 1000, 'accountingType': '자산'}})
    st6d, _ = mock6.handle({'action': 'archiveItem', 'payload': {'itemId': 'IT-0002'}})
    st6e, _ = mock6.handle({'action': 'archiveItem', 'payload': {'itemId': 'IT-0003'}})
    # 보관 품목에 재고·금액이 남아 있는 상태를 모의로 만들에도 홈 합계·목록에 섞이지 않는지 검증
    for it6 in mock6.items:
        if it6['id'] == 'IT-0003':
            it6['qty'] = 2
    t.ok(st6a == 200 and st6b == 200 and st6c == 200 and st6d == 200 and st6e == 200, 'S18 모의 데이터 준비 (활성 1 · 보관 2)')
    t.ok(len([it for it in mock6.items if it['status'] == 'archived']) == 2, 'S18 보관 품목 2종 준비')
    ctx6 = browser.new_context(viewport={'width': 390, 'height': 844}, color_scheme='light')
    p6 = ctx6.new_page()
    errs6, cerrs6 = [], []
    p6.on('pageerror', lambda e: errs6.append(str(e)))
    p6.on('console', lambda m: cerrs6.append(m.text) if m.type == 'error' else None)
    dlg6 = {'msg': '', 'accept': True}
    p6.on('dialog', lambda d: (dlg6.__setitem__('msg', d.message), d.accept() if dlg6['accept'] else d.dismiss()))
    p6.route('**/api', make_route(mock6, {'abort': False}))
    p6.goto(BASE + '/', wait_until='domcontentloaded')
    wait_loaded(p6)
    t.ok(p6.locator('.card.item').count() == 1 and card_text(p6, '활성 품목') is not None, '홈 목록에는 활성 품목 1종만 (보관 품목 미표시)')
    t.ok(card_text(p6, '다시 쓸 품목') is None and card_text(p6, '복원할 품목') is None, '보관 품목은 홈 목록에 보이지 않음')
    t.ok(p6.inner_text('#heroInventory').strip() == '₩3,000', '홈 재고자산 합계에 보관 품목(숨은 2개×1,000) 미포함: ' + p6.inner_text('#heroInventory').strip())
    t.ok('품목 1종' in p6.inner_text('.hero-sub'), '홈 요약 품목 1종(활성만): ' + p6.inner_text('.hero-sub'))
    t.ok([x.split()[0] for x in p6.locator('.acct-chips .chip').all_inner_texts()] == ['전체', '재고', '비회계', '유형자산'], '회계구분 필터 칩 유지')
    t.ok(p6.locator('#archiveBtn').is_visible() and '보관함' in p6.inner_text('#archiveBtn') and p6.inner_text('#archiveCount').strip() == '2', '보관함 버튼 + 보관 2종 카운트: ' + p6.inner_text('#archiveBtn').strip())
    t.ok(p6.locator('.addrow #archiveBtn').count() == 1 and p6.locator('.addrow .add-item-btn').count() == 1, '보관함 버튼은 상단 요약 아래 알약 버튼 (+ 품목 추가 옆)')
    ov0 = p6.evaluate("() => ({doc: document.documentElement.scrollWidth - window.innerWidth, chips: document.querySelector('.acct-chips').scrollWidth - document.querySelector('.acct-chips').clientWidth})")
    t.ok(ov0['doc'] <= 0 and ov0['chips'] <= 0, '390px 홈: 회계구분 칩 4개 + 보관함 버튼 가로 넘침 0 ' + str(ov0))
    # 보관함 열기
    p6.click('#archiveBtn')
    p6.wait_for_selector('#archivePanel', timeout=5000)
    t.ok(p6.locator('#archivePanel').count() == 1 and p6.locator('.card.item').count() == 0, '보관함 열림: 홈 카드 숨김 · archivePanel 표시')
    t.ok(p6.locator('#archiveBtn[aria-pressed="true"]').count() == 1 and p6.locator('#archiveBtn.on').count() == 1, '보관함 버튼 선택 상태 표시')
    t.ok(p6.inner_text('#heroInventory').strip() == '₩3,000', '보관함을 열어도 홈 합계 그대로 ₩3,000')
    arch6 = p6.evaluate("() => [...document.querySelectorAll('.card.archived-item')].map(c => c.innerText.replace(/\\n/g, ' | '))")
    a_txt = ' || '.join(arch6)
    t.ok(len(arch6) == 2, '보관함 카드 2종 표시')
    t.ok('다시 쓸 품목' in a_txt and '완제품' in a_txt and '비회계' in a_txt and '단위 개' in a_txt, '보관 카드: 품목명·카테고리·회계구분(비회계)·단위 ' + a_txt[:180])
    t.ok('복원할 품목' in a_txt and '원자재' in a_txt and '재고' in a_txt and '단위 롤' in a_txt, '보관 카드: 자산 품목은 화면 라벨 재고 · 단위 롤')
    t.ok('보관 일시' in a_txt and '2026-12-29' in a_txt, '보관 카드: 보관 일시(updatedAt) 표시')
    t.ok(p6.locator('.card.archived-item [data-act="submitRestore"]').count() == 2 and '복원 (목록으로 꺼내기)' in a_txt, '보관 카드마다 복원 (목록으로 꺼내기) 버튼')
    ov6 = p6.evaluate("() => ({doc: document.documentElement.scrollWidth - window.innerWidth, panel: document.getElementById('archivePanel').scrollWidth - document.getElementById('archivePanel').clientWidth})")
    t.ok(ov6['doc'] <= 0 and ov6['panel'] <= 0, '390px 보관함: 가로 넘침 0 ' + str(ov6))
    p6.wait_for_timeout(150)
    p6.screenshot(path=os.path.join(PREVIEW, 'local_11_archive_box_390x844.png'))
    # 다크모드 보관함
    ctx6d = browser.new_context(viewport={'width': 390, 'height': 844}, color_scheme='dark')
    p6d = ctx6d.new_page()
    p6d.route('**/api', make_route(mock6, {'abort': False}))
    p6d.goto(BASE + '/', wait_until='domcontentloaded')
    wait_loaded(p6d)
    p6d.click('#archiveBtn')
    p6d.wait_for_selector('#archivePanel', timeout=5000)
    t.ok(p6d.locator('.card.archived-item').count() == 2 and p6d.locator('#archiveBtn.on').count() == 1, '다크모드 보관함: 카드 2종 · 버튼 선택 표시')
    sw6d, iw6d = p6d.evaluate('() => [document.documentElement.scrollWidth, window.innerWidth]')
    t.ok(sw6d <= iw6d, f'다크모드 390px 가로 넘침 0 ({sw6d} <= {iw6d})')
    ctx6d.close()
    # 보관함 닫기
    p6.click('#archiveBtn')
    p6.wait_for_selector('.card.item', timeout=5000)
    t.ok(p6.locator('#archivePanel').count() == 0 and p6.locator('.card.item').count() == 1, '보관함 버튼 다시 누르면 홈 목록으로 복귀')
    # 보관 품목과 같은 이름으로 UI 신규 등록
    p6.click('[data-act="openAddItem"]')
    p6.fill('#addName', '다시 쓸 품목')
    p6.click('#addUnitChips .chip[data-unit="개"]')
    p6.fill('#addQty', '4')
    p6.fill('#addPrice', '500')
    p6.click('[data-act="submitAddItem"]')
    p6.wait_for_function("() => document.getElementById('sheetRoot').innerHTML === ''", timeout=10000)
    wait_loaded(p6)
    req6 = last_req(mock6, 'createItem')
    t.ok(req6 is not None and req6.get('name') == '다시 쓸 품목' and req6.get('qty') == 4 and req6.get('avg') == 500, '보관 품목과 같은 이름으로 신규 등록 createItem 성공 ' + str(req6)[:120])
    t.ok(card_text(p6, '다시 쓸 품목') is not None, '신규 등록한 동명 품목이 홈 목록에 나타남')
    t.ok(p6.inner_text('#archiveCount').strip() == '2', '보관함 카운트는 그대로 2 (보관 품목은 남아 있음)')
    t.ok(p6.inner_text('#heroInventory').strip() == '₩5,000', '신규 등록 후 홈 합계 ₩5,000 (3,000 + 4×500): ' + p6.inner_text('#heroInventory').strip())
    t.ok('품목 2종' in p6.inner_text('.hero-sub'), '활성 품목 2종')
    # 복원: 확인 취소 → 전송 없음
    p6.click('#archiveBtn')
    p6.wait_for_selector('#archivePanel', timeout=5000)
    dlg6['accept'] = False; dlg6['msg'] = ''
    n6 = len(mock6.requests)
    p6.click('.card.archived-item[data-archived-item="IT-0002"] [data-act="submitRestore"]')
    p6.wait_for_timeout(300)
    t.ok('복원할까요' in dlg6['msg'] and len(mock6.requests) == n6, '복원 확인 창 취소 → restoreItem 전송 없음: ' + dlg6['msg'])
    t.ok(p6.locator('.card.archived-item[data-archived-item="IT-0002"]').count() == 1, '취소하면 보관함 그대로')
    # 복원 확인 → 같은 이름 활성 품목 존재 → CONFLICT 차단
    dlg6['accept'] = True; dlg6['msg'] = ''
    p6.click('.card.archived-item[data-archived-item="IT-0002"] [data-act="submitRestore"]')
    p6.wait_for_function("() => document.getElementById('toast').textContent.includes('이미 같은 이름의 품목이 있어요')", timeout=8000)
    t.ok(last_req(mock6, 'restoreItem') == {'itemId': 'IT-0002'}, 'restoreItem payload itemId IT-0002')
    t.ok('그 품목을 수정하거나 보관(숨김)하면 같은 이름으로 다시 등록할 수 있어요.' in p6.inner_text('#toast'), 'CONFLICT 안내 토스트: ' + p6.inner_text('#toast'))
    t.ok(p6.locator('.card.archived-item[data-archived-item="IT-0002"]').count() == 1, 'CONFLICT 이면 보관함에 그대로 남음')
    dup_arch = p6.inner_text('#archiveDupBox')
    t.ok('이미 같은 이름의 품목이 있어요' in dup_arch and '다시 쓸 품목' in dup_arch and 'IT-0004' in dup_arch and '현재 재고 4개' in dup_arch and '수정 열기' in dup_arch, '복원 CONFLICT: 보관함 안 인라인 안내(이름·ID·재고·수정 열기) ' + dup_arch.replace('\n', ' | ')[:160])
    # 인라인 「수정 열기」 → 충돌한 활성 품목 수정 시트로 바로 이동
    p6.click('#archiveDupBox [data-act="openEdit"]')
    p6.wait_for_selector('#sheetRoot .sheet', timeout=5000)
    t.ok('품목 수정' in p6.inner_text('#sheetRoot .sheet') and p6.input_value('#eName') == '다시 쓸 품목', '복원 충돌 인라인 「수정 열기」 → 충돌한 활성 품목 수정 시트 열림')
    p6.click('#sheetRoot [data-act="closeSheet"]')
    p6.wait_for_timeout(150)
    # 정상 복원 (IT-0003)
    dlg6['accept'] = True
    p6.click('.card.archived-item[data-archived-item="IT-0003"] [data-act="submitRestore"]')
    p6.wait_for_function("() => document.getElementById('toast').textContent.includes('보관함에서 복원했어요')", timeout=8000)
    p6.wait_for_timeout(250)
    wait_loaded(p6)
    t.ok(last_req(mock6, 'restoreItem') == {'itemId': 'IT-0003'}, 'restoreItem IT-0003 호출')
    t.ok(p6.inner_text('#archiveCount').strip() == '1' and p6.locator('.card.archived-item').count() == 1, '복원 후 보관함 카운트 1 · 카드 1종')
    t.ok(p6.inner_text('#heroInventory').strip() == '₩7,000', '복원 후 홈 합계 ₩7,000 (복원 2개×1,000 포함): ' + p6.inner_text('#heroInventory').strip())
    t.ok('품목 3종' in p6.inner_text('.hero-sub'), '복원 후 활성 3종: ' + p6.inner_text('.hero-sub'))
    p6.click('#archiveBtn')
    p6.wait_for_selector('.card.item', timeout=5000)
    c6 = card_text(p6, '복원할 품목')
    t.ok(c6 is not None and '사무실 | 2' in c6 and '총 | 2 롤' in c6, '복원된 품목이 홈 목록에 표시: ' + str(c6)[:140])
    # 이력에 복원 배지
    click_act(p6, 'switchView', data_view='history')
    rows6 = p6.locator('.hrow').all_inner_texts()
    t.ok(any('복원' in r and '복원할 품목' in r for r in rows6), '이력에 복원 행 표시: ' + str([r.replace('\n', ' | ')[:80] for r in rows6[:4]]))
    t.ok(p6.locator('.hrow .tbadge.t-복원').count() == 1, '이력 복원 배지(t-복원) 클래스 적용')
    t.ok('복원' in p6.locator('#histFilter option').all_inner_texts(), '이력 유형 필터에 복원 옵션 추가')
    p6.select_option('#histFilter', '복원')
    t.ok(len(p6.locator('.hrow').all_inner_texts()) == 1, '이력 복원 필터 → 1건')
    p6.select_option('#histFilter', '전체')
    # 320px 보관함
    p6.set_viewport_size({'width': 320, 'height': 640})
    click_act(p6, 'switchView', data_view='home')
    p6.click('#archiveBtn')
    p6.wait_for_selector('#archivePanel', timeout=5000)
    sw6, iw6 = p6.evaluate('() => [document.documentElement.scrollWidth, window.innerWidth]')
    t.ok(sw6 <= iw6, f'320px 보관함: 가로 넘침 0 ({sw6} <= {iw6})')
    t.ok(len(errs6) == 0 and len(cerrs6) == 0, 'S18 콘솔/페이지 오류 0 ' + str(cerrs6[:3]) + str(errs6[:3]))
    ctx6.close()

    # ── S19. 카테고리 5종 · 카테고리 필터 · 플로팅 추가 버튼(FAB) ──
    print('== [19] 카테고리 5종 · 카테고리 필터 · 플로팅 추가 버튼(FAB) ==')
    mock7 = MockStockApi(email='himiki@haebollag.com', today=TODAY)
    seeds = [
        ('뾱뾱이 탐험대', '완제품', '개', 10, 1000, '자산'),
        ('마이산이 아니야', '완제품', '개', 3, 2000, '자산'),
        ('PLA 필라멘트', '원자재', 'g', 500, 10, '자산'),
        ('복사용지 A4', '사무', '박스', 4, 5000, '비회계'),
        ('볼펜', '사무', '개', 20, 500, '비회계'),
        ('행사용 현수막', '행사', '장', 2, 15000, '비회계'),
        ('행사 명찰', '행사', '개', 100, 200, '비회계'),
        ('공구 세트', '기타', '세트', 1, 30000, '유형자산'),
        ('예전 분류 품목', '완제품', '개', 1, 1000, '자산'),
    ]
    ok7 = True
    for nm, cat, unit, q, avg, acct in seeds:
        payload7 = {'name': nm, 'category': cat, 'unit': unit, 'qty': q, 'avg': avg, 'accountingType': acct}
        if acct == '유형자산':
            payload7.update({'acquiredDate': '2026-01-10', 'acquisitionCost': 300000, 'usefulLife': '5년', 'accumDepr': 0})
        st7, _ = mock7.handle({'action': 'createItem', 'payload': payload7})
        ok7 = ok7 and st7 == 200
    # 기존 품목 호환: 목록 밖(예전) 카테고리 값을 가진 품목 1종을 모의 데이터에 직접 넣는다
    for it7 in mock7.items:
        if it7['name'] == '예전 분류 품목':
            it7['category'] = '굿즈'
    t.ok(ok7 and len(mock7.items) == 9, 'S19 모의 데이터 준비 (카테고리 5종 + 예전 카테고리 1종)')
    ctx7 = browser.new_context(viewport={'width': 390, 'height': 844}, color_scheme='light')
    p7 = ctx7.new_page()
    errs7, cerrs7 = [], []
    p7.on('pageerror', lambda e: errs7.append(str(e)))
    p7.on('console', lambda m: cerrs7.append(m.text) if m.type == 'error' else None)
    p7.route('**/api', make_route(mock7, {'abort': False}))
    p7.goto(BASE + '/', wait_until='domcontentloaded')
    wait_loaded(p7)

    # 카테고리 필터 칩: 전체 + 5종 + 예전 카테고리 값
    cat_labels = [x.split()[0] for x in p7.locator('.cat-chips .chip').all_inner_texts()]
    t.ok(cat_labels == ['전체', '완제품', '원자재', '사무', '행사', '기타', '굿즈'], '카테고리 필터 칩: 전체·완제품·원자재·사무·행사·기타·(예전 값 굿즈) ' + str(cat_labels))
    t.ok(p7.locator('.cat-chips .chip[data-act="switchCat"].on').inner_text().strip().startswith('전체'), '카테고리 필터 기본 선택: 전체')
    t.ok(p7.locator('.acct-chips .chip').count() == 4, '회계구분 필터 칩 4개 그대로 유지 (카테고리 필터와 분리)')
    cat_counts = {x.split()[0]: x.split()[1] for x in p7.locator('.cat-chips .chip').all_inner_texts()}
    t.ok(cat_counts.get('완제품') == '2' and cat_counts.get('사무') == '2' and cat_counts.get('행사') == '2' and cat_counts.get('기타') == '1' and cat_counts.get('굿즈') == '1' and cat_counts.get('전체') == '9',
         '카테고리 필터 칩 카운트 (완제품2·사무2·행사2·기타1·굿즈1·전체9): ' + str(cat_counts))
    ov7 = p7.evaluate("""() => { const b = document.querySelector('.cat-chips'); const cs = [...b.querySelectorAll('.chip')]; const tops = [...new Set(cs.map(c => Math.round(c.getBoundingClientRect().top)))]; return {doc: document.documentElement.scrollWidth - window.innerWidth, rows: tops.length, scroll: b.scrollWidth - b.clientWidth, maxRight: Math.max(...cs.map(c => Math.round(c.getBoundingClientRect().right))), vw: window.innerWidth, h: Math.min(...cs.map(c => Math.round(c.getBoundingClientRect().height)))}; }""")
    t.ok(ov7['doc'] <= 0, '390px 홈: 카테고리 칩 줄 포함 문서 가로 넘침 0 ' + str(ov7))
    t.ok(ov7['rows'] <= 2 and ov7['scroll'] <= 0 and ov7['maxRight'] <= ov7['vw'] and ov7['h'] >= 30, '390px 카테고리 필터 칩: 줄바꿈으로 전부 보임(1~2줄 · 가로 넘침 0) · 터치 높이 ≥30px ' + str(ov7))
    p7.screenshot(path=os.path.join(PREVIEW, 'local_12_categories_390x844.png'))

    # 카테고리 필터 동작 (섞여 보이지 않게)
    p7.click('.cat-chips .chip[data-act="switchCat"][data-cat="행사"]')
    names7 = p7.locator('.card.item h3').all_inner_texts()
    t.ok(sorted(names7) == ['행사 명찰', '행사용 현수막'], '카테고리 행사 필터 → 행사 품목 2종만: ' + str(names7))
    t.ok(p7.locator('.cat-chips .chip[data-act="switchCat"][data-cat="행사"].on').count() == 1, '선택한 카테고리 칩 하이라이트')
    p7.click('.cat-chips .chip[data-act="switchCat"][data-cat="사무"]')
    names7 = p7.locator('.card.item h3').all_inner_texts()
    t.ok(sorted(names7) == ['복사용지 A4', '볼펜'], '카테고리 사무 필터 → 사무 품목 2종만: ' + str(names7))
    # 회계구분 + 카테고리 조합 필터
    p7.click('.acct-chips .chip[data-act="switchAcct"][data-acct="비회계"]')
    names7 = p7.locator('.card.item h3').all_inner_texts()
    t.ok(sorted(names7) == ['복사용지 A4', '볼펜'], '사무 + 비회계 조합 → 두 품목 모두 비회계')
    p7.click('.cat-chips .chip[data-act="switchCat"][data-cat="행사"]')
    names7 = p7.locator('.card.item h3').all_inner_texts()
    t.ok(sorted(names7) == ['행사 명찰', '행사용 현수막'], '행사 + 비회계 조합 → 행사 비회계 2종: ' + str(names7))
    p7.click('.acct-chips .chip[data-act="switchAcct"][data-acct="자산"]')
    emp7 = p7.inner_text('#emptyFilter') if p7.locator('#emptyFilter').count() else ''
    t.ok(emp7.strip() == '‘재고’ 회계구분 · ‘행사’ 카테고리의 품목이 없어요.', '조합 필터 빈 안내: ' + emp7)
    p7.click('.cat-chips .chip[data-act="switchCat"][data-cat="전체"]')
    p7.click('.acct-chips .chip[data-act="switchAcct"][data-acct="전체"]')
    t.ok(p7.locator('.card.item').count() == 9, '필터 전체로 복귀 → 9종 모두 표시')
    # 카테고리별 카운트는 회계구분 필터에 맞춰 갱신
    p7.click('.acct-chips .chip[data-act="switchAcct"][data-acct="비회계"]')
    cc7 = {x.split()[0]: x.split()[1] for x in p7.locator('.cat-chips .chip').all_inner_texts()}
    t.ok(cc7.get('사무') == '2' and cc7.get('행사') == '2' and cc7.get('완제품') == '0' and cc7.get('전체') == '4', '비회계 필터 시 카테고리 카운트 갱신 (사무2·행사2·완제품0·전체4): ' + str(cc7))
    p7.click('.acct-chips .chip[data-act="switchAcct"][data-acct="전체"]')

    # 품목 추가 시트: 카테고리 칩 5종 · 새 카테고리로 등록
    p7.click('#fabAdd')
    p7.wait_for_selector('.sheet', timeout=5000)
    addcats = [x.strip() for x in p7.locator('.sheet .chip[data-act="pickAddCat"]').all_inner_texts()]
    t.ok(addcats == ['완제품', '원자재', '사무', '행사', '기타'], '품목 추가 카테고리 칩 5종 순서: ' + str(addcats))
    p7.wait_for_timeout(500)
    p7.screenshot(path=os.path.join(PREVIEW, 'local_13_add_item_categories_390x844.png'))
    p7.click('.sheet .chip[data-act="pickAddCat"][data-cat="사무"]')
    t.ok(p7.input_value('#addMin') == '0', '새 카테고리 사무 선택 → 부족 기준 기본 0 (정의 없음)')
    p7.fill('#addName', '스테이플러')
    p7.click('#addUnitChips .chip[data-unit="개"]')
    p7.fill('#addQty', '5')
    p7.fill('#addPrice', '3000')
    submit_and_wait(p7, 'submitAddItem')
    req7 = last_req(mock7, 'createItem')
    t.ok(req7 is not None and req7.get('name') == '스테이플러' and req7.get('category') == '사무' and req7.get('minStock') == 0, '새 카테고리 사무로 품목 추가 createItem payload ' + str(req7))
    t.ok(card_text(p7, '스테이플러') is not None and '사무' in card_text(p7, '스테이플러'), '추가한 사무 품목 카드 표시')

    # 품목 수정: 예전 카테고리(굿즈) 품목 호환
    p7.click('.cat-chips .chip[data-act="switchCat"][data-cat="굿즈"]')
    leg_id = [it['id'] for it in mock7.items if it['name'] == '예전 분류 품목'][0]
    p7.click(f'[data-act="openEdit"][data-id="{leg_id}"]')
    p7.wait_for_selector('.sheet', timeout=5000)
    editcats = [x.strip() for x in p7.locator('.sheet .chip[data-act="pickEditCat"]').all_inner_texts()]
    t.ok(editcats == ['완제품', '원자재', '사무', '행사', '기타', '굿즈'], '품목 수정: 5종 + 지금 품목의 예전 카테고리 값 표시 ' + str(editcats))
    t.ok(p7.locator('.sheet .chip[data-act="pickEditCat"].on').inner_text().strip() == '굿즈', '품목 수정: 예전 카테고리 값이 현재 선택으로 표시')
    p7.fill('#eNote', '메모만 수정')
    submit_and_wait(p7, 'submitEdit')
    req7e = last_req(mock7, 'updateItem')
    t.ok(req7e is not None and req7e.get('category') == '굿즈' and req7e.get('note') == '메모만 수정' and mock7.items[[i for i, it in enumerate(mock7.items) if it['id'] == leg_id][0]]['category'] == '굿즈',
         '수정 저장: 예전 카테고리 값 그대로 유지한 채 저장 성공 ' + str(req7e)[:160])
    t.ok(p7.locator('.sheet').count() == 0 and card_text(p7, '예전 분류 품목') is not None, '수정 후 시트 닫힘 · 굿즈 필터 목록에 그대로 표시')
    # 예전 카테고리 → 5종 중 하나로 변경
    p7.click(f'[data-act="openEdit"][data-id="{leg_id}"]')
    p7.wait_for_selector('.sheet', timeout=5000)
    p7.click('.sheet .chip[data-act="pickEditCat"][data-cat="기타"]')
    submit_and_wait(p7, 'submitEdit')
    req7e2 = last_req(mock7, 'updateItem')
    t.ok(req7e2 is not None and req7e2.get('category') == '기타', '예전 카테고리 → 기타로 변경 저장 ' + str(req7e2)[:120])
    # 이제 굿즈 필터에는 없고 기타 필터에 있음
    t.ok(p7.locator('.cat-chips .chip[data-act="switchCat"][data-cat="굿즈"]').count() == 0, '예전 카테고리 값이 사라지면 필터 칩에서도 사라짐')
    p7.click('.cat-chips .chip[data-act="switchCat"][data-cat="전체"]')
    t.ok(p7.locator('.card.item').count() == 10, '전체 필터 복귀 → 10종 표시')

    # FAB: 홈에서 항상 보이고, 스크롤 끝에서도 탭 한 번으로 품목 추가 시트
    t.ok(p7.locator('#fabAdd').is_visible() and p7.locator('#fabAdd').inner_text().strip() == '+', 'FAB 홈에서 표시 · + 기호')
    t.ok(p7.get_attribute('#fabAdd', 'data-act') == 'openAddItem' and p7.get_attribute('#fabAdd', 'aria-label') == '품목 추가', 'FAB 접근성 라벨 · openAddItem 동작')
    geo0 = p7.evaluate("""() => { const f = document.getElementById('fabAdd').getBoundingClientRect(); const t = document.querySelector('.tabbar').getBoundingClientRect(); return {position: getComputedStyle(document.getElementById('fabAdd')).position, fabBottom: Math.round(f.bottom), fabRight: Math.round(f.right), tabTop: Math.round(t.top), vw: window.innerWidth, vh: window.innerHeight, w: Math.round(f.width), h: Math.round(f.height)}; }""")
    t.ok(geo0['position'] == 'fixed' and geo0['fabBottom'] <= geo0['tabTop'] and geo0['w'] >= 48 and geo0['h'] >= 48 and geo0['vw'] - geo0['fabRight'] >= 8,
         'FAB 고정 위치: 탭바 위 · 우측 여백 · 터치 크기 ≥48px ' + str(geo0))
    p7.evaluate("() => window.scrollTo(0, document.documentElement.scrollHeight)")
    p7.wait_for_timeout(200)
    scrolled7 = p7.evaluate("""() => { const f = document.getElementById('fabAdd').getBoundingClientRect(); const cards = [...document.querySelectorAll('.card.item')]; const last = cards[cards.length - 1].getBoundingClientRect(); return {scrollY: window.scrollY, maxScroll: document.documentElement.scrollHeight - window.innerHeight, fabTop: Math.round(f.top), fabBottom: Math.round(f.bottom), lastBottom: Math.round(last.bottom), vh: window.innerHeight, visible: f.top >= 0 && f.bottom <= window.innerHeight}; }""")
    t.ok(scrolled7['scrollY'] > 200 and scrolled7['visible'], '스크롤 내린 상태에서도 FAB 뷰포트 안에 보임 ' + str(scrolled7))
    t.ok(scrolled7['lastBottom'] <= scrolled7['fabTop'], '맨 아래 마지막 카드가 FAB 에 가리지 않음 (카드 하단 ≤ FAB 상단) ' + str(scrolled7))
    p7.screenshot(path=os.path.join(PREVIEW, 'local_14_fab_scrolled_390x844.png'))
    p7.click('#fabAdd')
    p7.wait_for_selector('.sheet', timeout=5000)
    t.ok(p7.locator('#addName').is_visible() and '품목 추가' in p7.inner_text('.sheet-head'), '스크롤 내린 상태에서 FAB 탭 → 품목 추가 시트 열림')
    t.ok(not p7.locator('#fabAdd').is_visible(), '품목 추가 시트 열림 중 FAB 숨김(no-scroll)')
    p7.click('.sheet [data-act="closeSheet"]')
    p7.wait_for_timeout(100)
    t.ok(p7.locator('#fabAdd').is_visible(), '시트 닫으면 FAB 다시 표시')
    # 다른 폼(수정) 열림 중에도 FAB 숨김
    first_id7 = p7.locator('.card.item [data-act="openEdit"]').first.get_attribute('data-id')
    p7.click(f'[data-act="openEdit"][data-id="{first_id7}"]')
    p7.wait_for_selector('.sheet', timeout=5000)
    t.ok(not p7.locator('#fabAdd').is_visible(), '품목 수정 시트 열림 중 FAB 숨김')
    p7.click('.sheet [data-act="closeSheet"]')
    p7.wait_for_timeout(100)
    # 보관함 열림 중에는 FAB 숨김 · 닫으면 다시 표시
    p7.click('#archiveBtn')
    p7.wait_for_selector('#archivePanel', timeout=5000)
    t.ok(p7.locator('#fabAdd').count() == 0, '보관함 열림 중 FAB 숨김(미표시)')
    p7.click('#archiveBtn')
    p7.wait_for_selector('.card.item', timeout=5000)
    t.ok(p7.locator('#fabAdd').is_visible(), '보관함 닫으면 FAB 다시 표시')
    # 다른 탭에서는 FAB 없음 · 홈으로 오면 다시 표시
    click_act(p7, 'switchView', data_view='history')
    t.ok(p7.locator('#fabAdd').count() == 0, '이력 탭에서는 FAB 없음')
    click_act(p7, 'switchView', data_view='home')
    t.ok(p7.locator('#fabAdd').is_visible(), '홈 탭 복귀 → FAB 표시')
    # 상단 + 품목 추가 버튼·보관함 버튼도 그대로 동작
    t.ok(p7.locator('.addrow .add-item-btn').count() == 1 and p7.locator('.addrow #archiveBtn').count() == 1, '상단 보관함 · + 품목 추가 버튼 유지')
    p7.click('.addrow .add-item-btn')
    p7.wait_for_selector('.sheet', timeout=5000)
    t.ok(p7.locator('#addName').is_visible(), '상단 + 품목 추가 버튼도 그대로 품목 추가 시트 열림')
    p7.click('.sheet [data-act="closeSheet"]')
    # 320px 좁은 화면
    p7.set_viewport_size({'width': 320, 'height': 640})
    p7.wait_for_timeout(150)
    t.ok(p7.locator('#fabAdd').is_visible(), '320px: FAB 표시')
    ov7b = p7.evaluate("""() => { const f = document.getElementById('fabAdd').getBoundingClientRect(); return {doc: document.documentElement.scrollWidth - window.innerWidth, right: Math.round(window.innerWidth - f.right)}; }""")
    t.ok(ov7b['doc'] <= 0 and ov7b['right'] >= 8, '320px: 가로 넘침 0 · FAB 우측 여백 ' + str(ov7b))
    # 다크모드에서도 FAB·카테고리 칩 표시
    ctx7d = browser.new_context(viewport={'width': 390, 'height': 844}, color_scheme='dark')
    p7d = ctx7d.new_page()
    p7d.route('**/api', make_route(mock7, {'abort': False}))
    p7d.goto(BASE + '/', wait_until='domcontentloaded')
    wait_loaded(p7d)
    t.ok(p7d.locator('#fabAdd').is_visible() and p7d.locator('.cat-chips .chip').count() >= 6, '다크모드: FAB·카테고리 칩 표시')
    sw7d, iw7d = p7d.evaluate('() => [document.documentElement.scrollWidth, window.innerWidth]')
    t.ok(sw7d <= iw7d, f'다크모드 390px 가로 넘침 0 ({sw7d} <= {iw7d})')
    ctx7d.close()
    t.ok(len(errs7) == 0 and len(cerrs7) == 0, 'S19 콘솔/페이지 오류 0 ' + str(cerrs7[:3]) + str(errs7[:3]))
    ctx7.close()


    # ── S20. 재고 있는 품목 0 정정+보관 · 중복 이름 충돌 안내 (2026-12-31) ──
    print('== [20] 재고 있는 품목 0 정정+보관 · 중복 이름 충돌 안내 ==')
    mock8 = MockStockApi(email='himiki@haebollag.com', today=TODAY)
    st8a, _ = mock8.handle({'action': 'createItem', 'payload': {'name': 'PLA Matte 매트 화이트--', 'category': '원자재', 'unit': 'g', 'qty': 600, 'avg': 19, 'accountingType': '자산'}})
    st8b, _ = mock8.handle({'action': 'createItem', 'payload': {'name': '공백 테스트 품목', 'category': '원자재', 'unit': '롤', 'qty': 1, 'avg': 19800, 'accountingType': '자산'}})
    st8c, _ = mock8.handle({'action': 'createItem', 'payload': {'name': '수정 대상 품목', 'category': '원자재', 'unit': '롤', 'qty': 1, 'avg': 1000, 'accountingType': '자산'}})
    t.ok(st8a == 200 and st8b == 200 and st8c == 200 and len(mock8.items) == 3, 'S20 모의 데이터 준비 (재고 있는 품목 3종)')
    ctx8 = browser.new_context(viewport={'width': 390, 'height': 844}, color_scheme='light')
    p8 = ctx8.new_page()
    errs8, cerrs8 = [], []
    p8.on('pageerror', lambda e: errs8.append(str(e)))
    p8.on('console', lambda m: cerrs8.append(m.text) if m.type == 'error' else None)
    dlg8 = {'msg': '', 'accept': True}
    p8.on('dialog', lambda d: (dlg8.__setitem__('msg', d.message), d.accept() if dlg8['accept'] else d.dismiss()))
    p8.route('**/api', make_route(mock8, {'abort': False}))
    p8.goto(BASE + '/', wait_until='domcontentloaded')
    wait_loaded(p8)

    # S20-1 재고 있는 품목: 수정 시트에 「품목 보관 (0으로 정정 후 숨김)」
    p8.click('.card.item[data-item="IT-0001"] [data-act="openEdit"]')
    p8.wait_for_selector('.sheet', timeout=5000)
    btn_txt8 = p8.inner_text('#sheetRoot [data-act="submitArchive"]')
    t.ok('품목 보관 (0으로 정정 후 숨김)' in btn_txt8, '재고 남은 품목 수정 시트: 「품목 보관 (0으로 정정 후 숨김)」 버튼 ' + btn_txt8)
    note8 = p8.inner_text('#archiveNote')
    t.ok('지금 재고 600g' in note8 and '로스 제외' in note8 and '같은 이름으로 다시 등록할 수 있어요' in note8, '수정 시트: 0 정정·로스 제외·재등록 안내 문구 ' + note8)
    t.ok(p8.locator('.card.item [data-action="none"]').count() == 0 and p8.locator('.card.item [data-act="submitArchive"]').count() == 0, '목록 카드에는 보관·삭제 버튼 없음 (수정 시트 내부에만)')
    p8.locator('#sheetRoot [data-act="submitArchive"]').scroll_into_view_if_needed()
    p8.wait_for_timeout(450)
    p8.screenshot(path=os.path.join(PREVIEW, 'local_15_archive_zeroout_390x844.png'))
    # 취소하면 아무 것도 안 바뀜
    dlg8['accept'] = False; dlg8['msg'] = ''
    n8 = len(mock8.requests)
    p8.click('#sheetRoot [data-act="submitArchive"]')
    p8.wait_for_timeout(300)
    t.ok(dlg8['msg'] == '현재 재고 600g를 0으로 정정(로스 제외)하고 보관함으로 이동합니다. 기록은 남고, 같은 이름으로 다시 등록할 수 있어요.', '보관 확인창 문구: ' + dlg8['msg'])
    t.ok(len(mock8.requests) == n8 and p8.locator('#sheetRoot .sheet').count() == 1, '확인창 취소 → archiveItem 전송 없음 · 시트 유지')
    # 확인 → archiveItem zeroOut 한 번으로 0 정정 + 보관
    dlg8['accept'] = True
    p8.click('#sheetRoot [data-act="submitArchive"]')
    p8.wait_for_function("() => document.getElementById('sheetRoot').innerHTML === ''", timeout=10000)
    wait_loaded(p8)
    req8 = last_req(mock8, 'archiveItem')
    t.ok(req8 is not None and req8.get('itemId') == 'IT-0001' and req8.get('zeroOut') is True, 'archiveItem zeroOut:true 한 번 호출 payload ' + str(req8))
    it8 = [it for it in mock8.items if it['id'] == 'IT-0001'][0]
    t.ok(it8['status'] == 'archived' and it8['qty'] == 0 and it8['consign'] == 0, '보관 후 시트: status archived · 재고 0')
    t.ok(card_text(p8, 'PLA Matte 매트 화이트--') is None and p8.inner_text('#archiveCount').strip() == '1', '보관 후 홈 목록에서 숨김 · 보관함 카운트 1')
    t.ok('재고를 0으로 정정(로스 제외)하고 보관했어요' in toast_text(p8) and '같은 이름으로 다시 등록할 수 있어요' in toast_text(p8), '보관 완료 토스트: ' + toast_text(p8))
    p8.wait_for_timeout(100)
    p8.screenshot(path=os.path.join(PREVIEW, 'local_15b_after_zeroout_archive_390x844.png'))
    # 이력: 조정(−600 · 로스 제외) + 보관 두 줄
    click_act(p8, 'switchView', data_view='history')
    rows8 = [r.replace('\n', ' | ') for r in p8.locator('.hrow').all_inner_texts()]
    t.ok(any('조정' in r and '−600' in r and '보관 정리' in r and '로스 제외' in r for r in rows8), '이력: 0 정정은 조정 −600 · 사유(로스 제외) ' + str(rows8[:2])[:200])
    t.ok(any('실사' in r and '−600' in r for r in rows8) is False, '이력: 0 정정은 실사(로스)로 남지 않음')
    t.ok(p8.locator('.hrow .tbadge.t-보관').count() == 1 and p8.locator('.hrow .tbadge.t-조정').count() == 1, '이력: 조정 배지 1 · 보관 배지 1')
    # 월말 정산: 0 정정(조정)은 로스에 안 잡힘
    click_act(p8, 'switchView', data_view='monthly')
    mcards8 = ' | '.join(x.replace('\n', ' ') for x in p8.locator('.mcard').all_inner_texts())
    t.ok('로스 ₩0' in mcards8, '월말 정산: 0 정정(조정 −600)은 로스 ₩0 ' + mcards8)
    click_act(p8, 'switchView', data_view='home')

    # S20-2 보관된 품목과 같은 이름으로 바로 재등록 성공
    p8.click('[data-act="openAddItem"]')
    p8.wait_for_selector('#addName', timeout=5000)
    p8.fill('#addName', 'PLA Matte 매트 화이트--')
    p8.click('#addUnitChips .chip[data-unit="g"]')
    p8.fill('#addQty', '600'); p8.fill('#addPrice', '19')
    p8.click('[data-act="submitAddItem"]')
    p8.wait_for_function("() => document.getElementById('sheetRoot').innerHTML === ''", timeout=10000)
    wait_loaded(p8)
    req8b = last_req(mock8, 'createItem')
    t.ok(req8b is not None and req8b.get('name') == 'PLA Matte 매트 화이트--' and card_text(p8, 'PLA Matte 매트 화이트--') is not None, '보관된 품목과 같은 이름으로 재등록 성공 (보관 품목은 중복 검사 제외)')
    t.ok(p8.inner_text('#archiveCount').strip() == '1', '보관함 카운트 1 유지 (보관 품목은 남아 있음)')

    # S20-3 중복 이름(활성) 안내 — 품목 추가: 연속 공백만 다른 이름도 같은 이름으로 안내 + 인라인 「수정 열기」
    n8 = len(mock8.requests)
    p8.click('[data-act="openAddItem"]')
    p8.wait_for_selector('#addName', timeout=5000)
    p8.fill('#addName', '공백  테스트 품목')
    dup8 = p8.inner_text('#addDupBox')
    t.ok('이미 같은 이름의 품목이 있어요' in dup8 and '공백 테스트 품목' in dup8 and 'IT-0002' in dup8 and '현재 재고 1롤' in dup8, '품목 추가 중복 안내: 충돌 품목 이름·ID·현재 재고 ' + dup8.replace('\n', ' | ')[:160])
    t.ok('그 품목을 수정하거나 보관(숨김)하면 같은 이름으로 다시 등록할 수 있어요.' in dup8 and p8.locator('#addDupBox [data-act="openEdit"]').count() == 1 and '수정 열기' in dup8, '품목 추가 중복 안내: 해결 안내 + 인라인 「수정 열기」 버튼')
    p8.wait_for_function("() => !document.getElementById('toast').classList.contains('show')", timeout=6000)
    p8.wait_for_timeout(150)
    p8.screenshot(path=os.path.join(PREVIEW, 'local_16_dup_conflict_390x844.png'))
    p8.click('.sheet [data-act="submitAddItem"]')
    p8.wait_for_timeout(200)
    t.ok(len(mock8.requests) == n8, '중복 이름: createItem 전송 없음 (인라인 안내만)')
    # 인라인 「수정 열기」 → 충돌한 기존 품목 수정 시트로 바로 이동
    p8.click('#addDupBox [data-act="openEdit"]')
    p8.wait_for_selector('#eName', timeout=5000)
    t.ok(p8.input_value('#eName') == '공백 테스트 품목' and '품목 수정' in p8.inner_text('.sheet-head'), '중복 안내 「수정 열기」 → 충돌한 기존 품목 수정 시트 열림')
    p8.click('.sheet [data-act="closeSheet"]')

    # S20-4 중복 이름(활성) 안내 — 품목 수정: 인라인 안내 + 전송 없음
    p8.click('.card.item[data-item="IT-0003"] [data-act="openEdit"]')
    p8.wait_for_selector('#eName', timeout=5000)
    p8.fill('#eName', '공백 테스트 품목')
    n8 = len(mock8.requests)
    p8.click('.sheet [data-act="submitEdit"]')
    p8.wait_for_timeout(300)
    dup8e = p8.inner_text('#editDupBox')
    t.ok('이미 같은 이름의 품목이 있어요' in dup8e and 'IT-0002' in dup8e and '현재 재고 1롤' in dup8e and '수정 열기' in dup8e, '품목 수정 중복 안내 인라인: ' + dup8e.replace('\n', ' | ')[:160])
    t.ok(len(mock8.requests) == n8 and p8.locator('#sheetRoot .sheet').count() == 1, '수정 중복: updateItem 전송 없음 · 시트 유지')
    # 이름을 바꾸지 않고 다른 값만 저장(정상) → 기존 동작 유지
    p8.fill('#eName', '수정 대상 품목'); p8.fill('#eNote', '메모 수정')
    submit_and_wait(p8, 'submitEdit')
    t.ok(last_req(mock8, 'updateItem') is not None and last_req(mock8, 'updateItem').get('note') == '메모 수정', '중복 없이 수정 저장 정상 동작')
    # 320px 중복 안내 넘침 없음
    p8.set_viewport_size({'width': 320, 'height': 640})
    p8.click('[data-act="openAddItem"]')
    p8.wait_for_selector('#addName', timeout=5000)
    p8.fill('#addName', '공백 테스트 품목')
    p8.wait_for_timeout(100)
    ov8 = p8.evaluate("() => { const s = document.querySelector('.sheet'); const b = document.getElementById('addDupBox'); return {sheet: s.scrollWidth - s.clientWidth, box: b.scrollWidth - b.clientWidth, doc: document.documentElement.scrollWidth - window.innerWidth}; }")
    t.ok(ov8['sheet'] <= 0 and ov8['box'] <= 0 and ov8['doc'] <= 0, '320px 중복 안내 박스 가로 넘침 0 ' + str(ov8))
    p8.click('.sheet [data-act="closeSheet"]')
    t.ok(len(errs8) == 0 and len(cerrs8) == 0, 'S20 콘솔/페이지 오류 0 ' + str(cerrs8[:3]) + str(errs8[:3]))
    ctx8.close()

    # ── S21. 홈 🖨️ 출력 버튼 · 출력 선택 시트 · A4 인쇄/PDF · 현재 재고 목록 CSV (2026-12-31) ──
    print('== [21] 홈 출력 버튼 · 출력 선택 시트 · A4 인쇄/PDF · 현재 재고 목록 CSV ==')
    import csv as csvmod, io
    mock9 = MockStockApi(email='himiki@haebollag.com', today=TODAY)
    seed9 = [
        {'name': '뾱뾱이 탐험대', 'category': '완제품', 'unit': '개', 'qty': 10, 'avg': 1000, 'baseCost': 1200, 'accountingType': '자산', 'location': 'A선반', 'note': '테스트'},
        {'name': '마이산이 아니야', 'category': '완제품', 'unit': '개', 'qty': 4, 'avg': 2000, 'baseCost': 0, 'accountingType': '자산'},
        {'name': 'PLA 필라멘트', 'category': '원자재', 'unit': 'g', 'qty': 500, 'avg': 10, 'baseCost': 0, 'accountingType': '자산'},
        {'name': '복사용지 A4', 'category': '사무', 'unit': '박스', 'qty': 4, 'avg': 5000, 'baseCost': 0, 'accountingType': '비회계'},
        {'name': '사무실 모니터', 'category': '사무', 'unit': '대', 'qty': 1, 'avg': 0, 'baseCost': 0, 'accountingType': '유형자산', 'acquiredDate': '2026-03-15', 'acquisitionCost': 350000, 'usefulLife': '5년', 'accumDepr': 120000},
        {'name': '보관될 품목', 'category': '기타', 'unit': '개', 'qty': 0, 'avg': 1000, 'baseCost': 0, 'accountingType': '자산'},
    ]
    ok9 = True
    for p9s in seed9:
        st9, _ = mock9.handle({'action': 'createItem', 'payload': p9s})
        ok9 = ok9 and st9 == 200
    # 위탁 3개 (사무실 7 · 위탁 3 · 총 10)
    st9w, _ = mock9.handle({'action': 'stockOut', 'payload': {'itemId': 'IT-0001', 'type': '위탁', 'qty': 3}})
    # 보관 1종 (재고 0 → 바로 보관)
    st9a, _ = mock9.handle({'action': 'archiveItem', 'payload': {'itemId': 'IT-0006'}})
    t.ok(ok9 and st9w == 200 and st9a == 200 and len([x for x in mock9.items if x['status'] == 'active']) == 5 and len([x for x in mock9.items if x['status'] == 'archived']) == 1,
         'S21 모의 데이터 준비 (활성 5종 · 보관 1종 · IT-0001 위탁 3)')
    arch_id9 = [x['id'] for x in mock9.items if x['status'] == 'archived'][0]
    ctx9 = browser.new_context(viewport={'width': 390, 'height': 844}, color_scheme='light')
    p9 = ctx9.new_page()
    errs9, cerrs9 = [], []
    p9.on('pageerror', lambda e: errs9.append(str(e)))
    p9.on('console', lambda m: cerrs9.append(m.text) if m.type == 'error' else None)
    p9.route('**/api', make_route(mock9, {'abort': False}))
    p9.goto(BASE + '/', wait_until='domcontentloaded')
    wait_loaded(p9)
    p9.evaluate("() => { window.__printCalls = 0; window.print = function(){ window.__printCalls++; }; }")
    t.ok(p9.inner_text('#heroInventory').strip() == '₩25,000' and '품목 5종' in p9.inner_text('.hero-sub'), 'S21 홈: 활성 5종 · 재고자산 ₩25,000 (보관 제외): ' + p9.inner_text('#heroInventory').strip() + ' / ' + p9.inner_text('.hero-sub'))

    # S21-1 홈 화면 🖨️ 출력 버튼 노출 · 배치 · 390/320 가로 넘침 0
    t.ok(p9.locator('.addrow #archiveBtn').count() == 1 and p9.locator('.addrow #exportBtn').count() == 1 and p9.locator('.addrow .add-item-btn').count() == 1,
         '홈 상단 .addrow 안 보관함 · 🖨️ 출력 · + 품목 추가 3버튼 공존')
    t.ok(p9.locator('#exportBtn').is_visible() and p9.inner_text('#exportBtn').strip() == '🖨️ 출력', '홈 🖨️ 출력 버튼 표시: ' + p9.inner_text('#exportBtn').strip())
    t.ok(p9.locator('#exportBtn').get_attribute('data-act') == 'openExport' and p9.locator('#exportBtn').get_attribute('aria-haspopup') == 'dialog', '🖨️ 출력 버튼 접근성(openExport · aria-haspopup=dialog)')
    geo9 = p9.evaluate("""() => { const r = document.getElementById('exportBtn').getBoundingClientRect(); const a = document.getElementById('archiveBtn').getBoundingClientRect(); const b = document.querySelector('.addrow .add-item-btn').getBoundingClientRect(); return {vw: window.innerWidth, right: Math.round(r.right), left: Math.round(r.left), w: Math.round(r.width), h: Math.round(r.height), rowTopA: Math.round(a.top), rowTopR: Math.round(r.top), rowTopB: Math.round(b.top), doc: document.documentElement.scrollWidth - window.innerWidth, aRight: Math.round(a.right)}; }""")
    t.ok(geo9['right'] <= geo9['vw'] and geo9['h'] >= 34 and max(geo9['rowTopA'], geo9['rowTopR'], geo9['rowTopB']) - min(geo9['rowTopA'], geo9['rowTopR'], geo9['rowTopB']) <= 2 and geo9['aRight'] <= geo9['left'],
         '390px: 보관함·출력·+ 품목 추가 한 줄 배치(상단 차이 ≤2px) · 화면 안 · 터치 높이 ≥34px ' + str(geo9))
    t.ok(geo9['doc'] <= 0, '390px 홈: 출력 버튼 포함 가로 넘침 0 ' + str(geo9['doc']))
    p9.wait_for_timeout(150)
    p9.screenshot(path=os.path.join(PREVIEW, 'local_17_home_export_btn_390x844.png'))

    # S21-2 출력 선택 시트 — 두 옵션 크고 명확
    p9.click('#exportBtn')
    p9.wait_for_selector('#exportSheet', timeout=5000)
    sh9 = p9.inner_text('.sheet')
    t.ok('재고 출력' in sh9 and '재고 현황표 인쇄 / PDF' in sh9 and '현재 재고 목록 CSV' in sh9, '출력 선택 시트: 제목 · 두 옵션 문구 ' + sh9.replace('\n', ' | ')[:200])
    t.ok('활성 품목 5종' in sh9 and '보관 1종' in sh9, '출력 선택 시트: 활성 5종 · 보관 1종 제외 안내')
    t.ok(p9.locator('#exportSheet .export-opt').count() == 2 and p9.locator('#optPrintStock').inner_text().strip().startswith('🖨️ 재고 현황표 인쇄 / PDF') and p9.locator('#optStockCsv').inner_text().strip().startswith('📥 현재 재고 목록 CSV'),
         '출력 선택 시트: 옵션 버튼 2개 · 🖨️ 재고 현황표 인쇄 / PDF · 📥 현재 재고 목록 CSV')
    opt9 = p9.evaluate("""() => { const a = document.getElementById('optPrintStock').getBoundingClientRect(); const b = document.getElementById('optStockCsv').getBoundingClientRect(); const s = document.querySelector('.sheet'); return {aH: Math.round(a.height), bH: Math.round(b.height), aW: Math.round(a.width), bW: Math.round(b.width), sheetOver: s.scrollWidth - s.clientWidth, doc: document.documentElement.scrollWidth - window.innerWidth}; }""")
    t.ok(opt9['aH'] >= 56 and opt9['bH'] >= 56 and opt9['sheetOver'] <= 0 and opt9['doc'] <= 0, '390px 출력 선택 시트: 옵션 버튼 터치 높이 ≥56px · 가로 넘침 0 ' + str(opt9))
    t.ok(not p9.locator('#fabAdd').is_visible(), '출력 선택 시트 열림 중 FAB 숨김')
    p9.wait_for_timeout(250)
    p9.screenshot(path=os.path.join(PREVIEW, 'local_18_export_sheet_390x844.png'))

    # S21-3 재고 현황표 인쇄 / PDF — 인쇄용 DOM 생성(보관 제외 · 합계 · 창고별 수량 · print CSS)
    t.ok(p9.evaluate("() => getComputedStyle(document.getElementById('printArea')).display") == 'none', '화면 미디어: #printArea 숨김(display:none)')
    p9.click('#optPrintStock')
    p9.wait_for_function("() => document.getElementById('sheetRoot').innerHTML === ''", timeout=5000)
    t.ok(p9.evaluate('() => window.__printCalls') == 1, '재고 현황표 인쇄 클릭 → window.print() 1회 호출')
    t.ok(p9.locator('#printArea tr[data-item]').count() == 5, '인쇄 DOM: 활성 품목 5행 (보관 1종 제외)')
    pa_txt = p9.text_content('#printArea') or ''
    t.ok('뾱뾱이 탐험대' in pa_txt and '마이산이 아니야' in pa_txt and 'PLA 필라멘트' in pa_txt and '복사용지 A4' in pa_txt and '사무실 모니터' in pa_txt and '보관될 품목' not in pa_txt and p9.locator(f'#printArea tr[data-item="{arch_id9}"]').count() == 0,
         '인쇄 DOM: 활성 품목만 포함 · 보관 품목 제외')
    ths9 = [x.strip() for x in p9.locator('#printArea .pa-table thead th').all_inner_texts()]
    t.ok(ths9 == ['ID', '품목명', '카테고리', '회계구분', '사무실', '위탁', '총재고', '단위', '기준원가', '재고금액'], '인쇄 DOM 표 헤더 10컬럼: ' + str(ths9))
    row9 = p9.evaluate("""() => { const tr = document.querySelector('#printArea tr[data-item=\"IT-0001\"]'); const c = [...tr.querySelectorAll('td')].map(x => x.textContent.trim()); return c; }""")
    t.ok(row9 == ['IT-0001', '뾱뾱이 탐험대', '완제품', '재고', '7', '3', '10', '개', '1,200', '12,000'], '인쇄 DOM IT-0001 행: 사무실 7 · 위탁 3 · 총 10 · 단위 개 · 기준원가 1,200 · 재고금액 12,000 ' + str(row9))
    row9b = p9.evaluate("""() => { const tr = document.querySelector('#printArea tr[data-item=\"IT-0004\"]'); return [...tr.querySelectorAll('td')].map(x => x.textContent.trim()); }""")
    t.ok(row9b[3] == '비회계' and row9b[9] == '—', '인쇄 DOM 비회계 행: 회계구분 비회계 · 재고금액 — ' + str(row9b))
    row9c = p9.evaluate("""() => { const tr = document.querySelector('#printArea tr[data-item=\"IT-0005\"]'); return [...tr.querySelectorAll('td')].map(x => x.textContent.trim()); }""")
    t.ok(row9c[3] == '유형자산' and row9c[9] == '—', '인쇄 DOM 유형자산 행: 회계구분 유형자산 · 재고금액 — ' + str(row9c))
    tot9 = {
        'office': (p9.text_content('#printArea .pa-sum-office') or '').strip(), 'consign': (p9.text_content('#printArea .pa-sum-consign') or '').strip(),
        'qty': (p9.text_content('#printArea .pa-sum-qty') or '').strip(), 'value': (p9.text_content('#printArea .pa-sum-value') or '').strip(),
        'label': (p9.text_content('#printArea tr.pa-total td') or '').strip(),
    }
    t.ok(tot9['office'] == '516' and tot9['consign'] == '3' and tot9['qty'] == '519' and tot9['value'] == '₩25,000' and tot9['label'] == '합계 (5종)',
         '인쇄 DOM 합계 행: 사무실 516 · 위탁 3 · 총 519 · 재고금액 ₩25,000 · 합계 (5종) ' + str(tot9))
    t.ok('총 품목 5종' in pa_txt and '총 재고금액 ₩25,000' in pa_txt and '보관 제외 1종' in pa_txt and '기준일시' in pa_txt and '해볼락 재고 현황표' in pa_txt,
         '인쇄 DOM 머리말: 제목 · 총 품목 5종 · 총 재고금액 ₩25,000 · 보관 제외 1종 · 기준일시')
    # 인쇄 미디어 CSS 적용 확인 + PDF/PNG 미리보기 저장
    p9.emulate_media(media='print')
    pr9 = p9.evaluate("""() => ({ pa: getComputedStyle(document.getElementById('printArea')).display, app: getComputedStyle(document.getElementById('app')).display, bg: getComputedStyle(document.body).backgroundColor, paW: Math.round(document.getElementById('printArea').getBoundingClientRect().width), vw: window.innerWidth })""")
    t.ok(pr9['pa'] == 'block' and pr9['app'] == 'none' and pr9['paW'] > 0 and not p9.locator('.tabbar').is_visible() and not p9.locator('.topbar').is_visible(),
         '인쇄 미디어: #printArea block · 앱(헤더·탭·카드) 숨김 ' + str(pr9))
    p9.emulate_media(media='screen')
    p9.click('#exportBtn')
    p9.wait_for_selector('#exportSheet', timeout=5000)
    p9.click('#optPrintStock')
    p9.wait_for_function("() => document.getElementById('sheetRoot').innerHTML === ''", timeout=5000)
    p9.emulate_media(media='print')
    p9.set_viewport_size({'width': 1122, 'height': 793})
    p9.wait_for_timeout(150)
    p9.screenshot(path=os.path.join(PREVIEW, 'local_19_print_preview.png'))
    pdf_path9 = os.path.join(PREVIEW, 'local_19_print_preview.pdf')
    p9.pdf(path=pdf_path9, format='A4', landscape=True, print_background=True)
    t.ok(os.path.exists(pdf_path9) and os.path.getsize(pdf_path9) > 5000, 'A4 가로 인쇄 미리보기 PDF 저장 ' + pdf_path9 + ' (' + str(os.path.getsize(pdf_path9) if os.path.exists(pdf_path9) else 0) + ' bytes)')
    p9.emulate_media(media='screen')
    p9.set_viewport_size({'width': 390, 'height': 844})
    p9.wait_for_timeout(100)
    t.ok(p9.evaluate('() => window.__printCalls') == 2, '인쇄 버튼 두 번째 클릭 → window.print() 누적 2회')

    # S21-4 현재 재고 목록 CSV — UTF-8 BOM · 컬럼 · 보관 제외 · 행 수 · 파일명
    p9.click('#exportBtn')
    p9.wait_for_selector('#exportSheet', timeout=5000)
    with p9.expect_download() as dl9:
        p9.click('#optStockCsv')
    d9 = dl9.value
    csv_path9 = os.path.join('/workspace/tmp', 'stock_test_current_csv.csv')
    d9.save_as(csv_path9)
    raw9 = open(csv_path9, 'rb').read()
    t.ok(raw9.startswith(b'\xef\xbb\xbf'), '현재 재고 CSV: UTF-8 BOM')
    t.ok(d9.suggested_filename == f'해볼락_현재재고_{TODAY}.csv', '현재 재고 CSV 파일명 해볼락_현재재고_YYYY-MM-DD.csv: ' + d9.suggested_filename)
    rows9 = list(csvmod.reader(io.StringIO(raw9.decode('utf-8-sig'))))
    rows9 = [r for r in rows9 if any(c.strip() for c in r)]
    t.ok(rows9[0] == ['ID', '품목명', '카테고리', '회계구분', '단위', '사무실', '위탁', '총재고', '기준원가', '재고금액', '보관위치', '메모'], '현재 재고 CSV 헤더 12컬럼(보관위치·메모 포함): ' + str(rows9[0]))
    t.ok(len(rows9) - 1 == 5, '현재 재고 CSV 데이터 행 수 = 활성 5종 (헤더 제외): ' + str(len(rows9) - 1))
    ids9 = [r[0] for r in rows9[1:]]
    t.ok(arch_id9 not in ids9 and sorted(ids9) == ['IT-0001', 'IT-0002', 'IT-0003', 'IT-0004', 'IT-0005'], '현재 재고 CSV: 활성 품목만 · 보관 품목 제외 ' + str(ids9))
    r1_9 = [r for r in rows9[1:] if r[0] == 'IT-0001'][0]
    t.ok(r1_9 == ['IT-0001', '뾱뾱이 탐험대', '완제품', '재고', '개', '7', '3', '10', '1200', '12000', 'A선반', '테스트'], '현재 재고 CSV IT-0001 행(회계구분 라벨 재고 · 사무실 7 · 위탁 3 · 총 10 · 기준원가 1200 · 재고금액 12000): ' + str(r1_9))
    r4_9 = [r for r in rows9[1:] if r[0] == 'IT-0004'][0]
    t.ok(r4_9[2] == '사무' and r4_9[3] == '비회계' and r4_9[9] == '0', '현재 재고 CSV 비회계 행: 카테고리 사무 · 비회계 · 재고금액 0 ' + str(r4_9))
    t.ok([r[0] for r in rows9[1:]] == ['IT-0002', 'IT-0001', 'IT-0003', 'IT-0004', 'IT-0005'], '현재 재고 CSV 정렬: 카테고리 순 → 품목명 순 (완제품 마이산→뾱뾱이 · 원자재 · 사무) ' + str([r[0] for r in rows9[1:]]))
    t.ok('현재 재고 목록 CSV를 내려받았어요 (5종)' in toast_text(p9), 'CSV 내려받기 완료 토스트: ' + toast_text(p9))
    t.ok(p9.locator('#sheetRoot .sheet').count() == 0, 'CSV 내려받은 뒤 출력 선택 시트 닫힘')

    # S21-5 월말 정산 탭: 기존 4숫자 복사 · 전체 CSV 다운로드만 (중복 출력 블록 없음)
    click_act(p9, 'switchView', data_view='monthly')
    t.ok(p9.locator('[data-act="copy4"]').count() == 1 and p9.locator('[data-act="downloadCsv"]').count() == 1, '월말 정산 탭: 4숫자 복사 · 전체 CSV 다운로드 유지')
    t.ok(p9.locator('#stockOutBox').count() == 0 and p9.locator('[data-act="printStock"]').count() == 0 and p9.locator('[data-act="downloadStockCsv"]').count() == 0 and '재고 현황표 인쇄' not in p9.inner_text('.main'),
         '월말 정산 탭: 중복된 현재 재고 출력 블록 없음 (진입점은 홈 🖨️ 출력)')
    t.ok(p9.locator('#exportBtn').count() == 0, '월말 정산 탭에는 홈 출력 버튼 없음')
    click_act(p9, 'switchView', data_view='home')
    t.ok(p9.locator('#exportBtn').is_visible(), '홈 복귀 → 🖨️ 출력 버튼 표시')

    # S21-6 320px 좁은 화면: 버튼 한 줄/줄바꿈 안에서 가로 넘침 0 · 시트 넘침 0
    p9.set_viewport_size({'width': 320, 'height': 640})
    p9.wait_for_timeout(150)
    ov9 = p9.evaluate("""() => { const r = document.getElementById('exportBtn').getBoundingClientRect(); const a = document.getElementById('archiveBtn').getBoundingClientRect(); const b = document.querySelector('.addrow .add-item-btn').getBoundingClientRect(); const vw = window.innerWidth; return {doc: document.documentElement.scrollWidth - vw, vw, maxRight: Math.round(Math.max(r.right, a.right, b.right)), h: Math.round(r.height), aTop: Math.round(a.top), rTop: Math.round(r.top), bTop: Math.round(b.top)}; }""")
    t.ok(ov9['doc'] <= 0 and ov9['maxRight'] <= ov9['vw'] and ov9['h'] >= 30, '320px 홈: 출력 버튼 포함 가로 넘침 0 · 화면 안 · 터치 높이 ≥30px ' + str(ov9))
    p9.click('#exportBtn')
    p9.wait_for_selector('#exportSheet', timeout=5000)
    ov9b = p9.evaluate("""() => { const s = document.querySelector('.sheet'); const o = document.getElementById('exportSheet'); return {doc: document.documentElement.scrollWidth - window.innerWidth, sheet: s.scrollWidth - s.clientWidth, box: o.scrollWidth - o.clientWidth}; }""")
    t.ok(ov9b['doc'] <= 0 and ov9b['sheet'] <= 0 and ov9b['box'] <= 0, '320px 출력 선택 시트: 가로 넘침 0 ' + str(ov9b))
    p9.click('.sheet [data-act="closeSheet"]')
    p9.wait_for_timeout(100)

    # 다크모드에서도 출력 버튼 · 시트 표시
    ctx9d = browser.new_context(viewport={'width': 390, 'height': 844}, color_scheme='dark')
    p9d = ctx9d.new_page()
    p9d.route('**/api', make_route(mock9, {'abort': False}))
    p9d.goto(BASE + '/', wait_until='domcontentloaded')
    wait_loaded(p9d)
    t.ok(p9d.locator('#exportBtn').is_visible() and p9d.inner_text('#exportBtn').strip() == '🖨️ 출력', '다크모드: 홈 🖨️ 출력 버튼 표시')
    p9d.click('#exportBtn')
    p9d.wait_for_selector('#exportSheet', timeout=5000)
    t.ok(p9d.locator('#exportSheet .export-opt').count() == 2, '다크모드: 출력 선택 시트 옵션 2개')
    sw9d, iw9d = p9d.evaluate('() => [document.documentElement.scrollWidth, window.innerWidth]')
    t.ok(sw9d <= iw9d, f'다크모드 390px 가로 넘침 0 ({sw9d} <= {iw9d})')
    ctx9d.close()
    t.ok(len(errs9) == 0 and len(cerrs9) == 0, 'S21 콘솔/페이지 오류 0 ' + str(cerrs9[:3]) + str(errs9[:3]))
    ctx9.close()

    browser.close()

srv.shutdown()
print(f'\n=== RESULT: {t.p} PASS / {t.f} FAIL ===')
if t.fails:
    for f in t.fails:
        print(' -', f)
sys.exit(1 if t.f else 0)
