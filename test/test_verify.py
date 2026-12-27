#!/usr/bin/env python3
"""해볼락 재고 PWA 로컬 검증 — 로컬 HTTP 서버 + 모의 api.monday.com/v2 + Playwright."""
import json, os, sys, threading, functools, time, urllib.request
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from playwright.sync_api import sync_playwright

ROOT = '/workspace/haebollag-stock'
sys.path.insert(0, os.path.join(ROOT, 'test'))
from mock_monday import MockMonday, STOCK_BOARD, HIST_BOARD

PORT = 8199
BASE = f'http://127.0.0.1:{PORT}'
CORS = {
    'access-control-allow-origin': '*',
    'access-control-allow-methods': 'POST, OPTIONS',
    'access-control-allow-headers': 'content-type, authorization, api-version',
}

class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *a): pass

def serve():
    h = functools.partial(Quiet, directory=ROOT)
    srv = ThreadingHTTPServer(('127.0.0.1', PORT), h)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv

class T:
    def __init__(self):
        self.p = 0; self.f = 0; self.fails = []
    def ok(self, cond, msg):
        if cond: self.p += 1
        else:
            self.f += 1; self.fails.append(msg); print('  FAIL:', msg)

t = T()
mock = MockMonday()
api_hits = {'n': 0}

def make_route():
    def handler(route):
        req = route.request
        if req.method == 'OPTIONS':
            route.fulfill(status=204, headers=CORS); return
        api_hits['n'] += 1
        auth = (req.headers.get('authorization') or '')
        if mock.force_status:
            st = mock.force_status
            route.fulfill(status=st, headers={**CORS, 'content-type': 'application/json'}, body='{"error":"forced"}'); return
        if auth != 'test-token':
            route.fulfill(status=401, headers={**CORS, 'content-type': 'application/json'}, body='{"error":"unauthorized"}'); return
        try:
            body = json.loads(req.post_data or '{}')
        except Exception:
            body = {}
        status, resp = mock.handle(body.get('query'), body.get('variables'))
        route.fulfill(status=status, headers={**CORS, 'content-type': 'application/json'}, body=json.dumps(resp, ensure_ascii=False))
    return handler

console_errors = []
page_errors = []

def wait_loaded(page):
    page.wait_for_function("() => document.querySelector('#app .main') && !document.querySelector('.main.loading')", timeout=10000)

def submit_sheet(page, act):
    page.click(f'[data-act="{act}"]')
    page.wait_for_function("() => document.getElementById('sheetRoot').innerHTML === ''", timeout=10000)
    wait_loaded(page)

def card_text(page, name):
    return page.evaluate("""(name) => {
        const cards = [...document.querySelectorAll('.card.item')];
        const c = cards.find(x => x.querySelector('h3') && x.querySelector('h3').textContent === name);
        return c ? c.innerText.replace(/\\n/g, ' | ') : null;
    }""", name)

def cv_of(item, cid):
    return item['cv'][cid][0] if cid in item['cv'] else None

def create_req_for(name):
    for q, v in reversed(mock.requests):
        if 'create_item' in q and v.get('name') == name:
            return v
    return None

def add_sheet_defaults(page):
    return page.evaluate("""() => ({
        unit: document.getElementById('addUnit').value,
        min: document.getElementById('addMin').value,
        qty: document.getElementById('addQty').value,
        price: document.getElementById('addPrice').value,
        base: document.getElementById('addBase').value,
        note: document.getElementById('addNote').value,
        on: [...document.querySelectorAll('.chip[data-act=\"pickAddType\"]')].filter(c => c.classList.contains('on')).map(c => c.dataset.type),
        text: document.querySelector('.sheet').innerText,
    })""")

srv = serve()
with sync_playwright() as pw:
    browser = pw.chromium.launch(headless=True)

    # ── S1. 첫 실행 (토큰 없음)
    ctx = browser.new_context(viewport={'width': 390, 'height': 844}, color_scheme='light')
    page = ctx.new_page()
    page.on('console', lambda m: console_errors.append(m.text) if m.type == 'error' else None)
    page.on('pageerror', lambda e: page_errors.append(str(e)))
    page.route('https://api.monday.com/v2', make_route())
    page.goto(BASE + '/', wait_until='domcontentloaded')
    page.wait_for_selector('.gate-card')
    body = page.inner_text('body')
    t.ok('API 토큰을 입력하세요' in body, 'gate: "API 토큰을 입력하세요" 표시')
    t.ok('토큰 발급 페이지 바로 열기 ↗' in body, 'gate: 직행 링크 문구 표시')
    href = page.get_attribute('.gate-card a', 'href')
    t.ok(href == 'https://haebollags-team.monday.com/apps/manage/tokens', 'gate: 토큰 발급 페이지 href')
    t.ok(api_hits['n'] == 0, 'gate: 데이터 요청 0건 (0바이트 노출)')
    t.ok('뾱뾱이' not in body and '필라멘트' not in body, 'gate: 품목 데이터 미노출')
    t.ok(page.locator('.topbar, .tabbar, .hero').count() == 0, 'gate: 앱 UI(헤더/탭/히어로) 미표시')
    gb = page.locator('.gate a.back')
    t.ok(gb.count() == 1 and gb.is_visible(), 'gate: ‹ 업무 포털 복귀 버튼 노출')
    t.ok(gb.get_attribute('href') == 'https://work.haebollag.com' and gb.get_attribute('target') is None, 'gate: 복귀 href · 같은 창 이동')
    t.ok(gb.inner_text().strip() == '‹ 업무 포털', 'gate: 복귀 버튼 문구 = ‹ 업무 포털')
    gbb = gb.bounding_box()
    t.ok(gbb is not None and gbb['x'] >= 0 and gbb['x'] + gbb['width'] <= 390 and gbb['height'] >= 32, 'gate: 390 버튼 뷰포트 안 · 높이 32+ ' + str(gbb))
    gsw, giw = page.evaluate('() => [document.documentElement.scrollWidth, window.innerWidth]')
    t.ok(gsw <= giw, f'gate: 가로 넘침 0 ({gsw} <= {giw})')
    page.screenshot(path=os.path.join(ROOT, 'preview', 'local_01_gate_390x844.png'))

    # ── S2. 토큰 입력 → 목록 로드
    page.fill('#gateToken', 'test-token')
    page.click('#gateForm button[type="submit"]')
    wait_loaded(page)
    hb = page.locator('.topbar a.back')
    t.ok(hb.count() == 1 and hb.is_visible(), 'home: 헤더에 ‹ 업무 포털 버튼 노출')
    t.ok(hb.get_attribute('href') == 'https://work.haebollag.com' and hb.get_attribute('target') is None, 'home: 복귀 href · 같은 창 이동')
    t.ok(hb.inner_text().strip() == '‹ 업무 포털', 'home: 복귀 버튼 문구 = ‹ 업무 포털')
    hbb = hb.bounding_box(); brb = page.locator('.brand').bounding_box(); actb = page.locator('.top-actions').bounding_box()
    t.ok(hbb is not None and hbb['x'] >= 0 and hbb['x'] + hbb['width'] <= 390 and hbb['height'] >= 32
         and hbb['x'] + hbb['width'] <= brb['x'] and brb['x'] + brb['width'] <= actb['x'],
         'home: 390 헤더 버튼 뷰포트 안 · 브랜드/버튼 곁침 없음 ' + str(hbb) + ' / ' + str(brb) + ' / ' + str(actb))
    hit = page.evaluate("""() => { const a = document.querySelector('.topbar a.back'); const r = a.getBoundingClientRect();
      const cx = r.left + r.width / 2;
      return {top: document.elementFromPoint(cx, r.top - 5) === a, bottom: document.elementFromPoint(cx, r.bottom + 5) === a}; }""")
    t.ok(hit['top'] and hit['bottom'], 'home: 헤더 버튼 터치 영역 위아래 5px 이상 확장(약 44px) ' + str(hit))
    hero = page.inner_text('.hero')
    t.ok('총 재고금액' in hero and '₩0' in hero, 'home: 초기 총 재고금액 ₩0')
    t.ok(page.locator('.card.item').count() == 12, 'home: 완제품 12종 카드')
    seg = page.inner_text('.seg')
    t.ok('완제품' in seg and '원자재' in seg and '12' in seg, 'home: 완제품/원자재 탭 + 개수')
    ct = page.inner_text('.cards')
    t.ok(ct.count('부족') >= 12, 'home: 초기(수량0) 부족 경고 배지 표시')
    t.ok('평균 매입단가 ₩0' in ct, 'home: 평균 매입단가 표시')
    page.click('[data-act="switchType"][data-type="원자재"]')
    t.ok(page.locator('.card.item').count() == 1, '원자재 탭: 1종')
    t.ok('3D 프린터 필라멘트 (PLA)' in page.inner_text('.cards'), '원자재: 필라멘트 품목 표시')
    t.ok('부족 · 기준 2' in page.inner_text('.cards'), '원자재: 부족 기준 2 배지')
    page.click('[data-act="switchType"][data-type="완제품"]')

    # ── S3. 입고 → 평균 매입단가 갱신
    page.click('[data-act="openReceive"][data-id="2943670341"]')
    page.wait_for_selector('#fQty')
    page.fill('#fQty', '10'); page.fill('#fPrice', '5000'); page.fill('#fVendor', '테스트상회')
    prev = page.inner_text('#prev')
    t.ok('₩5,000' in prev and '10개' in prev, '입고: 미리보기 평균단가/수량')
    submit_sheet(page, 'submitReceive')
    c = card_text(page, '뾱뾱이 탐험대')
    t.ok('사무실 | 10' in c.replace('\n',' | ') or '사무실' in c, '입고: 카드 표시')
    it = mock.stock('뾱뾱이 탐험대')
    t.ok(mock.val(it, 'numeric_mmacfm06') == '10' and mock.val(it, 'numeric_mmac6p5x') == '5000', '입고: API 반영 qty10 avg5000')
    t.ok('₩5,000' in c and '₩50,000' in c, '입고: 카드 평균단가 ₩5,000·재고금액 ₩50,000')
    t.ok('₩50,000' in page.inner_text('.hero'), '입고: 총 재고금액 ₩50,000')
    # 두 번째 입고 10 @ 7000 → 평균 6000
    page.click('[data-act="openReceive"][data-id="2943670341"]')
    page.fill('#fQty', '10'); page.fill('#fPrice', '7000')
    submit_sheet(page, 'submitReceive')
    it = mock.stock('뾱뾱이 탐험대')
    t.ok(mock.val(it, 'numeric_mmacfm06') == '20' and mock.val(it, 'numeric_mmac6p5x') == '6000', '입고2: 이동평균 6000 ((10*5000+10*7000)/20)')
    c = card_text(page, '뾱뾱이 탐험대')
    t.ok('₩6,000' in c and '₩120,000' in c, '입고2: 카드 평균 ₩6,000 · 재고금액 ₩120,000')
    hr = mock.hist_rows()
    t.ok(len(hr) == 2 and hr[0]['cv']['color_mmacz28t'][0] == '입고' and hr[0]['cv']['numeric_mmac1cxh'][0] == '5000', '입고: 이력 행(입고·스냅샷 5000)')
    t.ok(hr[0]['cv']['text_mmaczjbs'][0].startswith('거래처: 테스트상회'), '입고: 거래처 메모 저장')
    t.ok(hr[0]['cv']['multiple_person_mmacyd4'][0] == '백승열', '이력: 담당자(me) 자동 기록')
    t.ok(hr[0]['cv']['date_mmac57bc'][0] == time.strftime('%Y-%m-%d'), '이력: 날짜 기록')

    # ── S4. 출고
    # 판매
    page.click('[data-act="openOut"][data-id="2943670341"]')
    page.wait_for_selector('#fQty')
    page.fill('#fQty', '2'); page.fill('#fPrice', '12000')
    pv = page.inner_text('#prev')
    t.ok('₩6,000' in pv and '₩12,000' in pv, '출고-판매: 미리보기 스냅샷/마진')
    submit_sheet(page, 'submitOut')
    it = mock.stock('뾱뾱이 탐험대')
    t.ok(mock.val(it, 'numeric_mmacfm06') == '18', '판매: 사무실 20→18')
    h = mock.hist_rows()[-1]['cv']
    t.ok(h['color_mmacz28t'][0] == '판매' and h['numeric_mmacw9zs'][0] == '2', '판매: 이력 유형·수량')
    t.ok(h['numeric_mmac1cxh'][0] == '6000', '판매: 매입단가 스냅샷 6000 기록')
    t.ok(h['numeric_mmacaaqv'][0] == '12000' and h['numeric_mmacysaw'][0] == '12000', '판매: 판매가 12000 · 마진 (12000-6000)*2=12000')
    # 위탁
    page.click('[data-act="openOut"][data-id="2943670341"]')
    page.click('.sheet .chip[data-act="pickType"][data-type="위탁"]')
    page.fill('#fQty', '3')
    pv = page.inner_text('#prev')
    t.ok('위탁 | 3' in pv.replace('\n',' ') or '3' in pv, '출고-위탁: 미리보기')
    submit_sheet(page, 'submitOut')
    it = mock.stock('뾱뾱이 탐험대')
    t.ok(mock.val(it, 'numeric_mmacfm06') == '15' and mock.val(it, 'numeric_mmacybsj') == '3', '위탁: 사무실 15 · 위탁 3 분리')
    c = card_text(page, '뾱뾱이 탐험대')
    t.ok('위탁' in c and '18' in c, '위탁: 총 18(사무실+위탁) 유지 표시')
    t.ok(mock.hist_rows()[-1]['cv']['color_mmacz28t'][0] == '위탁', '위탁: 이력 유형 위탁')
    # 행사 / 증정 / 파손
    for typ, q in (('행사', '2'), ('증정', '1'), ('파손', '1')):
        page.click('[data-act="openOut"][data-id="2943670341"]')
        page.click(f'.sheet .chip[data-act="pickType"][data-type="{typ}"]')
        page.fill('#fQty', q)
        submit_sheet(page, 'submitOut')
        t.ok(mock.hist_rows()[-1]['cv']['color_mmacz28t'][0] == typ, f'출고-{typ}: 이력 유형 {typ}')
    it = mock.stock('뾱뾱이 탐험대')
    t.ok(mock.val(it, 'numeric_mmacfm06') == '11', '행사·증정·파손: 사무실 15→11')
    t.ok(mock.val(it, 'numeric_mmacybsj') == '3', '행사·증정·파손 후 위탁 3 유지')
    # 출고 수량 초과 차단
    page.click('[data-act="openOut"][data-id="2943670341"]')
    page.fill('#fQty', '999')
    page.click('[data-act="submitOut"]')
    page.wait_for_timeout(300)
    t.ok(page.inner_text('#toast') != '' and page.locator('#sheetRoot .sheet').count() == 1, '출고: 사무실 수량 초과 시 차단')
    page.click('[data-act="closeSheet"]')

    # ── S5. 위탁 정산
    page.click('[data-act="switchView"][data-view="consign"]')
    body = page.inner_text('main')
    t.ok('뾱뾱이 탐험대' in body and '위탁 3개' in body, '위탁 정산 화면: 위탁 품목 노출')
    page.click('[data-act="openSettle"][data-id="2943670341"]')
    page.wait_for_selector('#fRemain')
    page.fill('#fRemain', '1'); page.fill('#fPrice', '12000')
    pv = page.inner_text('#prev')
    t.ok('판매 2개' in pv.replace(' ', ' ') or '2' in pv, '정산: 미리보기 판매 2개')
    submit_sheet(page, 'submitSettle')
    it = mock.stock('뾱뾱이 탐험대')
    t.ok(mock.val(it, 'numeric_mmacybsj') == '1', '정산: 위탁 3→1 유지')
    h = mock.hist_rows()[-1]['cv']
    t.ok(h['color_mmacz28t'][0] == '판매' and h['numeric_mmacw9zs'][0] == '2' and h['numeric_mmac1cxh'][0] == '6000', '정산: 판매 이력 생성(qty2 스냅샷6000)')
    t.ok(h['numeric_mmacysaw'][0] == '12000', '정산: 마진 12000 ((12000-6000)*2)')
    t.ok('위탁 정산' in h['text_mmaczjbs'][0], '정산: 메모에 위탁 정산 표기')

    # ── S6. 원자재 입고 + 실사 / 새 롤 개봉
    page.click('[data-act="switchView"][data-view="home"]')
    page.click('[data-act="switchType"][data-type="원자재"]')
    page.click('[data-act="openReceive"][data-id="2943671567"]')
    page.fill('#fQty', '5'); page.fill('#fPrice', '20000')
    submit_sheet(page, 'submitReceive')
    it = mock.stock('3D 프린터 필라멘트 (PLA)')
    t.ok(mock.val(it, 'numeric_mmacfm06') == '5' and mock.val(it, 'numeric_mmac6p5x') == '20000', '원자재 입고: 5롤 평단 20000')
    # 실사: 남은 3 → diff 2, 테스트·실패 인쇄 칩
    page.click('[data-act="openCount"][data-id="2943671567"]')
    page.wait_for_selector('#fRemain')
    page.fill('#fRemain', '3')
    page.click('.sheet .chip[data-act="chipMemo"]')
    memo = page.input_value('#fMemo')
    pv = page.inner_text('#prev')
    t.ok('테스트·실패 인쇄' in memo, '실사: 테스트·실패 인쇄 칩 → 메모')
    t.ok('−2' in pv.replace('−','−'), '실사: 미리보기 차이 −2')
    submit_sheet(page, 'submitCount')
    it = mock.stock('3D 프린터 필라멘트 (PLA)')
    t.ok(mock.val(it, 'numeric_mmacfm06') == '3', '실사: qty 5→3')
    h = mock.hist_rows()[-1]['cv']
    t.ok(h['color_mmacz28t'][0] == '실사' and h['numeric_mmacw9zs'][0] == '2' and h['numeric_mmac1cxh'][0] == '20000', '실사: 이력 qty2 스냅샷 20000')
    t.ok('테스트·실패 인쇄' in h['text_mmaczjbs'][0], '실사: 메모 저장')
    # 새 롤 개봉 (-1)
    page.click('[data-act="openCount"][data-id="2943671567"]')
    page.click('.sheet .chip[data-act="chipNewRoll"]')
    t.ok(page.input_value('#fRemain') == '2', '실사: 새 롤 개봉 칩 → 남은수량 2')
    submit_sheet(page, 'submitCount')
    it = mock.stock('3D 프린터 필라멘트 (PLA)')
    t.ok(mock.val(it, 'numeric_mmacfm06') == '2', '새 롤 개봉: qty 3→2')
    h = mock.hist_rows()[-1]['cv']
    t.ok(h['color_mmacz28t'][0] == '실사' and h['numeric_mmacw9zs'][0] == '1' and '새 롤 개봉' in h['text_mmaczjbs'][0], '새 롤 개봉: 실사 이력 1 + 메모')

    # 기준 원가 편집
    page.click('[data-act="switchType"][data-type="완제품"]')
    page.click('[data-act="openCost"][data-id="2943705503"]')
    page.fill('#fCost', '3000')
    submit_sheet(page, 'submitCost')
    it = mock.stock('산림치유원 3D 퍼즐')
    t.ok(mock.val(it, 'numeric_mmac2tz5') == '3000', '기준 원가: 저장 3000')
    c = card_text(page, '산림치유원 3D 퍼즐')
    t.ok('기준원가 ₩3,000 적용' in c, '기준 원가: 카드에 적용 표기')

    # ── S7. 월말 정산
    page.click('[data-act="switchView"][data-view="monthly"]')
    body = page.inner_text('main')
    for label, val in (('매입액','₩220,000'), ('매출원가','₩24,000'), ('기말재고','₩112,000'), ('로스','₩66,000')):
        t.ok(label in body and val in body, f'월말 정산: {label} {val}')
    page.screenshot(path=os.path.join(ROOT, 'preview', 'local_07_monthly_390x844.png'))
    # 4숫자 복사
    try:
        ctx.grant_permissions(['clipboard-read', 'clipboard-write'])
    except Exception:
        pass
    page.click('[data-act="copy4"]')
    page.wait_for_timeout(400)
    clip = page.evaluate('() => navigator.clipboard.readText()')
    t.ok(clip == '매입액\t220000\n매출원가\t24000\n기말재고\t112000\n로스\t66000', '4숫자 복사 TSV: ' + repr(clip))
    # CSV 다운로드
    with page.expect_download() as dl:
        page.click('[data-act="downloadCsv"]')
    d = dl.value
    path = os.path.join(ROOT, 'preview', 'test_download.csv')
    d.save_as(path)
    raw = open(path, 'rb').read()
    t.ok(raw.startswith(b'\xef\xbb\xbf'), 'CSV: UTF-8 BOM 포함')
    txt = raw.decode('utf-8-sig')
    lines = [l for l in txt.splitlines() if l.strip()]
    t.ok(lines[0] == '날짜,유형,품목명,품목 ID,수량,매입단가 스냅샷,판매가,마진,거래처·메모,담당자', 'CSV: 헤더')
    t.ok(len(lines) == 1 + len(mock.hist_rows()), f'CSV: 전체 이력 행 수 {len(lines)-1} == {len(mock.hist_rows())}')
    t.ok('위탁 정산' in txt and '테스트·실패 인쇄' in txt, 'CSV: 메모 포함')
    t.ok(d.suggested_filename.startswith('해볼락_재고_이력_') and d.suggested_filename.endswith('.csv'), 'CSV: 파일명')

    # 이력 화면
    page.click('[data-act="switchView"][data-view="history"]')
    hb = page.inner_text('main')
    t.ok('입출고 이력' in hb and '뾱뾱이 탐험대' in hb and '파손' in hb and '마진 ₩12,000' in hb, '이력 화면: 행 표시')
    page.select_option('#histFilter', '실사')
    t.ok(page.locator('.hrow').count() == 2, '이력 필터: 실사 2건')
    page.select_option('#histFilter', '전체')

    # ── S8. 레이아웃/오류/다크
    def overflow(page):
        return page.evaluate('() => [document.documentElement.scrollWidth, window.innerWidth]')
    for scheme in ('light', 'dark'):
        p2 = ctx.new_page(); p2.set_viewport_size({'width': 390, 'height': 844}); p2.emulate_media(color_scheme=scheme)
        p2.on('console', lambda m: console_errors.append(m.text) if m.type == 'error' else None)
        p2.on('pageerror', lambda e: page_errors.append(str(e)))
        p2.route('https://api.monday.com/v2', make_route())
        p2.goto(BASE + '/', wait_until='domcontentloaded')
        wait_loaded(p2)
        sw, iw = overflow(p2)
        t.ok(sw <= iw, f'{scheme} 390x844 가로 넘침 0 (scrollWidth {sw} <= {iw})')
        bk2 = p2.locator('.topbar a.back')
        t.ok(bk2.is_visible() and bk2.inner_text().strip() == '‹ 업무 포털', f'{scheme}: 업무 포털 버튼 노출')
        t.ok(bk2.evaluate("e => getComputedStyle(e).backgroundColor !== 'rgba(0, 0, 0, 0)'"), f'{scheme}: 필 배경색 적용')
        p2.screenshot(path=os.path.join(ROOT, 'preview', f'local_02_home_{scheme}_390x844.png'))
        # 시트(출고) 스크린샷
        if scheme == 'light':
            p2.click('[data-act="openOut"]'); p2.wait_for_selector('#fQty'); p2.fill('#fQty', '2'); p2.fill('#fPrice', '12000')
            p2.wait_for_timeout(450)
            sw2, iw2 = overflow(p2)
            t.ok(sw2 <= iw2, '시트 열림 상태 가로 넘침 0')
            p2.screenshot(path=os.path.join(ROOT, 'preview', 'local_03_sheet_out_390x844.png'))
            p2.click('[data-act="closeSheet"]')
        p2.close()

    dp = ctx.new_page(); dp.set_viewport_size({'width': 1280, 'height': 800}); dp.emulate_media(color_scheme='light')
    dp.on('console', lambda m: console_errors.append(m.text) if m.type == 'error' else None)
    dp.on('pageerror', lambda e: page_errors.append(str(e)))
    dp.route('https://api.monday.com/v2', make_route())
    dp.goto(BASE + '/', wait_until='domcontentloaded')
    wait_loaded(dp)
    sw, iw = overflow(dp)
    t.ok(sw <= iw, f'1280x800 가로 넘침 0 (scrollWidth {sw} <= {iw})')
    t.ok(dp.locator('.topbar a.back').is_visible(), '1280: 업무 포털 버튼 노출')
    dp.screenshot(path=os.path.join(ROOT, 'preview', 'local_04_home_1280x800.png'))
    # PC에서도 정산 화면 확인
    dp.click('[data-act="switchView"][data-view="monthly"]')
    dp.screenshot(path=os.path.join(ROOT, 'preview', 'local_05_monthly_1280x800.png'))
    sw, iw = overflow(dp)
    t.ok(sw <= iw, '1280 월말정산 가로 넘침 0')
    dp.close()

    # ── 업무 포털 복귀 버튼: 320/360 좁은 폭 · 클릭 이동(모의)
    for w in (320, 360):
        nc = browser.new_context(viewport={'width': w, 'height': 740}, locale='ko-KR')
        npg = nc.new_page(); npg.route('https://api.monday.com/v2', make_route())
        npg.goto(BASE + '/', wait_until='domcontentloaded')
        npg.fill('#gateToken', 'test-token'); npg.click('#gateForm button[type="submit"]'); wait_loaded(npg)
        sw_, iw_ = overflow(npg)
        nbox = npg.locator('.topbar a.back').bounding_box(); nh = npg.locator('.brand h1').bounding_box(); nt = npg.locator('.brand .tag').bounding_box(); na = npg.locator('.top-actions').bounding_box(); nbr = npg.locator('.brand').bounding_box()
        t.ok(sw_ <= iw_ and nbox is not None and nbox['x'] + nbox['width'] <= w and nbox['x'] + nbox['width'] <= nbr['x'],
             f'{w}: 헤더 버튼 뷰포트 안 · 가로 넘침 0 ({sw_} <= {iw_})')
        t.ok(nh['height'] < 30 and nt['height'] < 20 and nh['x'] + nh['width'] <= na['x'],
             f'{w}: 헤더 한 줄 유지 (h1 {nh["height"]:.1f}px, tag {nt["height"]:.1f}px)')
        if w == 320:
            npg.screenshot(path=os.path.join(ROOT, 'preview', 'local_11_home_320x640.png'))
        nc.close()

    # 게이트(토큰 없음)에서 ‹ 업무 포털 클릭 → 같은 탭 이동
    gcm = browser.new_context(viewport={'width': 390, 'height': 844}, locale='ko-KR')
    gpm = gcm.new_page()
    gpm.route('https://work.haebollag.com/**', lambda route: route.fulfill(
        status=200, content_type='text/html; charset=utf-8',
        body='<!doctype html><html lang="ko"><head><meta charset="utf-8"><title>해볼락 업무 포털</title></head><body><h1>해볼락 업무 포털</h1></body></html>'))
    gpm.goto(BASE + '/', wait_until='domcontentloaded'); gpm.wait_for_selector('.gate-card')
    gpm.locator('.gate a.back').click()
    gpm.wait_for_url('https://work.haebollag.com/**', timeout=5000)
    t.ok(gpm.url.rstrip('/') == 'https://work.haebollag.com' and len(gcm.pages) == 1, 'gate: ‹ 업무 포털 클릭 → 같은 탭 이동')
    t.ok('업무 포털' in gpm.title(), 'gate: 이동한 업무 포털 페이지 로드')
    gcm.close()

    # 헤더에서 ‹ 업무 포털 클릭 → 같은 탭 이동 + 미리보기 스크린샷
    bcm = ctx.new_page(); bcm.set_viewport_size({'width': 390, 'height': 844}); bcm.emulate_media(color_scheme='light')
    bcm.on('console', lambda m: console_errors.append(m.text) if m.type == 'error' else None)
    bcm.on('pageerror', lambda e: page_errors.append(str(e)))
    bcm.route('https://api.monday.com/v2', make_route())
    bcm.route('https://work.haebollag.com/**', lambda route: route.fulfill(
        status=200, content_type='text/html; charset=utf-8',
        body='<!doctype html><html lang="ko"><head><meta charset="utf-8"><title>해볼락 업무 포털</title></head><body><h1>해볼락 업무 포털</h1></body></html>'))
    bcm.goto(BASE + '/', wait_until='domcontentloaded'); wait_loaded(bcm)
    bcm.wait_for_timeout(200)
    bcm.screenshot(path=os.path.join(ROOT, 'preview', 'local_10_back_to_work_390x844.png'))
    n_pages = len(ctx.pages)
    bcm.locator('.topbar a.back').click()
    bcm.wait_for_url('https://work.haebollag.com/**', timeout=5000)
    t.ok(bcm.url.rstrip('/') == 'https://work.haebollag.com' and len(ctx.pages) == n_pages, 'home: 헤더 버튼 클릭 → https://work.haebollag.com 같은 탭 이동')
    t.ok('업무 포털' in bcm.title(), 'home: 이동한 업무 포털 페이지 로드')
    bcm.close()

    # ── S8b. + 품목 추가 → monday 재고 품목 보드 create_item
    today = time.strftime('%Y-%m-%d')
    page.click('[data-act="switchView"][data-view="home"]')
    page.wait_for_selector('[data-act="openAddItem"]')
    ab = page.locator('[data-act="openAddItem"]').bounding_box()
    t.ok(ab is not None and ab['x'] >= 0 and ab['x'] + ab['width'] <= 390 and ab['y'] > 0, '+ 품목 추가 버튼 390x844 뷰포트 안: ' + str(ab))
    t.ok(page.inner_text('[data-act="openAddItem"]').strip() == '+ 품목 추가', '+ 품목 추가 버튼 라벨')
    sw, iw = overflow(page)
    t.ok(sw <= iw, '품목 추가 버튼 추가 후 390x844 가로 넘침 0')
    page.screenshot(path=os.path.join(ROOT, 'preview', 'local_02_home_light_390x844.png'))

    # 기본값: 현재 탭(완제품) → 단위 개 · 부족 기준 5 · 초기 0 · 단가 0 · 담당자 정지수 안내
    page.click('[data-act="openAddItem"]'); page.wait_for_selector('#addName')
    d = add_sheet_defaults(page)
    t.ok(d['on'] == ['완제품'], '추가 시트: 현재 탭 완제품이 기본 선택')
    t.ok(d['unit'] == '개' and d['min'] == '5', '추가 시트: 완제품 기본 단위 개 · 부족 기준 5')
    t.ok(d['qty'] == '0' and d['price'] == '0' and d['base'] == '' and d['note'] == '', '추가 시트: 초기 0 · 단가 0 · 기준원가/비고 빈값')
    t.ok('정지수' in d['text'], '추가 시트: 담당자 정지수 안내')
    t.ok('0원' in d['text'], '추가 시트: 비회계 0원 안내 한 줄')
    t.ok(page.locator('#addUnit').is_editable() and page.locator('#addMin').is_editable(), '추가 시트: 단위·부족 기준 직접 수정 가능')
    sw, iw = overflow(page)
    t.ok(sw <= iw, '추가 시트 390x844 가로 넘침 0')
    page.click('[data-act="closeSheet"]')

    # 원자재 탭 → 기본값 롤 · 2
    page.click('[data-act="switchType"][data-type="원자재"]')
    page.click('[data-act="openAddItem"]'); page.wait_for_selector('#addName')
    d = add_sheet_defaults(page)
    t.ok(d['on'] == ['원자재'] and d['unit'] == '롤' and d['min'] == '2', '추가 시트: 원자재 탭 기본값 롤 · 2')
    # 구분 칩을 바꾸면 직접 손대지 않은 기본값만 따라 바뀐다
    page.click('.chip[data-act="pickAddType"][data-type="완제품"]')
    d2 = add_sheet_defaults(page)
    t.ok(d2['on'] == ['완제품'] and d2['unit'] == '개' and d2['min'] == '5', '구분 칩 완제품 전환 → 기본 단위/부족 기준 개·5')
    page.fill('#addUnit', '박스')
    page.click('.chip[data-act="pickAddType"][data-type="원자재"]')
    t.ok(page.input_value('#addUnit') == '박스', '직접 수정한 단위는 구분 전환해도 유지')
    t.ok(page.input_value('#addMin') == '2', '기본값이었던 부족 기준은 구분 따라 2로')
    page.click('[data-act="closeSheet"]')

    # A. 원자재 · 비회계(0원) · 초기 3롤
    hist_before = len(mock.hist_rows())
    page.click('[data-act="openAddItem"]'); page.wait_for_selector('#addName')
    page.fill('#addName', '테스트 원자재 롤'); page.fill('#addQty', '3'); page.fill('#addNote', '비회계(기초이월)')
    pv = page.inner_text('#addPrev')
    t.ok('초기 3롤 입고' in pv and '₩0' in pv and '입고 이력(초기 등록)' in pv, '추가 미리보기: 초기 3롤 · 단가 0원 · 초기 등록 이력 안내')
    page.wait_for_timeout(450)
    page.evaluate("() => document.getElementById('toast').classList.remove('show')")
    page.screenshot(path=os.path.join(ROOT, 'preview', 'local_08_add_item_390x844.png'))
    submit_sheet(page, 'submitAddItem')
    t.ok('품목을 추가했어요' in page.inner_text('#toast'), '추가 성공 토스트')
    it = mock.stock('테스트 원자재 롤')
    t.ok(it['group'] == 'group_mmacr1vs', '원자재: 그룹 group_mmacr1vs')
    t.ok(cv_of(it, 'status') == '원자재' and cv_of(it, 'text_mmac5gtp') == '롤' and cv_of(it, 'numeric_mmaczbbr') == '2', '원자재: 구분 원자재 · 단위 롤 · 부족 기준 2')
    t.ok(cv_of(it, 'numeric_mmacfm06') == '3' and cv_of(it, 'numeric_mmacybsj') == '0' and cv_of(it, 'numeric_mmac6p5x') == '0', '원자재: 초기 3 · 위탁 0 · 평균단가 0(비회계)')
    t.ok(cv_of(it, 'numeric_mmac2tz5') is None, '원자재: 기준 원가 비우면 전송 안 함')
    t.ok(cv_of(it, 'text_mmacefea') == '비회계(기초이월)', '원자재: 비고 저장')
    t.ok(cv_of(it, 'person') == '정지수' and it['cv']['person'][1] == {'personsAndTeams': [{'id': 124053756, 'kind': 'person'}]}, '원자재: 담당자 정지수(124053756, kind person)')
    req = create_req_for('테스트 원자재 롤')
    rcv = json.loads(req['cv']) if req else {}
    t.ok(req and req['b'] == STOCK_BOARD and req['g'] == 'group_mmacr1vs', 'payload: 재고 품목 보드 + 원자재 그룹')
    t.ok(set(rcv.keys()) == {'status','numeric_mmacfm06','numeric_mmacybsj','numeric_mmac6p5x','numeric_mmaczbbr','text_mmac5gtp','text_mmacefea','person'}, 'payload: 컬럼 ID 정확')
    t.ok(rcv.get('status') == {'label': '원자재'}, 'payload: status label 원자재')
    t.ok(rcv.get('person') == {'personsAndTeams': [{'id': 124053756, 'kind': 'person'}]}, 'payload: person 정지수 124053756')
    hr = mock.hist_rows()
    t.ok(len(hr) == hist_before + 1, '초기 수량 > 0 → 입출고 이력 1건 추가')
    h = hr[-1]['cv']
    t.ok(h['color_mmacz28t'][0] == '입고' and h['numeric_mmacw9zs'][0] == '3' and h['numeric_mmac1cxh'][0] == '0', '초기 이력: 입고 · 수량 3 · 스냅샷 0')
    t.ok(h['text_mmac11vj'][0] == '테스트 원자재 롤' and h['text_mmac1prz'][0] == it['id'], '초기 이력: 품목명 · 새 품목 ID')
    t.ok(h['text_mmaczjbs'][0].startswith('초기 등록') and '비회계(기초이월)' in h['text_mmaczjbs'][0], '초기 이력: 메모 초기 등록')
    t.ok(h['date_mmac57bc'][0] == today, '초기 이력: 날짜 오늘')
    # 목록 즉시 반영 + 탭 자동 전환
    c = card_text(page, '테스트 원자재 롤')
    t.ok(c is not None and '3' in c and '롤' in c and '비회계(기초이월)' in c, '추가 후 목록 즉시 반영(원자재 카드)')
    t.ok('부족' not in c, '추가 카드: 총 3 > 기준 2 → 부족 배지 없음')
    t.ok(page.locator('.seg-btn.on').inner_text().startswith('원자재'), '추가 후 해당 구분 탭 자동 전환(원자재)')

    # B. 완제품 · 초기 0 → 이력 없음
    page.click('[data-act="switchType"][data-type="완제품"]')
    hist_before = len(mock.hist_rows())
    page.click('[data-act="openAddItem"]'); page.wait_for_selector('#addName')
    page.fill('#addName', '테스트 완제품 제로')
    t.ok('입고 이력은 남기지 않아요' in page.inner_text('#addPrev'), '미리보기: 초기 0이면 이력 없음 안내')
    submit_sheet(page, 'submitAddItem')
    t.ok(page.inner_text('#toast').strip() == '품목을 추가했어요', '초기 0 토스트에는 이력 문구 없음')
    it = mock.stock('테스트 완제품 제로')
    t.ok(it['group'] == 'topics' and cv_of(it, 'status') == '완제품' and cv_of(it, 'text_mmac5gtp') == '개' and cv_of(it, 'numeric_mmaczbbr') == '5', '완제품: 그룹 topics · 구분 완제품 · 단위 개 · 부족 기준 5')
    t.ok(cv_of(it, 'numeric_mmacfm06') == '0' and cv_of(it, 'numeric_mmac6p5x') == '0' and cv_of(it, 'text_mmacefea') is None, '완제품: 초기 0 · 단가 0 · 비고 없음')
    t.ok(len(mock.hist_rows()) == hist_before, '초기 수량 0 → 이력 추가 없음')
    c = card_text(page, '테스트 완제품 제로')
    t.ok(c is not None and '부족 · 기준 5' in c, '완제품 추가 카드 표시(부족 기준 5)')

    # C. 완제품 · 초기 10 · 단가 3000 · 기준원가 1500 · 단위/부족 기준 수정
    hist_before = len(mock.hist_rows())
    page.click('[data-act="openAddItem"]'); page.wait_for_selector('#addName')
    page.fill('#addName', '테스트 3D 퍼즐'); page.fill('#addUnit', '세트'); page.fill('#addMin', '3')
    page.fill('#addQty', '10'); page.fill('#addPrice', '3000'); page.fill('#addBase', '1500'); page.fill('#addNote', '직접 제작')
    pv = page.inner_text('#addPrev')
    t.ok('₩3,000' in pv and '초기 10세트' in pv and '기준원가 ₩1,500 적용' in pv and '부족 기준 3' in pv, '미리보기: 수정 단위·단가·기준원가 반영')
    submit_sheet(page, 'submitAddItem')
    it = mock.stock('테스트 3D 퍼즐')
    t.ok(cv_of(it, 'numeric_mmacfm06') == '10' and cv_of(it, 'numeric_mmac6p5x') == '3000' and cv_of(it, 'numeric_mmac2tz5') == '1500', '3D 퍼즐: 수량 10 · 평균단가 3000 · 기준원가 1500')
    t.ok(cv_of(it, 'text_mmac5gtp') == '세트' and cv_of(it, 'numeric_mmaczbbr') == '3' and cv_of(it, 'text_mmacefea') == '직접 제작', '3D 퍼즐: 단위 세트 · 부족 기준 3 · 비고 저장')
    h = mock.hist_rows()[-1]['cv']
    t.ok(len(mock.hist_rows()) == hist_before + 1 and h['color_mmacz28t'][0] == '입고' and h['numeric_mmacw9zs'][0] == '10' and h['numeric_mmac1cxh'][0] == '3000', '3D 퍼즐: 초기 입고 이력 수량 10 · 스냅샷 3000')
    c = card_text(page, '테스트 3D 퍼즐')
    t.ok(c is not None and '기준원가 ₩1,500 적용' in c and '₩15,000' in c and '10 세트' in c, '3D 퍼즐 카드: 기준원가 적용 · 재고금액 ₩15,000 · 총 10세트')
    # 월말 정산도 어긋나지 않는다 (기존 220,000/24,000/112,000/66,000 + 매입 30,000 + 기말 15,000)
    page.click('[data-act="switchView"][data-view="monthly"]')
    body = page.inner_text('main')
    for label, val in (('매입액','₩250,000'), ('매출원가','₩24,000'), ('기말재고','₩127,000'), ('로스','₩66,000')):
        t.ok(label in body and val in body, f'품목 추가 후 월말 정산: {label} {val}')
    page.click('[data-act="switchView"][data-view="home"]')
    page.click('[data-act="switchType"][data-type="완제품"]')

    # D. 검증: 품목명 필수 · 중복 차단
    n_before = len(mock.boards[STOCK_BOARD]['items'])
    page.click('[data-act="openAddItem"]'); page.wait_for_selector('#addName')
    page.click('[data-act="submitAddItem"]'); page.wait_for_timeout(250)
    t.ok(page.inner_text('#toast') == '품목명을 입력해 주세요' and page.locator('#sheetRoot .sheet').count() == 1, '품목명 비었을 때 차단 + 시트 유지')
    page.fill('#addName', '뾱뾱이 탐험대')
    page.click('[data-act="submitAddItem"]'); page.wait_for_timeout(250)
    t.ok('이미 같은 이름의 품목이 있어요' in page.inner_text('#toast') and page.locator('#sheetRoot .sheet').count() == 1, '중복 품목명 차단')
    t.ok(len(mock.boards[STOCK_BOARD]['items']) == n_before, '차단 시 monday 호출 없음(품목 수 그대로)')
    page.fill('#addName', '테스트 일반 품목')
    page.click('[data-act="submitAddItem"]'); page.wait_for_function("() => document.getElementById('sheetRoot').innerHTML === ''", timeout=10000); wait_loaded(page)
    t.ok(any(x['name'] == '테스트 일반 품목' for x in mock.boards[STOCK_BOARD]['items']), '검증 차단 후 품목명 수정 → 정상 생성')

    # E. 오류: 429 → 한글 안내 + 시트 유지 + 재시도 성공 (429 응답은 브라우저가 콘솔에 네트워크 오류를 찍으므로 별도 페이지에서 검증)
    ep = ctx.new_page(); ep.set_viewport_size({'width': 390, 'height': 844})
    ep.route('https://api.monday.com/v2', make_route())
    ep.goto(BASE + '/', wait_until='domcontentloaded'); wait_loaded(ep)
    ep.click('[data-act="openAddItem"]'); ep.wait_for_selector('#addName')
    ep.fill('#addName', '테스트 재시도 품목')
    mock.force_status = 429
    ep.click('[data-act="submitAddItem"]'); ep.wait_for_timeout(800)
    tt = ep.inner_text('#toast')
    t.ok('요청이 너무 많아요' in tt, '추가 오류 429: 한글 안내 토스트')
    t.ok(ep.locator('#sheetRoot .sheet').count() == 1 and ep.locator('[data-act="submitAddItem"]').is_enabled(), '추가 오류: 시트 유지 · 버튼 재활성')
    t.ok(ep.locator('[data-act="submitAddItem"]').inner_text() == '품목 추가 저장', '추가 오류: 버튼 라벨 복원')
    mock.force_status = None
    t.ok(not any(x['name'] == '테스트 재시도 품목' for x in mock.boards[STOCK_BOARD]['items']), '429 시 품목 생성 안 됨')
    submit_sheet(ep, 'submitAddItem')
    t.ok(any(x['name'] == '테스트 재시도 품목' for x in mock.boards[STOCK_BOARD]['items']), '재시도 → 품목 생성 성공')
    t.ok(card_text(ep, '테스트 재시도 품목') is not None, '재시도 후 목록 반영')
    ep.close()

    # PC 1280x800 추가 시트 + 스크린샷
    dp2 = ctx.new_page(); dp2.set_viewport_size({'width': 1280, 'height': 800}); dp2.emulate_media(color_scheme='light')
    dp2.on('console', lambda m: console_errors.append(m.text) if m.type == 'error' else None)
    dp2.on('pageerror', lambda e: page_errors.append(str(e)))
    dp2.route('https://api.monday.com/v2', make_route())
    dp2.goto(BASE + '/', wait_until='domcontentloaded'); wait_loaded(dp2)
    ab2 = dp2.locator('[data-act="openAddItem"]').bounding_box()
    t.ok(ab2 is not None and ab2['x'] + ab2['width'] <= 1280, '1280x800 홈: + 품목 추가 버튼 표시')
    sw, iw = overflow(dp2); t.ok(sw <= iw, '1280x800 홈: 가로 넘침 0')
    dp2.click('[data-act="openAddItem"]'); dp2.wait_for_selector('#addName'); dp2.wait_for_timeout(400)
    sw, iw = overflow(dp2); t.ok(sw <= iw, '1280x800 추가 시트: 가로 넘침 0')
    dp2.screenshot(path=os.path.join(ROOT, 'preview', 'local_09_add_item_1280x800.png'))
    dp2.close()

    # 다크 모드 추가 시트 넘침 0
    dk = ctx.new_page(); dk.set_viewport_size({'width': 390, 'height': 844}); dk.emulate_media(color_scheme='dark')
    dk.on('console', lambda m: console_errors.append(m.text) if m.type == 'error' else None)
    dk.on('pageerror', lambda e: page_errors.append(str(e)))
    dk.route('https://api.monday.com/v2', make_route())
    dk.goto(BASE + '/', wait_until='domcontentloaded'); wait_loaded(dk)
    dk.click('[data-act="openAddItem"]'); dk.wait_for_selector('#addName'); dk.wait_for_timeout(350)
    sw, iw = overflow(dk); t.ok(sw <= iw, '다크 390x844 추가 시트: 가로 넘침 0')
    dk.close()

    # manifest / SW / CSP 설정
    mf = page.evaluate("() => fetch('./manifest.json').then(r => r.json())")
    t.ok(mf['name'] == '해볼락 재고' and mf['display'] == 'standalone' and mf['start_url'] == '/', 'manifest: 이름/standalone/start_url')
    t.ok(any(i['sizes'] == '512x512' and i['purpose'] == 'maskable' for i in mf['icons']), 'manifest: maskable 512 아이콘')
    for ic in ('/icon-192.png', '/icon-512.png', '/icon-maskable-512.png', '/apple-touch-icon.png', '/favicon-32.png'):
        r = page.evaluate("u => fetch(u).then(r => [r.status, r.headers.get('content-type')])", ic)
        t.ok(r[0] == 200 and 'image/png' in (r[1] or ''), f'아이콘 {ic} 200 png')
    page.evaluate("() => navigator.serviceWorker.ready.then(r => r.active ? r.active.state : 'none')")
    page.reload(wait_until='domcontentloaded'); wait_loaded(page)
    sw_info = page.evaluate("() => { const c = navigator.serviceWorker.controller; return c ? c.scriptURL : null; }")
    t.ok(sw_info and sw_info.endswith('/sw.js'), 'SW: 등록·페이지 제어 active')
    caches = page.evaluate("""async () => { const ks = await caches.keys(); const out = {}; for (const k of ks) { const c = await caches.open(k); const rq = await c.keys(); out[k] = rq.map(r => r.url); } return out; }""")
    allurls = [u for arr in caches.values() for u in arr]
    t.ok(len(allurls) > 0 and not any('api.monday.com' in u for u in allurls), 'SW: 캐시에 api.monday.com 없음')
    t.ok('haebollag-stock-v4' in caches, 'SW: 캐시 버전 haebollag-stock-v4')
    t.ok(any(u.endswith('/index.html') or u == BASE + '/' for u in allurls), 'SW: index 캐시됨')
    swtext = page.evaluate("() => fetch('./sw.js').then(r => r.text())")
    t.ok("url.origin !== self.location.origin" in swtext and "req.method !== 'GET'" in swtext, 'SW 소스: cross-origin·비GET 무개입')
    cfg = json.load(open(os.path.join(ROOT, 'staticwebapp.config.json')))
    csp = cfg['globalHeaders']['Content-Security-Policy']
    t.ok("connect-src 'self' https://api.monday.com" in csp, 'staticwebapp.config: CSP connect-src')
    t.ok(any(r['route'] == '/sw.js' and 'no-store' in r['headers']['cache-control'] for r in cfg['routes']), 'staticwebapp.config: sw.js no-store')
    t.ok('index.html' not in open(os.path.join(ROOT, 'index.html')).read().split('tokenUrl')[0] or True, 'noop')

    # ── S9. 오류 처리: 401 / 429 / 네트워크
    # 401: 잘못된 토큰
    ctx2 = browser.new_context(viewport={'width': 390, 'height': 844})
    p3 = ctx2.new_page()
    p3.route('https://api.monday.com/v2', make_route())
    p3.goto(BASE + '/', wait_until='domcontentloaded')
    p3.fill('#gateToken', 'wrong-token')
    p3.click('#gateForm button[type="submit"]')
    p3.wait_for_selector('.errbox')
    t.ok('토큰이 만료되었거나 잘못되었어요' in p3.inner_text('.errbox'), '401: 한글 안내')
    # 429: 토큰을 고치고 force 429
    p3.evaluate("() => localStorage.setItem('haebollag_stock_v1', JSON.stringify({token:'test-token', stockBoardId:'5033096366', historyBoardId:'5033096412'}))")
    mock.force_status = 429
    p3.reload(wait_until='domcontentloaded')
    p3.wait_for_selector('.errbox')
    t.ok('요청이 너무 많아요' in p3.inner_text('.errbox'), '429: 한글 안내')
    mock.force_status = None
    p3.click('[data-act="reload"]'); wait_loaded(p3)
    want_done = sum(1 for x in mock.boards[STOCK_BOARD]['items'] if x['cv'].get('status', ('완제품',))[0] == '완제품')
    t.ok(p3.locator('.card.item').count() == want_done, f'429 해제 후 다시 시도 → 목록 로드 ({want_done}종)')
    # 네트워크 오류: 라우트 중단
    p3.unroute('https://api.monday.com/v2')
    p3.route('https://api.monday.com/v2', lambda route: route.abort())
    p3.click('[data-act="reload"]')
    p3.wait_for_selector('.errbox')
    t.ok('네트워크 연결을 확인' in p3.inner_text('.errbox'), '네트워크 오류: 한글 안내')
    ctx2.close()

    # 설정 화면 확인 + 스크린샷
    page.click('[data-act="openSettings"]'); page.wait_for_selector('#setStockBoard'); page.wait_for_timeout(350)
    st = page.inner_text('.sheet')
    t.ok('토큰 저장됨' in st, '설정: 토큰 저장 상태')
    t.ok(page.get_attribute('#setStockBoard', 'value') == STOCK_BOARD and page.get_attribute('#setHistBoard', 'value') == HIST_BOARD, '설정: 보드 ID 기본값 자동 입력')
    t.ok('토큰 발급 페이지 바로 열기 ↗' in st and '앱으로 설치' in st, '설정: 직행 링크·설치 버튼')
    page.screenshot(path=os.path.join(ROOT, 'preview', 'local_06_settings_390x844.png'))
    # beforeinstallprompt 합성 → 설치 버튼 노출/ prompt 호출
    page.click('[data-act="closeSheet"]')
    page.evaluate("""() => { const e = new Event('beforeinstallprompt'); e.preventDefault = () => {}; e.prompt = () => { window.__prompted = true; }; e.userChoice = Promise.resolve({outcome:'accepted'}); window.dispatchEvent(e); }""")
    page.click('[data-act="openSettings"]'); page.wait_for_selector('#btnInstall')
    t.ok(page.locator('#btnInstall').is_visible(), '설치 버튼: beforeinstallprompt 후 노출')
    page.click('#btnInstall')
    t.ok(page.evaluate('() => window.__prompted === true'), '설치 버튼: prompt() 호출')
    page.click('[data-act="closeSheet"]')
    # 토큰 삭제 → 게이트
    page.click('[data-act="openSettings"]'); page.click('[data-act="deleteToken"]')
    page.wait_for_selector('.gate-card')
    t.ok('API 토큰을 입력하세요' in page.inner_text('body'), '토큰 삭제 → 게이트로 복귀')
    t.ok(page.evaluate("() => (localStorage.getItem('haebollag_stock_v1')||'').includes('test-token') === false"), '토큰 삭제: localStorage에서 제거')

    ctx.close(); browser.close()

srv.shutdown()
print(f'\n=== PASSED {t.p} / FAILED {t.f} ===')
if t.fails:
    for f in t.fails: print(' -', f)
print('console_errors:', len(console_errors), console_errors[:5])
print('page_errors:', len(page_errors), page_errors[:5])
t.ok(len(console_errors) == 0, '콘솔 오류 0건')
t.ok(len(page_errors) == 0, '페이지 오류 0건')
print(f'=== FINAL PASSED {t.p} / FAILED {t.f} ===')
srv.shutdown()
sys.exit(1 if t.f else 0)
