#!/usr/bin/env python3
"""`cloudflare/proxy-function.js`(소스) → 저장소 루트 `_worker.js`(Cloudflare Pages Advanced Mode Worker) 생성.

워크플로(`.github/workflows/deploy-cloudflare-pages.yml`)는 루트의 `_worker.js`·`_routes.json` 을
정적 파일과 함께 dist 로 복사해 Cloudflare Pages 로 배포한다.
프록시 소스를 고치면 이 스크립트를 한 번 실행해 `_worker.js` 를 다시 만든다.

    python3 cloudflare/build_worker.py
"""
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
ROUTES = {"version": 1, "include": ["/api", "/api/*"], "exclude": []}
WRAPPER = """

/* ---- Cloudflare Pages Advanced Mode(_worker.js) 진입점 ----
 * /api, /api/* 만 이 Worker 로 들어온다(_routes.json). 나머지 정적 파일은 env.ASSETS 가 그대로 서빙. */
export default {
  async fetch(request, env, ctx) {
    var url = new URL(request.url);
    if (url.pathname === '/api' || url.pathname.indexOf('/api/') === 0) {
      if (request.method === 'POST') return onRequestPost({ request: request, env: env, ctx: ctx });
      return onRequestGet({ request: request, env: env, ctx: ctx });
    }
    return env.ASSETS.fetch(request);
  }
};
"""


def main():
    src = (HERE / 'proxy-function.js').read_text(encoding='utf-8')
    (ROOT / '_worker.js').write_text(src + WRAPPER, encoding='utf-8')
    (ROOT / '_routes.json').write_text(json.dumps(ROUTES, ensure_ascii=False), encoding='utf-8')
    print('wrote', ROOT / '_worker.js', 'and', ROOT / '_routes.json')


if __name__ == '__main__':
    main()
