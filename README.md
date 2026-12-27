# 해볼락 재고 (stock.haebollag.com)

지역청년문화 사회적협동조합 **해볼락** 재고 관리 PWA.
monday.com 비공개 보드 2개(`재고 품목`, `입출고 이력`)와 사용자의 개인 API 토큰으로 동작하는 **단일 정적 사이트**입니다.

## 구조
- `index.html` — 앱 전체(HTML+CSS+JS 인라인). 토큰은 브라우저 `localStorage`에만 저장, 서버 없음.
- `manifest.json`, `sw.js` — PWA(설치 가능). 서비스워커는 **네트워크 우선**, `api.monday.com`·비GET 요청은 절대 캐시하지 않음.
- `staticwebapp.config.json` — Azure Static Web Apps 설정(CSP `connect-src 'self' https://api.monday.com`, `sw.js`·`index.html` no-cache).
- `make_icons.py` → `icon-192.png`, `icon-512.png`, `icon-maskable-512.png`, `apple-touch-icon.png`, `favicon-32.png` (Pillow 직접 렌더링)
- `test/test_verify.py` — 로컬 HTTP 서버 + 모의 `api.monday.com/v2`(Playwright) 검증 188건
- `test/mock_monday.py`, `test/verify_live.py` — 모의 백엔드 / 라이브 검증

## monday.com 보드 (2026-12-25 생성, 비공개 · 구성원 백승열·이산하·정지수)
- 재고 품목 `5033096366` — 컬럼: 구분(status) `status`, 현재 수량 `numeric_mmacfm06`, 위탁 수량 `numeric_mmacybsj`, 평균 매입단가 `numeric_mmac6p5x`, 기준 원가 `numeric_mmac2tz5`, 부족 기준 `numeric_mmaczbbr`, 단위 `text_mmac5gtp`, 담당자 `person`, 비고 `text_mmacefea`
- 입출고 이력 `5033096412` — 날짜 `date_mmac57bc`, 유형(status: 입고·판매·위탁·행사·증정·파손·실사) `color_mmacz28t`, 품목명 `text_mmac11vj`, 품목 ID `text_mmac1prz`, 수량 `numeric_mmacw9zs`, 매입단가 스냅샷 `numeric_mmac1cxh`, 판매가 `numeric_mmacaaqv`, 마진 `numeric_mmacysaw`, 거래처·메모 `text_mmaczjbs`, 담당자 `multiple_person_mmacyd4`

보드 ID는 `index.html`의 `CFG` 기본값이며, 앱 내 설정 화면에서 바꿀 수 있습니다. **API 토큰은 코드·저장소에 어디에도 없습니다.**

## 계산 규칙
- 입고: `(기존수량×기존평균 + 입고수량×입고단가) / (기존수량+입고수량)` → 평균 매입단가 갱신, 이력에 입고단가 스냅샷.
- 품목 추가(홈 `+ 품목 추가`): monday `재고 품목` 보드에 `create_item` — 완제품 그룹 `topics` · 원자재 그룹 `group_mmacr1vs`, 담당자 정지수(`124053756`), 구분별 기본 단위/부족 기준(완제품 개·5, 원자재 롤·2). 초기 수량 > 0이면 `입출고 이력`에 `입고`·`초기 등록` 이력 1건을 함께 남김(스냅샷 = 매입 단가, 비회계 `0원`도 수량이 있으면 이력 남겨 투명하게). 초기 수량 0이면 품목만 등록.
- 판매: 그 시점의 단가(기준원가가 0보다 크면 기준원가, 아니면 평균 매입단가)를 `매입단가 스냅샷`으로 영구 기록, `마진 = (판매가 − 스냅샷)×수량`.
- 위탁: 사무실 수량 −, 위탁 수량 + (총 재고 유지). 위탁 정산은 매장 남은 수량만 입력 → `판매 수량 = 위탁 − 남은`, 판매 이력 생성, 남은 수량은 위탁 유지.
- 실사: 남은 수량 입력 → 차이를 `실사` 이력으로 기록(로스에 포함). 원자재는 `새 롤 개봉 (−1)`·`테스트·실패 인쇄` 칩 제공.
- 월말 정산 4숫자: 매입액(입고), 매출원가(판매×스냅샷), 기말재고((사무실+위탁)×기준단가), 로스(파손+실사>0 × 스냅샷). 엑셀용 TSV 복사 + BOM 포함 UTF-8 CSV 다운로드.

## 로컬 검증
```bash
cd test && LD_LIBRARY_PATH=/workspace/.local/sysroot/usr/lib/x86_64-linux-gnu python3 test_verify.py
```
(결과: 188/188 PASS, 콘솔·페이지 오류 0)

## 업무 포털 복귀 버튼
- 상단 헤더 왼쪽과 토큰 입력 게이트 왼쪽 위에 **`‹ 업무 포털`** 필 버튼(`https://work.haebollag.com`, 같은 창 이동). finance·hr 앱과 같은 톤·크기(12.5px, 높이 32px, 터치 영역 약 44px). 320px 좁은 폭에서도 헤더 한 줄 유지·가로 넘침 0.

## 배포
GitHub `haebollag/haebollag-stock` → Azure Static Web Apps `haebollag-stock` → Squarespace DNS `stock` CNAME → `https://stock.haebollag.com`

## 배포 상태 (2026-12-25)
- 라이브: https://stock.haebollag.com (HTTPS 200, 인증서 CN=stock.haebollag.com, GeoTrust TLS RSA CA G1, 2026-12-25~2027-06-25; http→301)
- GitHub: https://github.com/haebollag/haebollag-stock (public) · 워크플로 `.github/workflows/azure-static-web-apps-lemon-sand-01d146810.yml` (push 시 자동 배포)
- Azure Static Web App: `haebollag-stock` · 리소스 그룹 `haebollag-stock_group` · Free · centralus · 기본 주소 https://lemon-sand-01d146810.4.azurestaticapps.net
- Squarespace DNS: `CNAME stock → lemon-sand-01d146810.4.azurestaticapps.net` 1건만 추가(기존 www·monday·MX·SPF·DKIM·@ 불변)
- GitHub App(pickle) 접근 저장소에 `haebollag-stock` 추가(권한 승인 후 푸시 완료)
- 라이브 검증: `test/verify_live.py` → 53/53 PASS (실서버 헤더·sha256 일치·CSP·manifest·아이콘·SW 제어·캐시 v4에 api.monday.com 없음·Playwright 흐름·`+ 품목 추가`→`create_item` payload·초기 등록 이력·목록 즉시 반영·`‹ 업무 포털` 버튼 노출 및 클릭 → https://work.haebollag.com 같은 탭 이동)
- 스크린샷: `preview/live_stock_01_auth.png`, `preview/live_stock_02_home.png`, `preview/live_stock_03_settle.png`, `preview/live_stock_04_add_item.png`, `preview/live_stock_back_to_work.png` (로컬: `preview/local_08_add_item_390x844.png`, `preview/local_09_add_item_1280x800.png`, `preview/local_10_back_to_work_390x844.png`, `preview/local_11_home_320x640.png`)
