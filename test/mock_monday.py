"""monday.com GraphQL 모의 서버 — stock PWA Playwright 검증용 (실제 api.monday.com 호출 없음)."""
import json, re, random

STOCK_BOARD = '5033096366'
HIST_BOARD = '5033096412'

STOCK_NAMES = ['뾱뾱이 탐험대','진안 어디까지 가봤니?','포포팡','한 배를 탔다','나비의 숲','마이산이 아니야!',
               "J's 여행 크리에이터스",'산림치유원 3D 퍼즐','산림문화페스티벌 3D 퍼즐','진안군 11개 읍·면 3D 퍼즐',
               '진안고원길 굿즈','THIS IS 진안고원! 그림지도']
STOCK_IDS = ['2943670341','2943668473','2943668474','2943671414','2943671445','2943671450','2943705464',
             '2943705503','2943705479','2943705623','2943705640','2943705688']

class MockMonday:
    def __init__(self):
        self.force_status = None   # e.g. 429
        self.requests = []         # (query snippet, variables)
        self.boards = {
            STOCK_BOARD: {'id': STOCK_BOARD, 'name': '재고 품목', 'groups': [('topics','완제품'), ('group_mmacr1vs','원자재·소모품')], 'items': []},
            HIST_BOARD: {'id': HIST_BOARD, 'name': '입출고 이력', 'groups': [('topics','입출고 기록')], 'items': []},
        }
        for i, (nid, nm) in enumerate(zip(STOCK_IDS, STOCK_NAMES)):
            cv = {
                'name': nm,
                'person': ('정지수', None),
                'status': ('완제품', {'label': '완제품'}),
                'numeric_mmacfm06': ('0', '0'),
                'numeric_mmacybsj': ('0', '0'),
                'numeric_mmac6p5x': ('0', '0'),
                'numeric_mmac2tz5': ('', None),
                'numeric_mmaczbbr': ('5', '5'),
                'text_mmac5gtp': ('개', '개'),
                'text_mmacefea': ('', ''),
            }
            self.boards[STOCK_BOARD]['items'].append({'id': nid, 'name': nm, 'group': 'topics', 'cv': cv})
        cv = {
            'name': '3D 프린터 필라멘트 (PLA)',
            'person': ('정지수', None),
            'status': ('원자재', {'label': '원자재'}),
            'numeric_mmacfm06': ('0', '0'), 'numeric_mmacybsj': ('0', '0'),
            'numeric_mmac6p5x': ('0', '0'), 'numeric_mmac2tz5': ('', None),
            'numeric_mmaczbbr': ('2', '2'), 'text_mmac5gtp': ('롤', '롤'), 'text_mmacefea': ('', ''),
        }
        self.boards[STOCK_BOARD]['items'].append({'id': '2943671567', 'name': '3D 프린터 필라멘트 (PLA)', 'group': 'group_mmacr1vs', 'cv': cv})
        self.next_id = 2944000000

    def _cv_list(self, item):
        out = []
        for cid, pair in item['cv'].items():
            if not isinstance(pair, tuple):
                continue
            text, value = pair
            v = value
            if v is None:
                v = None
            elif not isinstance(v, str):
                v = json.dumps(v, ensure_ascii=False)
            out.append({'id': cid, 'text': text, 'value': v})
        return out

    def _board_json(self, b):
        groups = {g[0]: g[1] for g in b['groups']}
        items = []
        for it in b['items']:
            items.append({'id': it['id'], 'name': it['name'],
                          'group': {'id': it['group'], 'title': groups.get(it['group'], '')},
                          'column_values': self._cv_list(it)})
        return {'id': b['id'], 'name': b['name'], 'items_page': {'cursor': None, 'items': items}}

    @staticmethod
    def _apply_cv(cv_map, incoming):
        for k, v in incoming.items():
            if k == 'color_mmacz28t' or (isinstance(v, dict) and 'label' in v):
                label = v['label'] if isinstance(v, dict) else str(v)
                cv_map[k] = (label, {'label': label})
            elif isinstance(v, dict) and 'date' in v:
                cv_map[k] = (v['date'], {'date': v['date']})
            elif isinstance(v, dict) and 'personsAndTeams' in v:
                ids = [p['id'] for p in v['personsAndTeams']]
                names = {'124053752': '백승열', '124053754': '이산하', '124053756': '정지수'}
                cv_map[k] = (' / '.join(names.get(str(i), str(i)) for i in ids), v)
            elif isinstance(v, (int, float)):
                cv_map[k] = (str(v), str(v))
            elif v is None:
                cv_map[k] = ('', None)
            else:
                cv_map[k] = (str(v), str(v))

    def handle(self, query, variables):
        self.requests.append((query[:80], variables))
        if self.force_status:
            return self.force_status, {'error': 'forced'}
        q = query or ''
        v = variables or {}
        if 'me {' in q or 'me{' in q:
            return 200, {'data': {'me': {'id': '124053752', 'name': '백승열', 'email': 'himiki@haebollag.com'}}}
        if 'items_page' in q:
            ids = v.get('ids') or ([v['id']] if v.get('id') else list(self.boards.keys()))
            boards = [self._board_json(self.boards[i]) for i in ids if i in self.boards]
            return 200, {'data': {'boards': boards}}
        if 'create_item' in q:
            b = self.boards.get(v['b'])
            incoming = json.loads(v.get('cv') or '{}')
            self.next_id += 1
            item = {'id': str(self.next_id), 'name': v['name'], 'group': v.get('g') or v.get('group_id') or 'topics', 'cv': {}}
            self._apply_cv(item['cv'], incoming)
            b['items'].append(item)
            return 200, {'data': {'create_item': {'id': item['id']}}}
        if 'change_multiple_column_values' in q:
            b = self.boards[v['b']]
            item = next((it for it in b['items'] if str(it['id']) == str(v['i'])), None)
            if item is None:
                return 200, {'errors': [{'message': 'item not found'}]}
            incoming = json.loads(v.get('cv') or '{}')
            self._apply_cv(item['cv'], incoming)
            return 200, {'data': {'change_multiple_column_values': {'id': item['id']}}}
        return 200, {'errors': [{'message': 'unhandled query in mock: ' + q[:60]}]}

    # helpers for assertions
    def stock(self, name):
        return next(it for it in self.boards[STOCK_BOARD]['items'] if it['name'] == name)

    def val(self, item, cid):
        return item['cv'][cid][0]

    def hist_rows(self):
        return self.boards[HIST_BOARD]['items']
