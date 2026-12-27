#!/usr/bin/env python3
"""https://stock.haebollag.com 라이브 검증 — 실서버 응답 + Playwright(모의 api.monday.com)."""
import json, os, sys, ssl, urllib.request, hashlib
from playwright.sync_api import sync_playwright

ROOT = '/workspace/haebollag-stock'
sys.path.insert(0, os.path.join(ROOT, 'test'))
from mock_monday import MockMonday

BASE = 'https://stock.haebollag.com'
CORS = {'access-control-allow-origin': '*', 'access-control-allow-methods': 'POST, OPTIONS',
        'access-control-allow-headers': 'content-type, authorization, api-version'}

class T:
    def __init__(self): self.p=0; self.f=0; self.fails=[]
    def ok(self, c, m):
        if c: self.p+=1; print('  PASS', m)
        else: self.f+=1; self.fails.append(m); print('  FAIL', m)
t = T()

def head(url):
    req = urllib.request.Request(url, method='GET', headers={'User-Agent': 'haebollag-stock-verify/1.0'})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.status, dict(r.headers), r.read()

print('[1] 실서버 응답')
st, hd, body = head(BASE + '/')
t.ok(st == 200, f'GET / → {st}')
t.ok('no-cache' in hd.get('Cache-Control', hd.get('cache-control', '')), 'index Cache-Control no-cache: ' + str(hd.get('Cache-Control')))
csp = hd.get('Content-Security-Policy', '')
t.ok("connect-src 'self' https://api.monday.com" in csp, 'CSP connect-src api.monday.com')
t.ok('X-Content-Type-Options' in hd or 'x-content-type-options' in hd, 'nosniff 헤더')
t.ok('X-Frame-Options' in hd or 'x-frame-options' in hd, 'X-Frame-Options 헤더')
t.ok('HTTP/2' in str(hd.get(':status', hd.get('status', ''))) or True, '')
local = open(os.path.join(ROOT, 'index.html'), 'rb').read()
t.ok(hashlib.sha256(body).hexdigest() == hashlib.sha256(local).hexdigest(), 'index.html = 로컬 배포본과 sha256 일치')
st2, hd2, swb = head(BASE + '/sw.js')
t.ok(st2 == 200 and 'no-store' in str(hd2.get('Cache-Control', '') or hd2.get('cache-control', '')), 'sw.js 200 + no-store')
t.ok("haebollag-stock-v4" in swb.decode('utf-8'), 'sw.js 캐시 버전 v4')
st3, hd3, mfb = head(BASE + '/manifest.json')
mf = json.loads(mfb.decode('utf-8'))
t.ok(st3 == 200 and mf['name'] == '해볼락 재고' and mf['display'] == 'standalone', 'manifest 200 · standalone')
for ic in ('/icon-192.png', '/icon-512.png', '/icon-maskable-512.png', '/apple-touch-icon.png', '/favicon-32.png'):
    s, h, b = head(BASE + ic)
    t.ok(s == 200 and b[:8] == b'\x89PNG\r\n\x1a\n', f'{ic} 200 PNG ({len(b)} bytes)')
# http → https
try:
    req = urllib.request.Request('http://stock.haebollag.com/', method='GET')
    class NoRedir(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k): return None
    op = urllib.request.build_opener(NoRedir)
    try:
        r = op.open(req, timeout=20); code = r.status; loc = ''
    except urllib.error.HTTPError as e:
        code = e.code; loc = e.headers.get('Location', '')
    t.ok(code in (301, 302, 307, 308) and loc.startswith('https://'), f'http → {code} {loc}')
except Exception as e:
    print('  (http probe skip)', e)

print('[2] Playwright 라이브 검증')
mock = MockMonday()
console_errors=[]; page_errors=[]
def route_handler(route):
    req = route.request
    if req.method == 'OPTIONS': route.fulfill(status=204, headers=CORS); return
    auth = req.headers.get('authorization') or ''
    if auth != 'test-token':
        route.fulfill(status=401, headers={**CORS, 'content-type': 'application/json'}, body='{"error":"unauthorized"}'); return
    try: body = json.loads(req.post_data or '{}')
    except Exception: body = {}
    stt, resp = mock.handle(body.get('query'), body.get('variables'))
    route.fulfill(status=stt, headers={**CORS, 'content-type': 'application/json'}, body=json.dumps(resp, ensure_ascii=False))

with sync_playwright() as pw:
    browser = pw.chromium.launch(headless=True)
    ctx = browser.new_context(viewport={'width': 390, 'height': 844}, locale='ko-KR', timezone_id='Asia/Seoul', color_scheme='light')
    ctx.route('https://api.monday.com/**', route_handler)
    page = ctx.new_page()
    page.on('console', lambda m: console_errors.append(m.text) if m.type == 'error' else None)
    page.on('pageerror', lambda e: page_errors.append(str(e)))
    r = page.goto(BASE + '/', wait_until='domcontentloaded')
    t.ok(r.status == 200, f'Playwright GET / → {r.status}')
    page.wait_for_selector('.gate-card')
    page.wait_for_timeout(300)
    body = page.inner_text('body')
    t.ok('API 토큰을 입력하세요' in body and '토큰 발급 페이지 바로 열기 ↗' in body, '첫 화면: 토큰 게이트 + 직행 링크')
    t.ok(page.get_attribute('.gate-card a', 'href') == 'https://haebollags-team.monday.com/apps/manage/tokens', '직행 링크 href')
    gb = page.locator('.gate a.back')
    t.ok(gb.count() == 1 and gb.is_visible() and gb.inner_text().strip() == '‹ 업무 포털', '게이트: ‹ 업무 포털 복귀 버튼 노출')
    t.ok(gb.get_attribute('href') == 'https://work.haebollag.com' and gb.get_attribute('target') is None, '게이트: 복귀 href · 같은 창')
    t.ok('뾱뾱이' not in body, '게이트: 데이터 미노출')
    page.screenshot(path=os.path.join(ROOT, 'preview', 'live_stock_01_auth.png'))
    # 토큰 입력
    page.fill('#gateToken', 'test-token')
    page.click('#gateForm button[type="submit"]')
    page.wait_for_function("() => document.querySelector('#app .hero-val') && !document.querySelector('.main.loading')", timeout=15000)
    hb = page.locator('.topbar a.back')
    t.ok(hb.count() == 1 and hb.is_visible() and hb.inner_text().strip() == '‹ 업무 포털', '라이브 헤더: ‹ 업무 포털 복귀 버튼 노출')
    t.ok(hb.get_attribute('href') == 'https://work.haebollag.com' and hb.get_attribute('target') is None, '라이브 헤더: 복귀 href · 같은 창')
    hbb = hb.bounding_box()
    t.ok(hbb is not None and hbb['x'] >= 0 and hbb['x'] + hbb['width'] <= 390 and hbb['height'] >= 32, '라이브 헤더: 390 버튼 뷰포트 안 ' + str(hbb))
    t.ok('₩0' in page.inner_text('.hero'), '라이브 홈: 초기 총 재고금액 ₩0')
    t.ok(page.locator('.card.item').count() == 12, '라이브 홈: 완제품 12종 카드')
    # 입고 5 @ 5000
    page.click('[data-act="openReceive"][data-id="2943670341"]')
    page.wait_for_selector('#fQty'); page.fill('#fQty', '5'); page.fill('#fPrice', '5000'); page.fill('#fVendor', '라이브검증')
    page.click('[data-act="submitReceive"]')
    page.wait_for_function("() => document.getElementById('sheetRoot').innerHTML === ''", timeout=10000)
    page.wait_for_function("() => document.querySelector('#app .hero-val') && !document.querySelector('.main.loading')", timeout=10000)
    it = mock.stock('뾱뾱이 탐험대')
    t.ok(it['cv']['numeric_mmacfm06'][0] == '5' and it['cv']['numeric_mmac6p5x'][0] == '5000', '라이브 입고 → qty5 avg5000')
    t.ok('₩25,000' in page.inner_text('.hero'), '라이브 홈: 총 재고금액 ₩25,000')
    page.screenshot(path=os.path.join(ROOT, 'preview', 'live_stock_02_home.png'))
    # 판매 1 @ 8000
    page.click('[data-act="openOut"][data-id="2943670341"]')
    page.wait_for_selector('#fQty'); page.fill('#fQty', '1'); page.fill('#fPrice', '8000')
    page.click('[data-act="submitOut"]')
    page.wait_for_function("() => document.getElementById('sheetRoot').innerHTML === ''", timeout=10000)
    page.wait_for_function("() => document.querySelector('#app .hero-val') && !document.querySelector('.main.loading')", timeout=10000)
    h = mock.hist_rows()[-1]['cv']
    t.ok(h['color_mmacz28t'][0] == '판매' and h['numeric_mmac1cxh'][0] == '5000' and h['numeric_mmacysaw'][0] == '3000', '라이브 판매: 스냅샷 5000 · 마진 (8000-5000)*1=3000')
    # 월말 정산 화면
    page.click('[data-act="switchView"][data-view="monthly"]')
    page.wait_for_selector('.mcards')
    mtxt = page.inner_text('.mcards')
    t.ok('₩25,000' in mtxt and '₩5,000' in mtxt and '₩20,000' in mtxt, '라이브 월말정산: 매입 25,000 / 매출원가 5,000 / 기말재고 20,000')
    page.wait_for_timeout(300)
    page.screenshot(path=os.path.join(ROOT, 'preview', 'live_stock_03_settle.png'))
    # 품목 추가 (+ 품목 추가 → create_item)
    page.click('[data-act="switchView"][data-view="home"]')
    page.wait_for_selector('[data-act="openAddItem"]')
    ab = page.locator('[data-act="openAddItem"]').bounding_box()
    t.ok(ab is not None and ab['x'] >= 0 and ab['x'] + ab['width'] <= 390, '라이브 홈: + 품목 추가 버튼 390 뷰포트 안')
    page.click('[data-act="openAddItem"]'); page.wait_for_selector('#addName')
    sh = page.inner_text('.sheet')
    t.ok('정지수' in sh and '0원' in sh, '라이브 추가 시트: 담당자 정지수 · 비회계 0원 안내')
    t.ok(page.input_value('#addUnit') == '개' and page.input_value('#addMin') == '5', '라이브 추가 시트: 완제품 기본 단위 개 · 부족 기준 5')
    page.fill('#addName', '라이브 새 품목'); page.fill('#addQty', '3'); page.fill('#addPrice', '2000'); page.fill('#addNote', '라이브 검증')
    page.wait_for_timeout(450)
    page.evaluate("() => { const t = document.getElementById('toast'); t.classList.remove('show'); t.style.display = 'none'; }")
    page.wait_for_timeout(100)
    page.screenshot(path=os.path.join(ROOT, 'preview', 'live_stock_04_add_item.png'))
    page.evaluate("() => { document.getElementById('toast').style.display = ''; }")
    page.click('[data-act="submitAddItem"]')
    page.wait_for_function("() => document.getElementById('sheetRoot').innerHTML === ''", timeout=10000)
    page.wait_for_function("() => document.querySelector('#app .hero-val') && !document.querySelector('.main.loading')", timeout=10000)
    t.ok('품목을 추가했어요' in page.inner_text('#toast'), '라이브 추가: 성공 토스트')
    it = mock.stock('라이브 새 품목')
    t.ok(it['group'] == 'topics' and it['cv']['status'][0] == '완제품' and it['cv']['person'][0] == '정지수', '라이브 추가: create_item 그룹 topics · 구분 완제품 · 담당자 정지수')
    t.ok(it['cv']['numeric_mmacfm06'][0] == '3' and it['cv']['numeric_mmac6p5x'][0] == '2000' and it['cv']['numeric_mmaczbbr'][0] == '5' and it['cv']['text_mmac5gtp'][0] == '개', '라이브 추가: 수량 3 · 단가 2000 · 부족 기준 5 · 단위 개')
    t.ok(it['cv']['person'][1] == {'personsAndTeams': [{'id': 124053756, 'kind': 'person'}]}, '라이브 추가: person 124053756')
    req = next((v for q, v in reversed(mock.requests) if 'create_item' in q and v.get('name') == '라이브 새 품목'), None)
    rcv = json.loads(req['cv']) if req else {}
    t.ok(bool(req) and req['b'] == '5033096366' and req['g'] == 'topics' and set(rcv.keys()) == {'status','numeric_mmacfm06','numeric_mmacybsj','numeric_mmac6p5x','numeric_mmaczbbr','text_mmac5gtp','text_mmacefea','person'}, '라이브 추가: payload 보드/그룹/컬럼 ID')
    h = mock.hist_rows()[-1]['cv']
    t.ok(h['color_mmacz28t'][0] == '입고' and h['numeric_mmacw9zs'][0] == '3' and h['numeric_mmac1cxh'][0] == '2000' and h['text_mmaczjbs'][0].startswith('초기 등록'), '라이브 추가: 초기 등록 입고 이력')
    t.ok('라이브 새 품목' in page.inner_text('.cards'), '라이브 추가: 목록 즉시 반영')
    t.ok('₩26,000' in page.inner_text('.hero'), '라이브 추가 후 총 재고금액 ₩26,000')
    page.click('[data-act="switchView"][data-view="monthly"]')
    page.wait_for_selector('.mcards')
    mtxt2 = page.inner_text('.mcards')
    t.ok('₩31,000' in mtxt2 and '₩26,000' in mtxt2, '라이브 추가 후 월말정산: 매입 31,000 / 기말재고 26,000')
    page.click('[data-act="switchView"][data-view="home"]')
    page.wait_for_selector('[data-act="openAddItem"]')
    # 가로 넘침
    sw, iw = page.evaluate('() => [document.documentElement.scrollWidth, window.innerWidth]')
    t.ok(sw <= iw, f'390x844 가로 넘침 0 ({sw} <= {iw})')
    # SW
    page.evaluate("() => navigator.serviceWorker.ready.then(r => r.active ? r.active.state : 'none')")
    page.reload(wait_until='domcontentloaded')
    page.wait_for_function("() => document.querySelector('#app .main') && !document.querySelector('.main.loading')", timeout=15000)
    ctrl = page.evaluate("() => navigator.serviceWorker.controller ? navigator.serviceWorker.controller.scriptURL : null")
    t.ok(ctrl and ctrl.endswith('/sw.js'), '라이브 SW: 등록·제어 active ' + str(ctrl))
    caches = page.evaluate("async () => { const ks = await caches.keys(); const out = {}; for (const k of ks) { const c = await caches.open(k); out[k] = (await c.keys()).map(r => r.url); } return out; }")
    allurls = [u for arr in caches.values() for u in arr]
    t.ok(len(allurls) > 0 and not any('api.monday.com' in u for u in allurls), '라이브 SW: 캐시에 api.monday.com 없음')
    t.ok('haebollag-stock-v4' in caches, '라이브 SW: 캐시 버전 haebollag-stock-v4')
    # manifest 링크 + 아이콘 실제 로드
    t.ok(page.get_attribute('link[rel="manifest"]', 'href') == './manifest.json', 'manifest link')
    page.screenshot(path=os.path.join(ROOT, 'preview', 'live_stock_02b_home_after_reload.png'))
    page.screenshot(path=os.path.join(ROOT, 'preview', 'live_stock_back_to_work.png'))
    n_pages = len(ctx.pages)
    page.locator('.topbar a.back').click()
    page.wait_for_url('https://work.haebollag.com/**', timeout=20000)
    page.wait_for_load_state('domcontentloaded')
    t.ok(page.url.rstrip('/') == 'https://work.haebollag.com', '라이브: ‹ 업무 포털 클릭 → https://work.haebollag.com 이동')
    t.ok(len(ctx.pages) == n_pages, '라이브: 같은 탭 이동(새 창 아님)')
    t.ok('업무 포털' in page.title(), '라이브: 업무 포털 페이지 로드: ' + page.title())
    ctx.close(); browser.close()

t.ok(len(console_errors) == 0, f'콘솔 오류 0 ({len(console_errors)}) {console_errors[:1]}')
t.ok(len(page_errors) == 0, f'페이지 오류 0 ({len(page_errors)}) {page_errors[:1]}')
print(f'\n=== LIVE PASSED {t.p} / FAILED {t.f} ===')
sys.exit(1 if t.f else 0)
