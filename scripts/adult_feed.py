"""
어른용 화면(adult.html)이 읽는 adult-feed.json을 만듭니다.

방송사 공식 유튜브 채널의 RSS를 받아 최신 영상 목록을 저장합니다.
API 키가 필요 없고, GitHub Actions가 한 시간마다 이 파일을 실행합니다.

- 쇼츠는 빼고 일반 영상만 가져옵니다(UULF 재생목록 → 안 되면 /shorts/ 링크 제외).
- 한 채널을 받지 못하면 지난번에 받아 둔 그 채널 영상을 그대로 둡니다.
  그래서 유튜브가 잠깐 응답하지 않아도 화면이 비지 않습니다.
- 채널 ID를 모르면 핸들(@...)만 적어도 됩니다. 실행할 때 ID를 찾아 씁니다.
"""
import json
import os
import re
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'adult-feed.json')
PER_CHANNEL = 10   # 채널마다 저장할 영상 수

# 화면 줄 순서 그대로입니다. kind는 카드 왼쪽 아래 꼬리표로 나옵니다.
BROADCASTERS = [
    {'key': 'KBS', 'channels': [
        {'kind': '예능',   'name': 'KBS Entertain', 'id': 'UCK1sVuXaDvJeNwl9noN5nOA'},
        {'kind': '드라마', 'name': 'KBS Drama',     'id': 'UChpjIaEgwtDZtmWEkzFulSA'},
        {'kind': '뉴스',   'name': 'KBS News',      'id': 'UCcQTRi69dsVYHN3exePtZ1A'},
    ]},
    {'key': 'MBC', 'channels': [
        {'kind': '예능',   'name': 'MBCentertainment', 'handle': 'MBCentertainment'},
        {'kind': '드라마', 'name': 'MBCdrama',         'handle': 'MBCdrama'},
        {'kind': '뉴스',   'name': 'MBCNEWS',          'id': 'UCF4Wxdo3inmxP-Y59wXDsFw'},
    ]},
    {'key': 'SBS', 'channels': [
        {'kind': '예능',   'name': 'SBS Entertainment', 'id': 'UCmjNKt6kITwaZTqvWuaSPLg'},
        {'kind': '하이라이트', 'name': 'SBS',            'handle': 'sbsnow'},
        {'kind': '뉴스',   'name': 'SBS 뉴스',           'id': 'UCkinYTS9IHqOEwR1Sze2JTw'},
    ]},
    {'key': 'JTBC', 'channels': [
        {'kind': '예능',   'name': 'JTBC Entertainment', 'id': 'UCFL1sCAksD6_7JIZwwHcwjQ'},
        {'kind': '드라마', 'name': 'JTBC Drama',         'handle': 'jtbcdrama'},
        {'kind': '뉴스',   'name': 'JTBC News',          'handle': 'jtbc_news'},
    ]},
]

UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/124.0 Safari/537.36')
NS = {'a': 'http://www.w3.org/2005/Atom',
      'yt': 'http://www.youtube.com/xml/schemas/2015',
      'media': 'http://search.yahoo.com/mrss/'}


def get(url, tries=3):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={
                'User-Agent': UA, 'Accept-Language': 'ko-KR,ko;q=0.9'})
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.read()
        except Exception as e:          # 유튜브 RSS는 가끔 404/500을 냅니다
            last = e
            time.sleep(2 + i * 3)
    raise last


def resolve_handle(handle):
    html = get(f'https://www.youtube.com/@{handle}').decode('utf-8', 'replace')
    for pat in (r'"externalId":"(UC[\w-]{22})"',
                r'<link rel="canonical" href="https://www\.youtube\.com/channel/(UC[\w-]{22})"',
                r'"channelId":"(UC[\w-]{22})"'):
        m = re.search(pat, html)
        if m:
            return m.group(1)
    raise ValueError(f'@{handle}: 채널 ID를 찾지 못했습니다')


def parse_feed(xml_bytes):
    root = ET.fromstring(xml_bytes)
    out = []
    for e in root.findall('a:entry', NS):
        vid = e.findtext('yt:videoId', default='', namespaces=NS)
        link = e.find('a:link', NS)
        href = link.get('href', '') if link is not None else ''
        if not vid or '/shorts/' in href:
            continue
        out.append({
            'id': vid,
            'title': (e.findtext('a:title', default='', namespaces=NS) or '').strip(),
            'published': e.findtext('a:published', default='', namespaces=NS),
        })
    return out


def fetch_channel(cid):
    # UULF = 이 채널의 일반 영상(쇼츠·라이브 제외) 재생목록
    try:
        items = parse_feed(get(
            f'https://www.youtube.com/feeds/videos.xml?playlist_id=UULF{cid[2:]}', tries=2))
        if items:
            return items
    except Exception:
        pass
    return parse_feed(get(f'https://www.youtube.com/feeds/videos.xml?channel_id={cid}'))


def main():
    try:
        with open(OUT, encoding='utf-8') as f:
            old = json.load(f)
    except Exception:
        old = {}
    old_ch = {}
    for b in old.get('broadcasters', []):
        for c in b.get('channels', []):
            old_ch[c.get('name')] = c

    ok = 0
    result = []
    for b in BROADCASTERS:
        chans = []
        for c in b['channels']:
            prev = old_ch.get(c['name'], {})
            entry = {'kind': c['kind'], 'name': c['name'],
                     'id': c.get('id') or prev.get('id') or '', 'items': prev.get('items', [])}
            try:
                if not entry['id']:
                    entry['id'] = resolve_handle(c['handle'])
                items = fetch_channel(entry['id'])[:PER_CHANNEL]
                if items:
                    entry['items'] = items
                    entry['fetched'] = datetime.now(timezone.utc).isoformat(timespec='seconds')
                    ok += 1
                print(f"[ok]   {b['key']} {c['name']}: {len(items)}")
            except Exception as e:
                entry['fetched'] = prev.get('fetched')
                print(f"[fail] {b['key']} {c['name']}: {e}", file=sys.stderr)
            if c.get('handle'):
                entry['handle'] = c['handle']
            chans.append(entry)
        result.append({'key': b['key'], 'channels': chans})

    if ok == 0 and old:
        print('모든 채널을 받지 못해 기존 파일을 그대로 둡니다.', file=sys.stderr)
        return 0

    # 영상 목록이 그대로면 파일을 건드리지 않습니다. 매시간 빈 커밋이 쌓이지 않게 하려는 것입니다.
    def sig(bs):
        return [[(c.get('name'), [i.get('id') for i in c.get('items', [])])
                 for c in b.get('channels', [])] for b in bs]
    if old and sig(old.get('broadcasters', [])) == sig(result):
        print('바뀐 영상이 없습니다.')
        return 0

    data = {'updated': datetime.now(timezone.utc).isoformat(timespec='seconds'),
            'broadcasters': result}
    with open(OUT, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
        f.write('\n')
    print(f'{ok}개 채널 갱신')
    return 0


if __name__ == '__main__':
    sys.exit(main())
