# 해볼락 재고 (stock.haebollag.com)

지역청년문화 사회적협동조합 **해볼락** 재고 관리 PWA — 2026-12-29 **실서비스 전환 완료**.

```
https://stock.haebollag.com
  → Cloudflare Access (Google 로그인 · @haebollag.com · haebollag@gmail.com 외 팀원)
  → Cloudflare Pages `haebollag-stock` (정적 파일 + `_worker.js`)
  → `_worker.js` (/api, /api/* 만): Access JWT → 이메일 → HMAC 봉투로 서명
  → Apps Script 웹앱 `해볼락 재고 API` (admin@haebollag.com 소유 · 나로 실행 · Anyone)
  → Google Sheets `2027년_해볼락_재고원장` (Items 22열 · StockLog 17열 · Settings 3열)
```

- **monday.com 토큰 게이트는 제거됐다.** 팀원은 Google 로그인(Access)만 하면 되고, API 토큰·보드 ID 가 없다.
- 화면은 `POST /api { action, payload }` 만 호출한다 — `me` · `listItems` · `listLog` · `createItem` · `updateItem` · `stockIn` · `stockOut` · `adjustStock` · `archiveItem` · `restoreItem`
- **카테고리 5종 · 카테고리 필터 · 플로팅 `+` 버튼(FAB)** — 카테고리는 `완제품·원자재·사무·행사·기타` 5종(설정 시트 `categories`, 2026-12-31 확정 · `장비`는 회계구분 `유형자산`과 겹쳐 제외). 홈에 회계구분 칩 아래 **카테고리 필터 칩 줄**(`전체` + 설정 카테고리 + 기존 품목이 쓰는 예전 값)이 있고 390px에서 줄바꿈으로 전부 보인다(회계구분 필터와 조합 가능 · 카운트는 현재 회계구분 필터 기준). 품목이 목록 밖 예전 카테고리 값을 쓰고 있어도 필터에 나타나고, `품목 수정` 은 그 값을 그대로 둔 채 저장할 수 있다(`updateItem` 은 현재 값을 유지하면 목록 검증을 건너뜀 · 다른 값으로 바꿀 때만 5종 중에서 고름). 홈 오른쪽 아래 **플로팅 `+` 버튼(`#fabAdd`)** 은 목록을 끝까지 내려도 항상 보이고(탭바 위 · `env(safe-area-inset-bottom)` 반영), 누르면 품목 추가 시트가 열린다. 시트 열림(`body.no-scroll`)·보관함 열림·다른 탭에서는 숨김. 하단 목록이 가리지 않도록 `main` 하단 padding 156px + safe-area. 상단 `보관함`·`+ 품목 추가` 버튼은 그대로 유지.
- **재고 출력(홈 `🖨️ 출력` 버튼)** — 홈 상단 `.addrow`(`🗃️ 보관함 N` · `🖨️ 출력` · `+ 품목 추가`)의 `🖨️ 출력` 알약 버튼(`#exportBtn`, `data-act="openExport"`) → 출력 선택 바텀시트(`#exportSheet`)에서 두 가지를 큰 카드로 고른다. 둘 다 **지금 활성 품목 전체**(회계구분·카테고리 필터 무관 · 보관 품목 제외) 기준이다. ① `🖨️ 재고 현황표 인쇄 / PDF` — 숨은 `#printArea` 에 인쇄용 DOM(`buildPrintHtml`)을 만들고 `window.print()`(A4 가로 `@page{size:A4 landscape; margin:12mm}` · `@media print` 에서 `body>*:not(#printArea){display:none}` 로 앱 UI 숨김 · `thead` 페이지마다 반복 · 행 잘림 방지). 표 컬럼: `ID·품목명·카테고리·회계구분·사무실·위탁·총재고·단위·기준원가·재고금액`, 머리말에 기준일시·원본·출력자·총 품목/총 재고금액/보관 제외/회계구분별 종수, 하단 `합계 (N종)` 행(사무실·위탁·총재고·재고금액 합계, 비회계·유형자산은 `—`). `beforeprint` 마다 DOM 갱신. ② `📥 현재 재고 목록 CSV` — UTF-8 BOM CSV, 파일명 `해볼락_현재재고_YYYY-MM-DD.csv`, 헤더 `ID,품목명,카테고리,회계구분,단위,사무실,위탁,총재고,기준원가,재고금액`(+ 값이 있을 때만 `보관위치`,`메모`), 정렬은 카테고리 순 → 품목명 순. `월말 정산` 탭은 기존 `엑셀용 4숫자 복사` · `전체 CSV 다운로드`(기간 이력 CSV)만 둔다(중복 출력 블록 없음).
- **보관함 보기·복원** — 홈 상단 `🗃️ 보관함 (N)` 알약 버튼 → `listItems { includeArchived: true }` 로 받아 활성/보관을 분리(`state.items` / `state.archivedItems`)해 **보관된 품목만** 카드로 보여 준다(품목명·카테고리·회계구분 재고/비회계/유형자산·단위·보관 일시·`복원 (목록으로 꺼내기)`). 보관 품목은 홈 목록·재고 합계·부족 알림에 섞이지 않는다. 복원은 `window.confirm` → `restoreItem { itemId }` → 이력에 `UPDATE / 복원` 배지, 성공 시 홈 목록·보관함 카운트 자동 갱신.
- **중복 이름은 활성(active) 품목끼리만 차단** — 보관(archived) 품목은 `assertUniqueName_`(GAS)·프런트 중복 검사에서 빠지므로 보관된 품목과 같은 이름으로 바로 신규 등록할 수 있다. 이름 비교는 `nameKey_`(앞뒤 공백 제거·연속 공백 1칸·대소문자 무시)로 정규화한다. 충돌하면 서버가 `error.details.conflict = { id, name, totalQty, unit, status }` 를 함께 돌려주고, 화면(품목 추가·수정·보관함 복원)은 충돌 품목의 **이름·ID·현재 재고**와 `"그 품목을 수정하거나 보관(숨김)하면 같은 이름으로 다시 등록할 수 있어요."` 안내 + 인라인 **`수정 열기`** 버튼을 보여 준다(이름 입력 중에도 실시간 표시).
- **재고가 남아 있어도 바로 보관** — `품목 수정` 시트 맨 아래에 항상 `품목 보관` 버튼이 있고, 재고(사무실+위탁)가 남아 있으면 **`품목 보관 (0으로 정정 후 숨김)`** 으로 표시한다. 누르면 `"현재 재고 N단위를 0으로 정정(로스 제외)하고 보관함으로 이동합니다. 기록은 남고, 같은 이름으로 다시 등록할 수 있어요."` 확인창 뒤 `archiveItem { itemId, zeroOut: true }` 한 번으로 **재고 0 정정(`ADJUST / 조정` 로그) + 보관(`ARCHIVE / 보관` 로그)** 을 원자적으로 처리한다(로스 제외 · 이력 2줄). 목록 카드에는 삭제·보관 버튼을 두지 않는다.
- **수량 오류 정정(로스 제외)** — `품목 수정` 시트의 접이식 `수량 오류 정정 (로스 제외)` 영역: 올바른 사무실 수량(0 이상 정수) + 정정 사유(필수) → `adjustStock mode=set` → 이력에 **`조정`**(`ADJUST`)으로 차이·사유 기록, 월말 정산 **로스에서 제외**(로스 = 파손 + 실사 감소분만). 0으로 정정하면 수정 시트가 다시 열려 바로 `품목 보관` 가능.
- **새 품목 단위는 빈칸 시작** — `품목 추가` 폼의 `단위` 기본값 없음(placeholder `직접 입력 또는 아래 칩 선택`), 카테고리를 바꿔도 자동으로 채우지 않음. 단위 없이 저장하면 `단위를 선택하거나 입력해 주세요` 안내(프런트·GAS `createItem` 모두 단위 필수).
- 회계구분 3분류 — 화면 라벨 **`재고` / `비회계` / `유형자산`**(상단 필터 칩 4개: 전체/재고/비회계/유형자산)
  - 화면 라벨 `재고`의 내부 값·API·시트 `회계구분` 열 값은 **`자산`** 그대로다(`ACCT_LABELS`·`acctLabel()` 로 표시만 `재고` — Apps Script·시트 호환 유지, `유형자산`은 그대로)
  - `재고`(내부값 `자산`): 수량 × 기준단가 → 재고자산 합계에 포함 · 부족 배지
  - `비회계`: 수량만 추적 · 재고금액 0원 · 합계 제외 · 부족 배지 유지
  - `유형자산`: 취득일·취득가액·내용연수·감가상각누계액(수기 입력) → 장부가액 = `max(0, 취득가액 − 감가상각누계액)` · 합계 제외 · 정액법 참고값 표시(저장 안 함) · 상각완료 배지
- 품목 추가·수정 폼의 `단위` 입력칸 바로 아래 **원터치 단위 칩**(`개`·`박스`·`세트`·`장`·`롤`·`g`) — 탭하면 입력칸에 바로 입력·현재 값과 같은 칩은 선택 표시, 직접 입력(권·대·kg·m 등)도 그대로 가능. 추가 폼은 빈칸으로 시작해 선택된 칩이 없다.
- 품목 0종이면 깔끔한 빈 상태(첫 품목 등록 CTA). 권한 없는 계정은 `FORBIDDEN` 안내 카드(토큰 입력 아님).

## 구조 (저장소 루트)
- `index.html` — 앱 전체(HTML+CSS+JS 인라인). 서버 API(`/api`)만 사용, localStorage 에 토큰·보드 ID 저장 없음.
- `_worker.js` — Cloudflare Pages **Advanced Mode Worker** (루트). `cloudflare/proxy-function.js`(소스) + 진입점 래퍼.
- `_routes.json` — `/api` · `/api/*` 만 Worker 로 보내고 나머지 정적 파일은 `env.ASSETS` 로 그대로 서빙.
- `cloudflare/proxy-function.js` · `cloudflare/build_worker.py` — 프록시 소스와 `_worker.js` 재생성 스크립트(`python3 cloudflare/build_worker.py`).
- `manifest.json`, `sw.js` — PWA(설치 가능). 서비스워커는 **네트워크 우선**, `/api`·비GET·타 origin 요청은 가로채지/캐시하지 않음 · 캐시 `haebollag-stock-v11`.
- `_headers` — CSP `connect-src 'self'`(monday 제거), nosniff, frame-ancestors none, index/sw no-cache.
- `.github/workflows/deploy-cloudflare-pages.yml` — main push 시 dist(루트 `*.html`·`*.js`·`*.json`·`_headers` 복사 → `_worker.js`·`_routes.json` 포함) → `wrangler pages deploy --project-name=haebollag-stock`. `index.html`·`_headers` 가 없거나 내부 파일이 섞이면 배포 중단.
- `test/test_verify.py` + `test/mock_stock_api.py` — 로컬 HTTP + 모의 `/api` + Playwright 검증 (414 PASS / 0 FAIL · `test/run.log`). GAS 순수 함수 스모크 `haebollag-stock-sheets/test/test_stock_gs_smoke.py` 326 PASS / 0 FAIL.
- `preview/` — 로컬/라이브 스크린샷(`local_17_home_export_btn_390x844.png` 홈 출력 버튼 · `local_18_export_sheet_390x844.png` 출력 선택 시트 · `local_19_print_preview.pdf`/`.png` A4 가로 인쇄 미리보기).

## 계산 규칙 (서버 = `haebollag-stock-sheets/gas/Code.gs`)
- 입고: 가중평균 `(기존수량×기존평균 + 입고수량×입고단가)/(기존수량+입고수량)`, `IN/입고` 로그.
- 출고: `stockOut` `판매|위탁|행사|증정|파손`. 판매는 판매가 필수·마진 = `round((판매가−단가)×수량)` · 단가 = 기준원가>0 ? 기준원가 : 평균. **초과 출고는 CONFLICT 로 차단**. 위탁은 사무실 −, 위탁 +.
- 위탁 정산: `adjustStock mode=consignSettle` 남은 수량 → 판매 수량 = 위탁 − 남은 → `OUT/판매` 로그(위탁변동 −).
- 실사: `adjustStock mode=count` 남은 수량 → 변동분만 `ADJUST/실사` 로그(0이면 로그 없음).
- 품목 추가: `createItem` — `unit` 필수(빈칸이면 `VALIDATION '단위를 선택하거나 입력해 주세요.'`, 카테고리 기본 단위 자동 대입 없음).
- 품목 수정: `updateItem`(이름·카테고리·단위·적정재고·기준원가·보관위치·메모·회계구분·취득일·취득가액·내용연수·감가상각누계액) · 수량·평균단가는 불변.
- 수량 오류 정정: `adjustStock mode=set` 새 사무실 수량 + 사유 필수 → `ADJUST/조정` 로그(로스 제외 · `실사`와 구분).
- 보관: `archiveItem` 재고(사무실+위탁) 0 일 때. `zeroOut: true` 면 남은 재고를 0으로 정정(조정)하고 보관(같은 Lock 안에서 이력 `ADJUST / 조정` + `ARCHIVE / 보관` 두 줄 · `zeroMemo` 사유).
- 복원: `restoreItem` 보관(`archived`) 품목만 → `active`. 같은 이름의 활성 품목이 있으면 `CONFLICT`. 이력 `UPDATE / 복원`(수량 변동 0).
- 월말 4숫자(기간 = 거래일자): 매입액 = Σ IN `변동수량×스냅샷` + Σ CREATE(변동>0) `변동수량×스냅샷` / 매출원가 = Σ OUT·판매 `q×스냅샷` (q = −(변동수량+위탁변동)) / 매출 = Σ q×판매가 / 로스 = 파손 + 실사 감소분 / 기말재고 = `listItems.inventoryValue`(자산만) · 유형자산 장부가액은 참고.
- 엑셀용 4숫자 TSV 복사 + BOM UTF-8 CSV(`날짜,유형,품목명,품목 ID,수량,매입단가 스냅샷,판매가,마진,거래처·메모,담당자`, 수량 = 변동수량+위탁변동).
- 현재 재고 출력: 인쇄용 현황표(재고금액 = 총재고 × 기준원가[없으면 평균 매입단가] · 회계구분 재고만 합계 · 총재고 합계는 단위 혼합 참고값) · 현재 재고 CSV(`해볼락_현재재고_YYYY-MM-DD.csv`, UTF-8 BOM).

## 로컬 검증
```bash
cd test && LD_LIBRARY_PATH=/workspace/.local/sysroot/usr/lib/x86_64-linux-gnu python3 test_verify.py
# === RESULT: 414 PASS / 0 FAIL ===
```

## 업무 포털 복귀 버튼
- 상단 헤더 왼쪽에 **`‹ 업무 포털`** 필 버튼(`https://work.haebollag.com`, 같은 창 이동). 접근 권한 없음 카드에도 같은 버튼. 320px 좁은 폭에서도 가로 넘침 0.

## 배포
- GitHub `haebollag/haebollag-stock` main push → GitHub Actions `Deploy to Cloudflare Pages` → Cloudflare Pages `haebollag-stock` (커스텀 도메인 `stock.haebollag.com`, Cloudflare Access 앱 `해볼락 재고 관리`).
- Cloudflare Pages 환경변수 4개(`GAS_ENDPOINT`, `PROXY_SECRET`, `ACCESS_AUD`, `ACCESS_TEAM_DOMAIN`) — 값은 저장소에 없다.
- 이전 monday.com 보드 2개(`5033096366`, `5033096412`)는 삭제됐고 롤백 대상이 아니다(2026-12-28 정리).
