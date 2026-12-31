"""Inspect officially listed public station CCTV cameras; never start or relay a stream.

Live mode reads station HTML and optionally the selected viewer HTML only. HAR
mode reads sanitized captures locally and reports protocol/status metadata, not
session tokens, playlist paths, response bodies or reusable stream URLs.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import time
from urllib.parse import parse_qs, urlsplit

import httpx

HOST = 'cctv-stasiun.kemenhub.go.id'
ORIGIN = 'https://' + HOST
STATIONS = ('manggarai', 'gambir', 'jakarta-kota', 'tanah-abang', 'jatinegara', 'bekasi')
STATION_PATH = '/public/stasiun/live/'
AGENT = 'JDTrack-PublicStationInventory/1.0'
MAX_PAGE_BYTES = 512 * 1024
MAX_HAR_BYTES = 128 * 1024 * 1024
SOURCE_ID = re.compile(r'[A-Za-z0-9_-]{1,100}')


class CameraPage(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.labels = {}
        self.inputs = {}
        self.index = None
        self.parts = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'button' and 'showStream' in attrs.get('class', '').split():
            idx = attrs.get('data-iter', '')
            if not idx.isdigit() or idx in self.labels or self.index is not None:
                raise ValueError('Unexpected public camera button')
            self.index, self.parts = idx, []
        elif tag == 'input' and attrs.get('type') == 'hidden':
            match = re.fullmatch(r'videoUrl(\d+)', attrs.get('id', ''))
            if match:
                idx = match.group(1)
                if idx in self.inputs:
                    raise ValueError('Duplicate public viewer link')
                self.inputs[idx] = attrs.get('value', '')

    def handle_data(self, data):
        if self.index is not None:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag == 'button' and self.index is not None:
            label = ' '.join(''.join(self.parts).split())
            if not label or len(label) > 150 or not label.isprintable():
                raise ValueError('Invalid public camera label')
            self.labels[self.index] = label
            self.index, self.parts = None, []


def inventory_html(html: str, station: str) -> list[dict]:
    if station not in STATIONS:
        raise ValueError('Station must be one of the public pages supplied')
    page = CameraPage()
    page.feed(html)
    if page.index is not None or set(page.labels) != set(page.inputs):
        raise ValueError('Public camera labels and viewer links do not match')
    if not page.labels:
        raise ValueError('No public camera controls found; page may have changed')
    result, seen = [], set()
    for idx,label in page.labels.items():
        path = urlsplit(page.inputs[idx]); params = parse_qs(path.query, keep_blank_values=True)
        # Only the exact relative viewer route offered by the public page, not
        # URLs from arbitrary hosts, arbitrary query strings or hidden IDs.
        if (path.scheme or path.netloc or path.fragment or path.path != '/stream.html'
                or set(params) != {'src'} or len(params['src']) != 1 or not SOURCE_ID.fullmatch(params['src'][0])):
            raise ValueError('Unexpected public viewer link; not followed')
        src = params['src'][0]
        if src in seen:
            raise ValueError('Duplicate public camera source')
        seen.add(src)
        result.append({'label':label, 'source_id':src, 'viewer_url':ORIGIN+'/stream.html?src='+src})
    return result


def read_page(client: httpx.Client, url: str) -> str:
    # All callers pass a supplied station page or a validated public viewer URL.
    with client.stream('GET', url, follow_redirects=False, timeout=20,
                       headers={'User-Agent':AGENT, 'Accept':'text/html'}) as response:
        if response.status_code in (401,403,429):
            raise ValueError(f'HTTP {response.status_code}: restricted/rate limited; stopped without retry')
        if response.status_code != 200 or 'text/html' not in response.headers.get('content-type','').lower():
            raise ValueError(f'HTTP {response.status_code}: unexpected public viewer response')
        body = bytearray()
        for chunk in response.iter_bytes(chunk_size=16384):
            body.extend(chunk)
            if len(body) > MAX_PAGE_BYTES:
                raise ValueError('Public page too large')
        return bytes(body).decode('utf-8','strict')


def inventory(stations: tuple[str,...], selected: str | None = None) -> dict:
    out = []
    with httpx.Client() as client:
        for i,station in enumerate(stations):
            if i:
                time.sleep(2)
            url = ORIGIN+STATION_PATH+station
            try:
                cameras = inventory_html(read_page(client,url),station)
                row = {'station':station,'page_url':url,'camera_count':len(cameras),'cameras':cameras}
                if selected is not None:
                    matches = [c for c in cameras if selected in (c['label'],c['source_id'])]
                    if len(matches) != 1:
                        raise ValueError('Selected camera is not uniquely listed on the public station page')
                    time.sleep(2)
                    viewer = read_page(client,matches[0]['viewer_url'])
                    row['selected'] = matches[0]
                    row['viewer_transport'] = 'public WebSocket player' if 'api/ws?src=' in viewer else 'unknown; public viewer changed'
                    row['hls_url'] = None
                    row['note'] = 'HTML inspection only; no POST, websocket, HLS playlist or video bytes requested.'
                out.append(row)
            except (httpx.HTTPError,UnicodeError,ValueError) as exc:
                # Do not print network exception URLs or HTTP response bodies.
                reason = str(exc) if isinstance(exc,ValueError) and not isinstance(exc,UnicodeError) else type(exc).__name__
                out.append({'station':station,'page_url':url,'error':reason})
                break
    return {'observed_at_utc':datetime.now(timezone.utc).isoformat(),'stations':out,
            'notice':'Inventory only. These are listed cameras, not a stream availability or platform mapping test.'}


def classify(url: str, method: str, mime: str) -> str:
    try:
        parts = urlsplit(url)
    except ValueError:
        return 'unrelated'
    if parts.hostname != HOST or parts.scheme not in ('http','https','ws','wss'):
        return 'unrelated'
    path = parts.path.lower()
    if path.startswith(STATION_PATH):
        return 'station_page'
    if path == '/stream.html':
        return 'viewer'
    if path == '/api/ws' or parts.scheme in ('ws','wss'):
        return 'websocket'
    if path.endswith('.m3u8') or mime.partition(';')[0] in ('application/vnd.apple.mpegurl','application/x-mpegurl','audio/mpegurl'):
        return 'hls_playlist'
    if path.startswith('/api/hls/'):
        return 'hls_resource'
    if method == 'POST':
        return 'other_public_origin_post'
    return 'other_public_origin_request'


def inspect_har(har: dict) -> dict:
    counts = Counter()
    public_pages = set()
    for entry in har['log']['entries']:
        req, resp = entry['request'], entry['response']
        method = str(req.get('method','')).upper()
        # No header/cookie, request body, WebSocket payload, response text or
        # query values are needed to classify these traffic observations.
        url = str(req.get('url',''))
        mime = str(resp.get('content',{}).get('mimeType','')).lower()
        category = classify(url,method,mime)
        if category == 'unrelated':
            continue
        if category == 'station_page':
            station = urlsplit(url).path.removeprefix(STATION_PATH)
            if station in STATIONS:
                public_pages.add(station)
        status = resp.get('status')
        counts[(category,method if method in ('GET','POST','HEAD','OPTIONS','CONNECT') else 'other',
                status if isinstance(status,int) and 0 <= status <= 599 else None)] += 1
    return {'station_pages':sorted(public_pages),
            'observations':[dict(kind=a,method=b,status=c,count=n) for (a,b,c),n in sorted(counts.items(),key=lambda v:str(v[0]))],
            'notice':'Offline only. HLS observations may be ephemeral or session-bound; no URL, path, credential, payload or replay request exported.'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--station',choices=STATIONS)
    group.add_argument('--all',action='store_true',help='Read each of the six supplied pages serially')
    group.add_argument('--har',type=Path,help='Inspect existing sanitized Chrome HAR offline')
    parser.add_argument('--camera',help='Exact source ID or public button label on --station; inspect viewer HTML only')
    args=parser.parse_args()
    if args.camera and not args.station:
        parser.error('--camera requires --station')
    if args.har:
        if args.har.stat().st_size > MAX_HAR_BYTES:
            parser.error('HAR exceeds the offline inspection limit')
        result=inspect_har(json.loads(args.har.read_text(encoding='utf-8-sig')))
    else:
        result=inventory(STATIONS if args.all else (args.station,),args.camera)
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__': main()
