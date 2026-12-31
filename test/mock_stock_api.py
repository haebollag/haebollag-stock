#!/usr/bin/env python3
"""해볼락 재고 `/api` 모의 백엔드 — `haebollag-stock-sheets/gas/Code.gs` 스펙을 파이썬으로 재현.

Playwright `page.route('**/api', ...)` 에서 이 모듈의 `handle(body)` 를 호출해
`POST /api {action, payload}` → `{ok:true,data}` / `{ok:false,error}` 를 돌려준다.
실제 시트·Apps Script·네트워크는 전혀 쓰지 않는다.
"""
import copy
import re
from datetime import date, timedelta

TODAY = '2026-12-29'
USER_NAMES = {
    'admin@haebollag.com': '시스템 관리자',
    'himiki@haebollag.com': '백승열',
    'wowgrow2026@haebollag.com': '정지수',
    'sanha432@haebollag.com': '이산하',
}
ALLOWED = set(USER_NAMES)
OUT_TYPES = ['판매', '위탁', '행사', '증정', '파손']
ACCOUNTING_TYPES = ['자산', '비회계', '유형자산']


class ApiFail(Exception):
    def __init__(self, code, message, details=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details


def name_key(v):
    return re.sub(r'\s+', ' ', str('' if v is None else v).strip()).lower()


def parse_num(v, label, required=False, gt=None, minimum=None, integer=False, dflt=None):
    if v is None or str(v).strip() == '':
        if required:
            raise ApiFail('VALIDATION', f'{label} 입력해 주세요.')
        return dflt
    s = str(v).replace(',', '').strip()
    if not re.fullmatch(r'[+-]?(\d+(\.\d+)?|\.\d+)', s):
        raise ApiFail('VALIDATION', f'{label} 숫자로 입력해 주세요.')
    n = float(s)
    if integer and int(n) != n:
        raise ApiFail('VALIDATION', f'{label} 정수로 입력해 주세요.')
    if gt is not None and not (n > gt):
        raise ApiFail('VALIDATION', f'{label} {gt}보다 크게 입력해 주세요.')
    if minimum is not None and n < minimum:
        raise ApiFail('VALIDATION', f'{label} {minimum} 이상으로 입력해 주세요.')
    return n


def round2(n):
    return round(float(n) + 1e-9, 2)


def round_qty(n):
    return round(float(n) + 1e-12, 3)


def parse_months(text):
    s = str(text or '').strip()
    if not s:
        return None
    m = re.fullmatch(r'(\d+(?:\.\d+)?)\s*년(?:\s*(\d+)\s*개월)?', s)
    if m:
        return int(round(float(m.group(1)) * 12 + (int(m.group(2)) if m.group(2) else 0)))
    m = re.fullmatch(r'(\d+)\s*개월', s)
    if m:
        return int(m.group(1))
    m = re.fullmatch(r'(\d+(?:\.\d+)?)', s)
    if m:
        return int(round(float(m.group(1)) * 12))
    return None


def valid_iso(s):
    try:
        date.fromisoformat(str(s))
        return True
    except Exception:
        return False


class MockStockApi:
    def __init__(self, email='himiki@haebollag.com', today=TODAY):
        self.email = email
        self.today = today
        self.requests = []
        self.calls = []          # action names in order
        self.network_down = False
        self.force_status = None  # (http_status, dict) — 강제 응답
        self.settings = {
            'categories': ['완제품', '원자재', '사무', '행사', '기타'],
            'units': ['개', '롤', '박스', '세트'],
            'defaultUnits': {'완제품': '개', '원자재': '롤'},
            'defaultMins': {'완제품': 5, '원자재': 2},
        }
        self.items = []
        self.logs = []
        self._item_seq = 0
        self._log_seq = 0

    # ── helpers ──────────────────────────────────────────────
    def _actor(self):
        return (self.email.lower(), USER_NAMES.get(self.email.lower(), self.email.lower()))

    def _ok(self, data):
        return 200, {'ok': True, 'data': data}

    def _err(self, code, message, details=None):
        err = {'code': code, 'message': message}
        if details is not None:
            err['details'] = details
        return 200, {'ok': False, 'error': err}

    def _dup_fail(self, name, it, code='VALIDATION'):
        t = self._total_qty(it)
        msg = (f"이미 같은 이름의 품목이 있어요: {name} ({it['id']} · 현재 재고 {t:g}{it['unit']}) — "
               '그 품목을 수정하거나 보관(숨김)하면 같은 이름으로 다시 등록할 수 있어요.')
        raise ApiFail(code, msg, {'conflict': {'id': it['id'], 'name': it['name'], 'totalQty': t, 'unit': it['unit'], 'status': it.get('status') or 'active'}})

    def _item(self, item_id):
        for it in self.items:
            if it['id'] == str(item_id or '').strip():
                return it
        raise ApiFail('NOT_FOUND', '품목을 찾을 수 없어요.')

    def _active_item(self, item_id):
        it = self._item(item_id)
        if it['status'] != 'active':
            raise ApiFail('CONFLICT', '보관된 품목이에요 — 재고를 바꿀 수 없어요.')
        return it

    @staticmethod
    def acct_of(it):
        return it.get('accountingType') or '자산'

    def _cost_basis(self, it):
        return it['baseCost'] if it['baseCost'] > 0 else it['avg']

    def _total_qty(self, it):
        return round_qty(it['qty'] + it['consign'])

    def _is_low(self, it):
        if self.acct_of(it) == '유형자산':
            return False
        return it['minStock'] > 0 and self._total_qty(it) <= it['minStock']

    def _value(self, it):
        if self.acct_of(it) != '자산':
            return 0
        return round2(self._total_qty(it) * self._cost_basis(it))

    def _book_value(self, it):
        return round2(max(0, float(it.get('acquisitionCost') or 0) - float(it.get('accumDepr') or 0)))

    def _suggested(self, it):
        if self.acct_of(it) != '유형자산':
            return None
        cost = float(it.get('acquisitionCost') or 0)
        months = parse_months(it.get('usefulLife'))
        acq = str(it.get('acquiredDate') or '')
        if not (cost > 0) or not months or not valid_iso(acq):
            return None
        a = date.fromisoformat(acq)
        r = date.fromisoformat(self.today)
        if r < a:
            return 0
        elapsed = (r.year - a.year) * 12 + (r.month - a.month)
        if r.day < a.day:
            elapsed -= 1
        elapsed = max(0, min(months, elapsed))
        return int(round(cost * elapsed / months))

    def public_item(self, it):
        t = self.acct_of(it)
        bv = self._book_value(it)
        acq = float(it.get('acquisitionCost') or 0)
        return {
            'id': it['id'], 'name': it['name'], 'category': it['category'], 'unit': it['unit'],
            'qty': it['qty'], 'consign': it['consign'], 'totalQty': self._total_qty(it), 'minStock': it['minStock'],
            'avg': it['avg'], 'baseCost': it['baseCost'], 'costBasis': round2(self._cost_basis(it)),
            'value': self._value(it), 'low': self._is_low(it),
            'accountingType': t, 'acquiredDate': it.get('acquiredDate') or '',
            'acquisitionCost': acq, 'usefulLife': it.get('usefulLife') or '',
            'usefulLifeMonths': parse_months(it.get('usefulLife')),
            'accumDepr': float(it.get('accumDepr') or 0), 'bookValue': bv,
            'fullyDepreciated': t == '유형자산' and acq > 0 and bv == 0,
            'suggestedAccumDepr': self._suggested(it),
            'location': it.get('location') or '', 'note': it.get('note') or '',
            'status': it['status'], 'legacyId': '',
            'createdAt': it['createdAt'], 'updatedAt': it['updatedAt'], 'updatedBy': it['updatedBy'],
        }

    def _public_settings(self):
        s = self.settings
        return {
            'categories': list(s['categories']), 'units': list(s['units']),
            'defaultUnits': dict(s['defaultUnits']), 'defaultMins': dict(s['defaultMins']),
            'accountingTypes': list(ACCOUNTING_TYPES),
        }

    def _summary(self):
        active = [it for it in self.items if it['status'] == 'active']
        out = {'activeCount': len(active), 'archivedCount': len(self.items) - len(active), 'lowCount': 0,
               'inventoryValue': 0.0, 'fixedAssetCost': 0.0, 'fixedAssetAccumDepr': 0.0, 'fixedAssetBookValue': 0.0,
               'fixedAssetCount': 0, 'nonAccountingCount': 0, 'assetCount': 0}
        for it in active:
            if self._is_low(it):
                out['lowCount'] += 1
            t = self.acct_of(it)
            if t == '유형자산':
                out['fixedAssetCost'] += float(it.get('acquisitionCost') or 0)
                out['fixedAssetAccumDepr'] += float(it.get('accumDepr') or 0)
                out['fixedAssetBookValue'] += self._book_value(it)
                out['fixedAssetCount'] += 1
            elif t == '비회계':
                out['nonAccountingCount'] += 1
            else:
                out['assetCount'] += 1
                out['inventoryValue'] += self._value(it)
        for k in ('inventoryValue', 'fixedAssetCost', 'fixedAssetAccumDepr', 'fixedAssetBookValue'):
            out[k] = round2(out[k])
        return out

    def _next_item_id(self):
        m = 0
        for it in self.items:
            mm = re.fullmatch(r'IT-(\d+)', it['id'])
            if mm:
                m = max(m, int(mm.group(1)))
        return 'IT-%04d' % (m + 1)

    def _next_log_id(self):
        m = 0
        for lg in self.logs:
            mm = re.fullmatch(r'LG-(\d+)', lg['id'])
            if mm:
                m = max(m, int(mm.group(1)))
        return 'LG-%06d' % (m + 1)

    def _log(self, it, kind, detail_type, delta, after_qty, delta_consign, after_consign, memo,
             snapshot=None, price=None, margin=None, dt=None):
        email, name = self._actor()
        rec = {
            'id': self._next_log_id(), 'at': f'{self.today}T00:00:00.000Z',
            'itemId': it['id'], 'itemName': it['name'], 'kind': kind,
            'delta': round_qty(delta), 'afterQty': round_qty(after_qty), 'memo': memo or '',
            'actorEmail': email, 'actorName': name, 'date': dt or self.today,
            'detailType': detail_type, 'snapshot': snapshot, 'price': price, 'margin': margin,
            'deltaConsign': round_qty(delta_consign), 'afterConsign': round_qty(after_consign),
        }
        self.logs.append(rec)
        return copy.deepcopy(rec)

    def _check_date(self, v):
        s = str(v or '').strip()
        if not s:
            return self.today
        if len(s) > 10 and 'T' in s:
            s = s[:10]
        if not valid_iso(s):
            raise ApiFail('VALIDATION', '거래일자 형식이 올바르지 않아요 (YYYY-MM-DD).')
        if s > self.today:
            raise ApiFail('VALIDATION', f'거래일자는 오늘({self.today}) 이후로 고를 수 없어요.')
        return s

    def _check_acq_date(self, v):
        s = str(v or '').strip()
        if not s:
            return ''
        if not valid_iso(s):
            raise ApiFail('VALIDATION', '취득일 형식이 올바르지 않아요 (YYYY-MM-DD).')
        if s > self.today:
            raise ApiFail('VALIDATION', f'취득일은 오늘({self.today}) 이후로 고를 수 없어요.')
        return s

    # ── action handlers ─────────────────────────────────────
    def me(self):
        if self.email.lower() not in ALLOWED:
            raise ApiFail('FORBIDDEN', f'이 계정은 해볼락 재고를 쓸 수 없어요: {self.email.lower()}')
        email, name = self._actor()
        return {
            'user': {'email': email, 'name': name, 'isAdmin': email in ('admin@haebollag.com', 'himiki@haebollag.com')},
            'settings': self._public_settings(), 'mode': 'PROD', 'serverTime': f'{self.today}T00:00:00.000Z',
            'today': self.today, 'version': '0.6-2026-12-31',
        }

    def list_items(self, payload):
        include_archived = bool(payload.get('includeArchived') is True)
        active = [it for it in self.items if it['status'] == 'active']
        lst = list(self.items) if include_archived else list(active)
        cats = self.settings['categories']

        def key(it):
            c = cats.index(it['category']) if it['category'] in cats else 999
            return (c, it['name'])
        lst.sort(key=key)
        s = self._summary()
        out = {
            'mode': 'PROD', 'serverTime': f'{self.today}T00:00:00.000Z', 'today': self.today,
            'items': [self.public_item(it) for it in lst], 'version': '0.6-2026-12-31',
        }
        out.update(s)
        out['totalStockValue'] = s['inventoryValue']
        return out

    def list_log(self, payload):
        logs = list(self.logs)
        frm, to = str(payload.get('from') or ''), str(payload.get('to') or '')
        if frm and not valid_iso(frm):
            raise ApiFail('VALIDATION', '시작 날짜 형식이 올바르지 않아요 (YYYY-MM-DD).')
        if to and not valid_iso(to):
            raise ApiFail('VALIDATION', '끝 날짜 형식이 올바르지 않아요 (YYYY-MM-DD).')
        if frm:
            logs = [l for l in logs if not l['date'] or l['date'] >= frm]
        if to:
            logs = [l for l in logs if not l['date'] or l['date'] <= to]
        if payload.get('itemId'):
            logs = [l for l in logs if l['itemId'] == payload['itemId']]
        if payload.get('kind'):
            logs = [l for l in logs if l['kind'] == str(payload['kind']).upper()]
        if payload.get('detailType'):
            logs = [l for l in logs if l['detailType'] == payload['detailType']]
        logs.sort(key=lambda l: (l['date'], l['id']), reverse=True)
        total = len(logs)
        limit = max(1, min(5000, int(payload.get('limit') or 1000)))
        return {'mode': 'PROD', 'serverTime': f'{self.today}T00:00:00.000Z', 'logs': logs[:limit], 'total': total}

    def create_item(self, payload):
        name = str(payload.get('name') or '').strip()
        if not name:
            raise ApiFail('VALIDATION', '품목명을 입력해 주세요.')
        for it in self.items:
            if it['status'] == 'archived':
                continue  # 보관(archived) 품목은 중복 이름 체크에서 제외 — 활성 품목끼리만 차단
            if name_key(it['name']) == name_key(name):
                self._dup_fail(name, it)
        s = self.settings
        category = str(payload.get('category') or '').strip() or s['categories'][0]
        if category not in s['categories']:
            raise ApiFail('VALIDATION', '카테고리는 ' + ' · '.join(s['categories']) + ' 중 하나여야 해요.')
        accounting_type = str(payload.get('accountingType') or '자산').strip() or '자산'
        if accounting_type not in ACCOUNTING_TYPES:
            raise ApiFail('VALIDATION', '회계구분은 자산 · 비회계 · 유형자산 중 하나여야 해요.')
        unit = str(payload.get('unit') or '').strip()
        if not unit:
            raise ApiFail('VALIDATION', '단위를 선택하거나 입력해 주세요.')
        dmin = 0 if accounting_type == '유형자산' else s['defaultMins'].get(category, 0)
        min_stock = round_qty(parse_num(payload.get('minStock'), '적정재고', minimum=0, dflt=dmin) or 0)
        qty = round_qty(parse_num(payload.get('qty'), '초기 수량', minimum=0, dflt=0) or 0)
        avg = round2(parse_num(payload.get('avg', payload.get('price')), '매입 단가', minimum=0, dflt=0) or 0)
        base = round2(parse_num(payload.get('baseCost'), '기준 원가', minimum=0, dflt=0) or 0)
        acq_date = self._check_acq_date(payload.get('acquiredDate'))
        acq_cost = round2(parse_num(payload.get('acquisitionCost'), '취득가액', minimum=0, dflt=0) or 0)
        life = str(payload.get('usefulLife') or '').strip()
        if life and parse_months(life) is None:
            raise ApiFail('VALIDATION', '내용연수는 숫자(년) 또는 36개월 형식으로 입력해 주세요.')
        accum = round2(parse_num(payload.get('accumDepr'), '감가상각누계액', minimum=0, dflt=0) or 0)
        now = f'{self.today}T00:00:00.000Z'
        it = {
            'id': self._next_item_id(), 'name': name, 'category': category, 'unit': unit, 'qty': qty, 'minStock': min_stock,
            'location': str(payload.get('location') or '').strip(), 'note': str(payload.get('note') or '').strip(),
            'status': 'active', 'updatedAt': now, 'updatedBy': self.email.lower(), 'consign': 0, 'avg': avg,
            'baseCost': base, 'createdAt': now, 'accountingType': accounting_type, 'acquiredDate': acq_date,
            'acquisitionCost': acq_cost, 'usefulLife': life, 'accumDepr': accum,
        }
        self.items.append(it)
        tag = '' if accounting_type == '자산' else f'[{accounting_type}] '
        memo = tag + (('초기 등록' + (' · ' + it['note'] if it['note'] else '')) if qty > 0 else ('품목 등록' + (' · ' + it['note'] if it['note'] else '')))
        log = self._log(it, 'CREATE', '품목생성', qty, qty, 0, 0, memo, snapshot=(avg if qty > 0 else None))
        return {'item': self.public_item(it), 'log': log, 'changed': True}

    def update_item(self, payload):
        it = self._item(payload.get('id') or payload.get('itemId'))
        if it['status'] != 'active':
            raise ApiFail('CONFLICT', '보관된 품목은 수정할 수 없어요. 먼저 상태를 active로 되돌려 주세요.')
        changes = []
        nxt = copy.deepcopy(it)
        if 'name' in payload and payload['name'] is not None:
            name = str(payload['name']).strip()[:80]
            if not name:
                raise ApiFail('VALIDATION', '품목명을 입력해 주세요.')
            if name != it['name']:
                for o in self.items:
                    if o['id'] != it['id'] and o['status'] != 'archived' and name_key(o['name']) == name_key(name):
                        self._dup_fail(name, o)
                changes.append(f"품목명 {it['name']}→{name}")
                nxt['name'] = name
        if 'category' in payload and payload['category'] is not None:
            c = str(payload['category']).strip()
            if c != it['category'] and c not in self.settings['categories']:
                raise ApiFail('VALIDATION', '카테고리는 ' + ' · '.join(self.settings['categories']) + ' 중 하나여야 해요.')
            if c != it['category']:
                changes.append(f"카테고리 {it['category']}→{c}")
                nxt['category'] = c
        if 'unit' in payload and payload['unit'] is not None:
            u = str(payload['unit']).strip()
            if not u:
                raise ApiFail('VALIDATION', '단위를 입력해 주세요.')
            if u != it['unit']:
                changes.append(f"단위 {it['unit']}→{u}")
                nxt['unit'] = u
        if 'minStock' in payload and payload['minStock'] is not None:
            v = round_qty(parse_num(payload['minStock'], '적정재고', required=True, minimum=0))
            if v != it['minStock']:
                changes.append(f"적정재고 {it['minStock']}→{v}")
                nxt['minStock'] = v
        if 'baseCost' in payload and payload['baseCost'] is not None:
            v = round2(parse_num(payload['baseCost'], '기준 원가', required=True, minimum=0))
            if v != it['baseCost']:
                changes.append(f"기준원가 {it['baseCost']}→{v}")
                nxt['baseCost'] = v
        if 'accountingType' in payload and payload['accountingType'] is not None:
            t = str(payload['accountingType']).strip()
            if t not in ACCOUNTING_TYPES:
                raise ApiFail('VALIDATION', '회계구분은 자산 · 비회계 · 유형자산 중 하나여야 해요.')
            if t != self.acct_of(it):
                changes.append(f'회계구분 {self.acct_of(it)}→{t}')
                nxt['accountingType'] = t
        if 'acquiredDate' in payload and payload['acquiredDate'] is not None:
            d = self._check_acq_date(payload['acquiredDate'])
            if d != (it.get('acquiredDate') or ''):
                changes.append(f"취득일 {it.get('acquiredDate') or '(없음)'}→{d or '(없음)'}")
                nxt['acquiredDate'] = d
        if 'acquisitionCost' in payload and payload['acquisitionCost'] is not None:
            v = round2(parse_num(payload['acquisitionCost'], '취득가액', minimum=0, dflt=0) or 0)
            if v != float(it.get('acquisitionCost') or 0):
                changes.append(f"취득가액 {it.get('acquisitionCost') or 0}→{v}")
                nxt['acquisitionCost'] = v
        if 'usefulLife' in payload and payload['usefulLife'] is not None:
            life = str(payload['usefulLife']).strip()[:20]
            if life and parse_months(life) is None:
                raise ApiFail('VALIDATION', '내용연수는 숫자(년) 또는 36개월 형식으로 입력해 주세요.')
            if life != (it.get('usefulLife') or ''):
                changes.append(f"내용연수 {it.get('usefulLife') or '(없음)'}→{life or '(없음)'}")
                nxt['usefulLife'] = life
        if 'accumDepr' in payload and payload['accumDepr'] is not None:
            v = round2(parse_num(payload['accumDepr'], '감가상각누계액', minimum=0, dflt=0) or 0)
            if v != float(it.get('accumDepr') or 0):
                changes.append(f"감가상각누계액 {it.get('accumDepr') or 0}→{v}")
                nxt['accumDepr'] = v
        if 'location' in payload and payload['location'] is not None:
            loc = str(payload['location']).strip()[:80]
            if loc != (it.get('location') or ''):
                changes.append(f"보관위치 {it.get('location') or '(없음)'}→{loc or '(없음)'}")
                nxt['location'] = loc
        if 'note' in payload and payload['note'] is not None:
            note = str(payload['note']).strip()[:200]
            if note != (it.get('note') or ''):
                changes.append(f"메모 {it.get('note') or '(없음)'}→{note or '(없음)'}")
                nxt['note'] = note
        if not changes:
            raise ApiFail('VALIDATION', '바뀐 내용이 없어요.')
        nxt['updatedAt'] = f'{self.today}T00:00:00.000Z'
        nxt['updatedBy'] = self.email.lower()
        it.clear(); it.update(nxt)
        log = self._log(it, 'UPDATE', '품목수정', 0, it['qty'], 0, it['consign'], ' · '.join(changes))
        return {'item': self.public_item(it), 'log': log, 'changed': True, 'changes': changes}

    def stock_in(self, payload):
        it = self._active_item(payload.get('itemId') or payload.get('id'))
        qty = round_qty(parse_num(payload.get('qty'), '수량', required=True, gt=0))
        price = round2(parse_num(payload.get('unitPrice', payload.get('price')), '매입 단가', required=True, minimum=0))
        vendor = str(payload.get('vendor') or '').strip()[:80]
        memo = str(payload.get('memo') or '').strip()[:200]
        dt = self._check_date(payload.get('date'))
        old_qty, old_avg = it['qty'], it['avg']
        new_qty = round_qty(old_qty + qty)
        new_avg = round2((old_qty * old_avg + qty * price) / new_qty) if new_qty > 0 else price
        it['qty'] = new_qty; it['avg'] = new_avg
        it['updatedAt'] = f'{self.today}T00:00:00.000Z'; it['updatedBy'] = self.email.lower()
        parts = []
        if vendor:
            parts.append('거래처: ' + vendor)
        if memo:
            parts.append(memo)
        log = self._log(it, 'IN', '입고', qty, new_qty, 0, it['consign'], ' · '.join(parts), snapshot=price, dt=dt)
        return {'item': self.public_item(it), 'log': log, 'changed': True}

    def stock_out(self, payload):
        it = self._active_item(payload.get('itemId') or payload.get('id'))
        t = str(payload.get('type') or payload.get('subtype') or '').strip()
        if t not in OUT_TYPES:
            raise ApiFail('VALIDATION', '출고 유형은 ' + ' · '.join(OUT_TYPES) + ' 중 하나여야 해요.')
        qty = round_qty(parse_num(payload.get('qty'), '수량', required=True, gt=0))
        if qty > it['qty']:
            raise ApiFail('CONFLICT', f"사무실 수량({it['qty']}{it['unit']})보다 많이 출고할 수 없어요.")
        memo = str(payload.get('memo') or '').strip()[:200]
        dt = self._check_date(payload.get('date'))
        cost = round2(self._cost_basis(it))
        price = None
        margin = None
        delta_consign = 0
        it['qty'] = round_qty(it['qty'] - qty)
        if t == '위탁':
            it['consign'] = round_qty(it['consign'] + qty)
            delta_consign = qty
        elif t == '판매':
            price = round2(parse_num(payload.get('price'), '판매가', required=True, minimum=0))
            margin = int(round((price - cost) * qty))
        it['updatedAt'] = f'{self.today}T00:00:00.000Z'; it['updatedBy'] = self.email.lower()
        log = self._log(it, 'OUT', t, -qty, it['qty'], delta_consign, it['consign'], memo, snapshot=cost, price=price, margin=margin, dt=dt)
        return {'item': self.public_item(it), 'log': log, 'changed': True}

    def adjust_stock(self, payload):
        it = self._active_item(payload.get('itemId') or payload.get('id'))
        mode = str(payload.get('mode') or 'count').strip()
        if mode == 'consignSettle':
            if not (it['consign'] > 0):
                raise ApiFail('CONFLICT', '위탁 중인 수량이 없어요.')
            remaining = round_qty(parse_num(payload.get('remaining'), '매장에 남은 수량', required=True, minimum=0))
            if remaining >= it['consign']:
                raise ApiFail('VALIDATION', f"남은 수량이 위탁 수량({it['consign']})보다 많거나 같아 판매 수량이 없어요.")
            sold = round_qty(it['consign'] - remaining)
            memo = str(payload.get('memo') or '').strip()[:200]
            dt = self._check_date(payload.get('date'))
            cost = round2(self._cost_basis(it))
            price = None; margin = None
            if payload.get('price') is not None and str(payload.get('price')).strip() != '':
                price = round2(parse_num(payload.get('price'), '판매가', minimum=0))
                margin = int(round((price - cost) * sold))
            it['consign'] = remaining
            it['updatedAt'] = f'{self.today}T00:00:00.000Z'; it['updatedBy'] = self.email.lower()
            m = (memo + ' · ' if memo else '') + '위탁 정산'
            log = self._log(it, 'OUT', '판매', 0, it['qty'], -sold, remaining, m, snapshot=cost, price=price, margin=margin, dt=dt)
            return {'item': self.public_item(it), 'log': log, 'changed': True, 'sold': sold}
        if mode == 'set':
            remaining = round_qty(parse_num(payload.get('remaining', payload.get('qty')), '새 수량', required=True, minimum=0))
            reason = str(payload.get('reason', payload.get('memo')) or '').strip()[:200]
            if not reason:
                raise ApiFail('VALIDATION', '조정 사유를 입력해 주세요.')
            dt = self._check_date(payload.get('date'))
            delta = round_qty(remaining - it['qty'])
            if delta == 0:
                raise ApiFail('VALIDATION', '현재고와 같은 수량이에요 — 바뀐 내용이 없어요.')
            cost = round2(self._cost_basis(it))
            it['qty'] = remaining
            it['updatedAt'] = f'{self.today}T00:00:00.000Z'; it['updatedBy'] = self.email.lower()
            log = self._log(it, 'ADJUST', '조정', delta, remaining, 0, it['consign'], reason, snapshot=cost, dt=dt)
            return {'item': self.public_item(it), 'log': log, 'changed': True}
        # count (실사)
        remaining = round_qty(parse_num(payload.get('remaining'), '남은 수량', required=True, minimum=0))
        memo = str(payload.get('memo') or '').strip()[:200]
        dt = self._check_date(payload.get('date'))
        delta = round_qty(remaining - it['qty'])
        if delta == 0:
            return {'item': self.public_item(it), 'log': None, 'changed': False}
        m = memo + (' · 실사 증가 조정' if delta > 0 and memo else ('실사 증가 조정' if delta > 0 else ''))
        cost = round2(self._cost_basis(it))
        it['qty'] = remaining
        it['updatedAt'] = f'{self.today}T00:00:00.000Z'; it['updatedBy'] = self.email.lower()
        log = self._log(it, 'ADJUST', '실사', delta, remaining, 0, it['consign'], m, snapshot=cost, dt=dt)
        return {'item': self.public_item(it), 'log': log, 'changed': True}

    def archive_item(self, payload):
        it = self._item(payload.get('itemId') or payload.get('id'))
        if it['status'] != 'active':
            raise ApiFail('CONFLICT', '이미 보관된 품목이에요.')
        total = self._total_qty(it)
        zero_out = payload.get('zeroOut') is True
        if total > 0 and not zero_out:
            raise ApiFail('CONFLICT', f"재고가 {total:g}{it['unit']} 남아 있어 보관할 수 없어요. 먼저 재고를 0으로 정리해 주세요.")
        reason = str(payload.get('reason', payload.get('memo')) or '').strip()[:200] or '보관 처리'
        out_logs = []
        if total > 0:
            zero_memo = str(payload.get('zeroMemo') or '').strip()[:200] or '보관 정리 — 재고 0 정정 (로스 제외)'
            old_qty, old_consign = it['qty'], it['consign']
            cost = round2(self._cost_basis(it))
            it['qty'] = 0; it['consign'] = 0
            out_logs.append(self._log(it, 'ADJUST', '조정', -old_qty, 0, -old_consign, 0, zero_memo, snapshot=cost))
        it['status'] = 'archived'
        it['updatedAt'] = f'{self.today}T00:00:00.000Z'; it['updatedBy'] = self.email.lower()
        log = self._log(it, 'ARCHIVE', '보관', 0, 0, 0, 0, reason)
        out_logs.append(log)
        res = {'item': self.public_item(it), 'log': log, 'changed': True}
        if len(out_logs) > 1:
            res['logs'] = out_logs
        return res

    def restore_item(self, payload):
        it = self._item(payload.get('itemId') or payload.get('id'))
        if it['status'] != 'archived':
            raise ApiFail('CONFLICT', '보관된 품목만 복원할 수 있어요.')
        key = name_key(it['name'])
        for o in self.items:
            if o['id'] == it['id']:
                continue
            if o['status'] != 'archived' and name_key(o['name']) == key:
                self._dup_fail(it['name'], o, 'CONFLICT')
        reason = str(payload.get('reason', payload.get('memo')) or '').strip()[:200] or '보관함에서 복원'
        it['status'] = 'active'
        it['updatedAt'] = f'{self.today}T00:00:00.000Z'; it['updatedBy'] = self.email.lower()
        log = self._log(it, 'UPDATE', '복원', 0, it['qty'], 0, it['consign'], reason)
        return {'item': self.public_item(it), 'log': log, 'changed': True}

    # ── dispatch ────────────────────────────────────────────
    def handle(self, body):
        action = str((body or {}).get('action') or '')
        payload = (body or {}).get('payload') or {}
        self.calls.append(action)
        self.requests.append((action, copy.deepcopy(payload)))
        if self.force_status is not None:
            return self.force_status
        try:
            if action == 'me':
                return self._ok(self.me())
            # 모든 action 은 허용 계정만
            if self.email.lower() not in ALLOWED:
                raise ApiFail('FORBIDDEN', f'이 계정은 해볼락 재고를 쓸 수 없어요: {self.email.lower()}')
            if action == 'settings':
                return self._ok({'settings': self._public_settings(), 'mode': 'PROD', 'serverTime': f'{self.today}T00:00:00.000Z', 'version': '0.6-2026-12-31'})
            if action == 'listItems':
                return self._ok(self.list_items(payload))
            if action == 'listLog':
                return self._ok(self.list_log(payload))
            if action == 'createItem':
                return self._ok(self.create_item(payload))
            if action == 'updateItem':
                return self._ok(self.update_item(payload))
            if action == 'stockIn':
                return self._ok(self.stock_in(payload))
            if action == 'stockOut':
                return self._ok(self.stock_out(payload))
            if action == 'adjustStock':
                return self._ok(self.adjust_stock(payload))
            if action == 'archiveItem':
                return self._ok(self.archive_item(payload))
            if action == 'restoreItem':
                return self._ok(self.restore_item(payload))
            raise ApiFail('NOT_FOUND', '알 수 없는 action 이에요: ' + action)
        except ApiFail as e:
            return self._err(e.code, e.message, getattr(e, 'details', None))
