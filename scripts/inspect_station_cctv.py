"""Inspect officially listed public station CCTV cameras; never start or relay a stream.

Live mode reads station HTML and optionally the selected viewer HTML only. HAR
mode reads sanitized captures locally and reports protocol/status metadata, not
session tokens, playlist paths, response bodies or reusable stream URLs.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
from collections import Counter
from datetime import datetime, timezone
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import sys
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
HAR_OUTPUT_DIR = Path(__file__).resolve().parents[1] / '.tmp' / 'station-cctv-captures'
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


def viewer_source(url: str) -> str | None:
    """Recognize an exact public viewer link, never a session or arbitrary URL."""
    try:
        path = urlsplit(url)
        params = parse_qs(path.query, keep_blank_values=True)
    except ValueError:
        return None
    if ((path.scheme or path.netloc) and (path.scheme != 'https' or path.netloc != HOST)
            or path.fragment or path.path != '/stream.html'
            or set(params) != {'src'} or len(params['src']) != 1
            or not SOURCE_ID.fullmatch(params['src'][0])):
        return None
    return params['src'][0]


def inventory_html(html: str, station: str, *, tolerate_unsupported: bool = False) -> list[dict]:
    if station not in STATIONS:
        raise ValueError('Station must be one of the public pages supplied')
    page = CameraPage()
    page.feed(html)
    if page.index is not None or set(page.labels) != set(page.inputs):
        raise ValueError('Public camera labels and viewer links do not match')
    if not page.labels:
        raise ValueError('No public camera controls found; page may have changed')
    result, seen = [], set()
    for idx, label in page.labels.items():
        src = viewer_source(page.inputs[idx])
        if src is None:
            if not tolerate_unsupported:
                raise ValueError('Unexpected public viewer link; not followed')
            # Keep the public label without leaking the unsupported URL.
            result.append({'label': label, 'source_id': None, 'viewer_url': None,
                           'notice': 'Unsupported viewer link; omitted'})
            continue
        if src in seen:
            raise ValueError('Duplicate public camera source')
        seen.add(src)
        result.append({'label': label, 'source_id': src, 'viewer_url': ORIGIN+'/stream.html?src='+src})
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


def station_html(resp: dict) -> str | None:
    """Read only a bounded captured public station HTML response, not stream data."""
    content = resp.get('content', {})
    if 'text/html' not in str(content.get('mimeType', '')).lower():
        return None
    text = content.get('text')
    if not isinstance(text, str) or len(text) > MAX_PAGE_BYTES * 2:
        return None
    try:
        if content.get('encoding') == 'base64':
            data = base64.b64decode(text, validate=True)
            if len(data) > MAX_PAGE_BYTES:
                return None
            return data.decode('utf-8-sig')
        if len(text.encode('utf-8')) <= MAX_PAGE_BYTES:
            return text
    except (ValueError, UnicodeError):
        return None
    return None


# Only known protocol labels, never SDP, ICE candidates, payloads or media.
WS_TYPES = {'mse', 'hls', 'mjpeg', 'webrtc', 'webrtc/offer', 'webrtc/answer',
            'webrtc/candidate', 'error', 'ping', 'pong', 'streams'}


def websocket_frame_counts(entry: dict) -> Counter:
    counts = Counter()
    frames = entry.get('_webSocketMessages', [])
    if not isinstance(frames, list):
        return counts
    for frame in frames:
        if not isinstance(frame, dict):
            continue
        direction = frame.get('type')
        if direction not in ('send', 'receive'):
            direction = 'other'
        kind = 'other_frame'
        opcode = frame.get('opcode')
        if opcode == 2:
            kind = 'binary'
        elif opcode == 1:
            kind = 'text'
            data = frame.get('data')
            if isinstance(data, str) and len(data) <= 65536:
                try:
                    message = json.loads(data)
                    label = message.get('type') if isinstance(message, dict) else None
                    if isinstance(label, str) and label in WS_TYPES:
                        kind = label
                except (ValueError, TypeError):
                    pass
        counts[(direction, kind)] += 1
    return counts


def inspect_hars(hars) -> dict:
    # First discover advertised public labels from captured HTML. Only such IDs
    # may be correlated with a viewer request or WS handshake in the same HAR.
    counts, evidence = Counter(), Counter()
    frames_by_camera = {}
    cameras = {}
    public_pages, html_pages = set(), set()
    for har in hars:
        entries = har['log']['entries']
        advertised = set()
        for entry in entries:
            req, resp = entry['request'], entry['response']
            url = str(req.get('url', ''))
            method = str(req.get('method', '')).upper()
            if classify(url, method, '') != 'station_page':
                continue
            station = urlsplit(url).path.removeprefix(STATION_PATH)
            if station not in STATIONS:
                continue
            public_pages.add(station)
            if method != 'GET' or resp.get('status') != 200:
                continue
            html = station_html(resp)
            if html is None:
                continue
            try:
                rows = inventory_html(html, station, tolerate_unsupported=True)
            except ValueError:
                continue
            html_pages.add(station)
            for row in rows:
                key = (station, row['label'], row['source_id'])
                cameras.setdefault(key, row)
                if row['source_id'] is not None:
                    advertised.add(key)
        for entry in entries:
            req, resp = entry['request'], entry['response']
            method = str(req.get('method', '')).upper()
            url = str(req.get('url', ''))
            mime = str(resp.get('content', {}).get('mimeType', '')).lower()
            category = classify(url, method, mime)
            if category == 'unrelated':
                continue
            status = resp.get('status')
            if not isinstance(status, int) or not 0 <= status <= 599:
                status = None
            safe_method = method if method in ('GET','POST','HEAD','OPTIONS','CONNECT') else 'other'
            counts[(category, safe_method, status)] += 1
            # Do not export arbitrary query values. An exact src on the official
            # viewer/WS endpoint may only match an ID listed in public page HTML.
            if category not in ('viewer', 'websocket') or method != 'GET':
                continue
            parts = urlsplit(url)
            if (parts.scheme not in ('https', 'wss') or parts.netloc != HOST
                    or parts.path not in ('/stream.html', '/api/ws')):
                continue
            try:
                params = parse_qs(parts.query, keep_blank_values=True)
            except ValueError:
                continue
            ids = params.get('src', [])
            if len(ids) != 1:
                continue
            for key in advertised:
                if key[2] == ids[0]:
                    evidence[(key, category, status)] += 1
                    if category == 'websocket':
                        frames_by_camera.setdefault(key, Counter()).update(websocket_frame_counts(entry))
    inventory_rows = []
    for station in sorted(public_pages):
        rows = []
        for key, row in sorted(cameras.items(), key=lambda item: str(item[0])):
            if key[0] != station:
                continue
            observations = [dict(kind=kind, status=status, count=n)
                            for (observed_key, kind, status), n in sorted(evidence.items(), key=lambda item: str(item[0]))
                            if observed_key == key]
            frames = [dict(direction=direction, kind=kind, count=n)
                      for (direction, kind), n in sorted(frames_by_camera.get(key, {}).items())]
            rows.append({**row, 'observations': observations, 'websocket_frames': frames})
        inventory_rows.append({'station': station, 'captured_public_html': station in html_pages,
                               'camera_count': len(rows), 'cameras': rows})
    return {'station_pages': sorted(public_pages), 'station_inventory': inventory_rows,
            'observations': [dict(kind=a, method=b, status=c, count=n)
                             for (a,b,c),n in sorted(counts.items(),key=lambda v:str(v[0]))],
            'notice':'Offline only. Public labels/viewer URLs only from captured station HTML; WebSocket frame types/counts only; HLS URLs may be temporary/session-bound and are not exported. No requests replayed.'}


def inspect_har(har: dict) -> dict:
    return inspect_hars([har])


def read_har(path: Path) -> dict:
    if path.stat().st_size > MAX_HAR_BYTES:
        raise ValueError('HAR exceeds the offline inspection limit')
    return json.loads(path.read_text(encoding='utf-8-sig'))


def save_har_report(report: dict, directory: Path) -> Path:
    body = (json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2)+'\n').encode('utf-8')
    digest = hashlib.sha256(body).hexdigest()[:16]
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / ('station-cctv-har-'+digest+'.json')
    try:
        with target.open('xb') as stream:
            stream.write(body)
    except FileExistsError:
        if target.read_bytes() != body:
            raise
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--station',choices=STATIONS)
    group.add_argument('--all',action='store_true',help='Read each of the six supplied pages serially')
    group.add_argument('--har',type=Path,nargs='+',help='Inspect one or more existing sanitized Chrome HAR files offline')
    parser.add_argument('--output-dir',type=Path,default=HAR_OUTPUT_DIR,help='Folder for sanitized offline HAR report')
    parser.add_argument('--camera',help='Exact source ID or public button label on --station; inspect viewer HTML only')
    args=parser.parse_args()
    if args.camera and not args.station:
        parser.error('--camera requires --station')
    if args.har:
        try:
            result=inspect_hars(read_har(path) for path in args.har)
            target=save_har_report(result,args.output_dir)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            parser.error('Could not inspect sanitized HAR: '+type(exc).__name__)
        print('Saved: '+str(target), file=sys.stderr)
    else:
        result=inventory(STATIONS if args.all else (args.station,),args.camera)
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__': main()
