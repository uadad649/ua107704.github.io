"""
어른용 화면(adult.html)이 읽는 adult-live.json을 만듭니다.

방송사 공식 유튜브 채널에서 '지금 실시간 방송 중'인 영상만 골라 저장합니다.
API 키가 필요 없고, GitHub Actions가 20분마다 이 파일을 실행합니다.

찾는 순서
  1. 채널의 '라이브' 탭에서 LIVE 표시가 붙은 영상을 모읍니다(동시에 여러 개도).
  2. 채널의 /live 주소가 가리키는 대표 라이브도 더합니다.
  3. 유튜브 oEmbed로 '다른 사이트에서 재생 가능(퍼가기 허용)'한지 확인합니다.
     퍼가기를 막아 둔 방송은 화면 안에서 재생되지 않으므로 뺍니다.

한 채널을 확인하지 못하면 지난번 결과를 그대로 둡니다.
채널 ID를 모르면 핸들(@...)만 적어도 됩니다. 실행할 때 ID를 찾아 씁니다.
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'adult-live.json')
MAX_PER_CHANNEL = 6

# 화면 줄 순서 그대로입니다. 실시간 방송은 주로 뉴스 채널에서 나오지만,
# 예능·드라마 채널도 24시간 몰아보기 방송을 할 때가 있어 함께 봅니다.
BROADCASTERS = [
    {'key': 'KBS', 'channels': [
        {'kind': '뉴스',   'name': 'KBS News',      'id': 'UCcQTRi69dsVYHN3exePtZ1A'},
        {'kind': '예능',   'name': 'KBS Entertain', 'id': 'UCK1sVuXaDvJeNwl9noN5nOA'},
        {'kind': '예능',   'name': 'KBS 깔깔티비',    'handle': 'kbsentertain_kkalkkal'},
        {'kind': '드라마', 'name': 'KBS Drama',     'id': 'UChpjIaEgwtDZtmWEkzFulSA'},
    ]},
    {'key': 'MBC', 'channels': [
        {'kind': '뉴스',   'name': 'MBCNEWS',          'id': 'UCF4Wxdo3inmxP-Y59wXDsFw'},
        {'kind': '예능',   'name': 'MBCentertainment', 'handle': 'MBCentertainment'},
        {'kind': '드라마', 'name': 'MBCdrama',         'handle': 'MBCdrama'},
    ]},
    {'key': 'SBS', 'channels': [
        {'kind': '뉴스',   'name': 'SBS 뉴스',           'id': 'UCkinYTS9IHqOEwR1Sze2JTw'},
        {'kind': '예능',   'name': 'SBS Entertainment', 'id': 'UCmjNKt6kITwaZTqvWuaSPLg'},
        {'kind': '방송',   'name': 'SBS',               'handle': 'sbsnow'},
    ]},
    {'key': 'JTBC', 'channels': [
        {'kind': '뉴스',   'name': 'JTBC News',          'handle': 'jtbc_news'},
        {'kind': '예능',   'name': 'JTBC Entertainment', 'id': 'UCFL1sCAksD6_7JIZwwHcwjQ'},
        {'kind': '드라마', 'name': 'JTBC Drama',         'handle': 'jtbcdrama'},
    ]},
]

UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/124.0 Safari/537.36')
HEADERS = {'User-Agent': UA, 'Accept-Language': 'ko-KR,ko;q=0.9',
           'Cookie': 'CONSENT=YES+1; SOCS=CAI'}
LIVE_MARKS = ('"LIVE"', 'LIVE_NOW', 'BADGE_STYLE_LIVE', '_LIVE"', '"실시간"')


class HTTPStatus(Exception):
    def __init__(self, code):
        super().__init__(f'HTTP {code}')
        self.code = code


def get(url, tries=3):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.read().decode('utf-8', 'replace')
        except urllib.error.HTTPError as e:
            if e.code in (401, 403, 404):        # 다시 해도 같은 답입니다
                raise HTTPStatus(e.code)
            last = e
        except Exception as e:
            last = e
        time.sleep(2 + i * 3)
    raise last


def embedded_json(html, var):
    """페이지 안의 'var ytInitialData = {...};' 같은 JSON을 꺼냅니다."""
    m = re.search(r'(?:var\s+)?' + re.escape(var) + r'\s*=\s*', html)
    if not m:
        return None
    try:
        obj, _ = json.JSONDecoder().raw_decode(html, m.end())
        return obj
    except ValueError:
        return None


def resolve_handle(handle):
    html = get(f'https://www.youtube.com/@{handle}')
    for pat in (r'"externalId":"(UC[\w-]{22})"',
                r'<link rel="canonical" href="https://www\.youtube\.com/channel/(UC[\w-]{22})"',
                r'"channelId":"(UC[\w-]{22})"'):
        m = re.search(pat, html)
        if m:
            return m.group(1)
    raise ValueError(f'@{handle}: 채널 ID를 찾지 못했습니다')


def live_ids_from_tab(data):
    """'라이브' 탭 데이터에서 LIVE 표시가 붙은 영상 ID를 순서대로 모읍니다.
    유튜브가 페이지 구조를 자주 바꾸므로 특정 구조에 기대지 않고,
    영상 하나를 이루는 묶음 안에 LIVE 표시가 있는지만 봅니다."""
    out = []

    def walk(o):
        if isinstance(o, dict):
            vid = None
            if 'videoRenderer' in o and isinstance(o['videoRenderer'], dict):
                node, vid = o['videoRenderer'], o['videoRenderer'].get('videoId')
            elif 'lockupViewModel' in o and isinstance(o['lockupViewModel'], dict):
                node, vid = o['lockupViewModel'], o['lockupViewModel'].get('contentId')
            if vid and re.fullmatch(r'[\w-]{11}', vid):
                s = json.dumps(node, ensure_ascii=False)
                if any(mark in s for mark in LIVE_MARKS) and 'UPCOMING' not in s:
                    if vid not in out:
                        out.append(vid)
                return
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(data)
    return out


def primary_live(cid):
    """/live 주소가 가리키는 대표 라이브. 방송 중이 아니면 None."""
    html = get(f'https://www.youtube.com/channel/{cid}/live', tries=2)
    pr = embedded_json(html, 'ytInitialPlayerResponse') or {}
    vd = pr.get('videoDetails') or {}
    if vd.get('isLive') and re.fullmatch(r'[\w-]{11}', vd.get('videoId') or ''):
        return vd['videoId']
    return None


def oembed(vid):
    """퍼가기가 허용된 영상이면 제목을, 아니면 None을 돌려줍니다."""
    url = ('https://www.youtube.com/oembed?format=json&url=' +
           urllib.parse.quote(f'https://www.youtube.com/watch?v={vid}', safe=''))
    try:
        return json.loads(get(url, tries=2)).get('title', '').strip() or '실시간 방송'
    except HTTPStatus as e:
        if e.code in (401, 403, 404):          # 401·403 = 퍼가기 막힘, 404 = 없는 영상
            return None
        raise


def lives_for(cid):
    ids, errors = [], 0
    try:
        ids += live_ids_from_tab(embedded_json(
            get(f'https://www.youtube.com/channel/{cid}/streams'), 'ytInitialData') or {})
    except Exception as e:
        errors += 1
        print(f'       라이브 탭 확인 실패: {e}', file=sys.stderr)
    try:
        p = primary_live(cid)
        if p and p not in ids:
            ids.insert(0, p)
    except Exception as e:
        errors += 1
        print(f'       /live 확인 실패: {e}', file=sys.stderr)
    if errors == 2:          # 두 군데 다 못 봤으면 '라이브 없음'이 아니라 '확인 실패'입니다
        raise RuntimeError('라이브 탭과 /live 모두 확인하지 못했습니다')

    out = []
    for vid in ids[:MAX_PER_CHANNEL * 2]:
        title = oembed(vid)
        if title:
            out.append({'id': vid, 'title': title})
        if len(out) >= MAX_PER_CHANNEL:
            break
    return out, len(ids)


def main():
    try:
        with open(OUT, encoding='utf-8') as f:
            old = json.load(f)
    except Exception:
        old = {}
    old_ch = {c.get('name'): c for b in old.get('broadcasters', []) for c in b.get('channels', [])}

    ok, result = 0, []
    for b in BROADCASTERS:
        chans = []
        for c in b['channels']:
            prev = old_ch.get(c['name'], {})
            entry = {'kind': c['kind'], 'name': c['name'],
                     'id': c.get('id') or prev.get('id') or '', 'lives': prev.get('lives', [])}
            try:
                if not entry['id']:
                    entry['id'] = resolve_handle(c['handle'])
                lives, found = lives_for(entry['id'])
                entry['lives'] = lives
                ok += 1
                print(f"[ok]   {b['key']} {c['name']}: 라이브 {found}개 중 재생 가능 {len(lives)}개")
            except Exception as e:
                print(f"[fail] {b['key']} {c['name']}: {e}", file=sys.stderr)
            chans.append(entry)
        result.append({'key': b['key'], 'channels': chans})

    if ok == 0 and old:
        print('모든 채널을 확인하지 못해 기존 파일을 그대로 둡니다.', file=sys.stderr)
        return 0

    # 라이브 목록이 그대로면 파일을 건드리지 않습니다(빈 커밋이 쌓이지 않게).
    def sig(bs):
        return [[(c.get('name'), [x.get('id') for x in c.get('lives', [])])
                 for c in b.get('channels', [])] for b in bs]
    if old and sig(old.get('broadcasters', [])) == sig(result):
        print('바뀐 라이브가 없습니다.')
        return 0

    data = {'updated': datetime.now(timezone.utc).isoformat(timespec='seconds'),
            'broadcasters': result}
    with open(OUT, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
        f.write('\n')
    print(f'{ok}개 채널 확인, 저장했습니다')
    return 0


if __name__ == '__main__':
    sys.exit(main())
