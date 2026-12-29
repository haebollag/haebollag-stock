/**
 * Cloudflare Pages Function — `/api/*` → Apps Script 프록시 (해볼락 재고 · 통일 초안 · 미배포)
 *
 * 설치 (Cloudflare Pages 프로젝트, 저장소 루트 기준):
 *   이 파일을  functions/api/[[path]].js  로 복사한다.
 *   그러면 브라우저의  POST https://stock.haebollag.com/api  요청이 이 함수로 온다.
 *   (내부결재 approval 의 cloudflare/proxy-function.js 와 같은 패턴·같은 봉투 형식)
 *
 * 이 함수가 하는 일
 *   1) Cloudflare Access 가 붙어 있는 상태에서, 로그인한 사람의 이메일을 확인한다.
 *        · Cf-Access-Jwt-Assertion 헤더(JWT)를 팀 인증서(https://<team>/cdn-cgi/access/certs)로 검증(RS256)
 *        · 검증이 안 되면 Access 가 넣어 주는 Cf-Access-Authenticated-User-Email 헤더로 폴백
 *          (이 헤더는 프록시(주황 구름) + Access 앱이 켜진 호스트에서만 Cloudflare 가 넣고, 외부에서 보낸 값은 지운다)
 *   2) 브라우저가 보낸 { action, payload } 를 data 문자열로 만들고, 요청마다 HMAC 서명 봉투를 만든다:
 *        sig = base64( HMAC-SHA256( PROXY_SECRET, ts + "\n" + email + "\n" + nonce + "\n" + data ) )
 *        { ts, email, nonce, sig, data }
 *   3) Apps Script 웹 앱(GAS_ENDPOINT)에 POST → 응답 JSON 을 그대로 돌려준다.
 *
 *   ※ 허용 계정·권한(누가 재고를 쓰고 고칠 수 있는지)은 이 함수가 아니라
 *      Apps Script 의 Settings 탭(adminEmails ∪ memberEmails)이 최종 판단한다.
 *      (2026-12-28 확정: 재고 수정 = 백승열·정지수·이산하 3인 / 관리자 = admin@ + himiki@)
 *
 * 환경 변수 (Cloudflare Pages → Settings → Variables and Secrets) — ★ 값은 여기에 적지 않는다
 *   GAS_ENDPOINT        ★secret  Apps Script 웹 앱 …/exec URL
 *   PROXY_SECRET        ★secret  Apps Script 스크립트 속성 PROXY_SECRET 과 같은 값
 *   ACCESS_AUD                  Cloudflare Access 앱(stock.haebollag.com)의 Application Audience (AUD) Tag
 *   ACCESS_TEAM_DOMAIN          기본 haebollag.cloudflareaccess.com
 *
 * 의존성 0 (표준 WebCrypto · fetch 만 사용).
 */

var jwksCache = { team: '', at: 0, keys: [] };

function json(status, obj) {
  return new Response(JSON.stringify(obj), {
    status: status,
    headers: { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' }
  });
}

function b64uToBytes(s) {
  s = String(s).replace(/-/g, '+').replace(/_/g, '/');
  while (s.length % 4) s += '=';
  var bin = atob(s);
  var out = new Uint8Array(bin.length);
  for (var i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

function bytesToB64(buf) {
  var bytes = new Uint8Array(buf);
  var s = '';
  for (var i = 0; i < bytes.length; i++) s += String.fromCharCode(bytes[i]);
  return btoa(s);
}

async function hmacB64(secret, message) {
  var enc = new TextEncoder();
  var key = await crypto.subtle.importKey('raw', enc.encode(secret), { name: 'HMAC', hash: 'SHA-256' }, false, ['sign']);
  var sig = await crypto.subtle.sign('HMAC', key, enc.encode(message));
  return bytesToB64(sig);
}

async function accessJwk(team, kid) {
  var now = Date.now();
  if (jwksCache.team !== team || now - jwksCache.at > 3600 * 1000 || !jwksCache.keys.length) {
    var res = await fetch('https://' + team + '/cdn-cgi/access/certs');
    if (!res.ok) return null;
    var data = await res.json();
    jwksCache = { team: team, at: now, keys: (data && data.keys) || [] };
  }
  var keys = jwksCache.keys;
  for (var i = 0; i < keys.length; i++) if (keys[i].kid === kid) return keys[i];
  return keys[0] || null;
}

async function verifyAccessJwt(token, env) {
  try {
    var team = env.ACCESS_TEAM_DOMAIN || 'haebollag.cloudflareaccess.com';
    var parts = String(token).split('.');
    if (parts.length !== 3) return null;
    var header = JSON.parse(new TextDecoder().decode(b64uToBytes(parts[0])));
    var payload = JSON.parse(new TextDecoder().decode(b64uToBytes(parts[1])));
    var now = Math.floor(Date.now() / 1000);
    if (!payload.exp || payload.exp < now - 30) return null;
    if (payload.iss !== 'https://' + team && payload.iss !== team) return null;
    if (env.ACCESS_AUD) {
      var aud = Array.isArray(payload.aud) ? payload.aud : [payload.aud];
      if (aud.indexOf(env.ACCESS_AUD) < 0) return null;
    }
    var jwk = await accessJwk(team, header.kid);
    if (!jwk) return null;
    var key = await crypto.subtle.importKey('jwk', jwk, { name: 'RSASSA-PKCS1-v1_5', hash: 'SHA-256' }, false, ['verify']);
    var ok = await crypto.subtle.verify('RSASSA-PKCS1-v1_5', key, b64uToBytes(parts[2]), new TextEncoder().encode(parts[0] + '.' + parts[1]));
    if (!ok) return null;
    return String(payload.email || '').toLowerCase() || null;
  } catch (e) {
    return null;
  }
}

async function identityFromAccess(context, env) {
  var request = context.request;
  var token = request.headers.get('Cf-Access-Jwt-Assertion');
  if (token) {
    var verified = await verifyAccessJwt(token, env);
    if (verified) return verified;
  }
  var headerEmail = request.headers.get('Cf-Access-Authenticated-User-Email');
  if (headerEmail) return String(headerEmail).trim().toLowerCase();
  return null;
}

export async function onRequestPost(context) {
  var request = context.request;
  var env = context.env || {};

  if (!env.GAS_ENDPOINT || !env.PROXY_SECRET) {
    return json(500, { ok: false, error: { code: 'CONFIG', message: '프록시 환경 변수(GAS_ENDPOINT · PROXY_SECRET)가 비어 있어요.' } });
  }

  var email = await identityFromAccess(context, env);
  if (!email) return json(401, { ok: false, error: { code: 'UNAUTHORIZED', message: 'Google 로그인이 필요해요 — 다시 로그인해 주세요.' } });

  var body = null;
  try { body = await request.json(); } catch (e) { body = null; }
  if (!body || typeof body !== 'object') return json(422, { ok: false, error: { code: 'VALIDATION', message: '요청 형식이 올바르지 않아요.' } });

  var action = String(body.action || '');
  var payload = (body.payload && typeof body.payload === 'object') ? body.payload : {};
  if (!action) return json(422, { ok: false, error: { code: 'VALIDATION', message: 'action 이 비어 있어요.' } });

  var dataStr = JSON.stringify({ action: action, payload: payload });
  var ts = Math.floor(Date.now() / 1000);
  var nonce = crypto.randomUUID();
  var sig = await hmacB64(env.PROXY_SECRET, String(ts) + '\n' + email + '\n' + nonce + '\n' + dataStr);
  var envelope = JSON.stringify({ ts: ts, email: email, nonce: nonce, sig: sig, data: dataStr });

  var gasRes;
  try {
    gasRes = await fetch(env.GAS_ENDPOINT, {
      method: 'POST',
      redirect: 'follow',
      headers: { 'Content-Type': 'text/plain;charset=utf-8' },
      body: envelope
    });
  } catch (e) {
    return json(502, { ok: false, error: { code: 'UPSTREAM', message: '백엔드에 연결하지 못했어요. 잠시 뒤 다시 시도해 주세요.' } });
  }
  var text = await gasRes.text();
  try {
    var parsed = JSON.parse(text);
    return json(200, parsed);
  } catch (e) {
    return json(502, { ok: false, error: { code: 'UPSTREAM', message: '백엔드 응답을 읽지 못했어요.' } });
  }
}

export async function onRequestGet() {
  return json(405, { ok: false, error: { code: 'METHOD', message: 'POST로만 사용할 수 있어요.' } });
}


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
