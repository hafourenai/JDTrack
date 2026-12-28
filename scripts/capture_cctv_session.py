"""Passive, operator-driven Chromium capture. Artifacts stay in .tmp/cctv-capture."""
from __future__ import annotations

import argparse
import asyncio
import csv
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from backend.cctv_djka import allowed_hosts, provider_tag, validate_candidate
from scripts.capture_depok_cctv import atomic_write_json

CAPTURE_ROOT = Path(__file__).resolve().parents[1] / '.tmp' / 'cctv-capture'
MAX_JSON = 2 * 1024 * 1024
MAX_PLAYLIST = 256 * 1024
MANIFEST_TYPES = {'application/vnd.apple.mpegurl', 'application/x-mpegurl',
                  'audio/mpegurl', 'audio/x-mpegurl', 'application/dash+xml'}
SKIP = re.compile(r'\.(?:ts|m4s|mp4|aac|mp3|webm|jpg|jpeg|png|gif|svg|ico|webp|woff2?|ttf|css)(?:$|/)', re.I)
RELEVANT = re.compile(r'camera|cctv|station|stasiun|stream|(?:^|[/_-])(?:start|stop|heartbeat)(?:$|[/_.-])', re.I)
ANALYTICS = re.compile(r'google-analytics|googletagmanager|doubleclick|/analytics(?:/|$)', re.I)
FIELDS = ('slug', 'url', 'name', 'lat', 'lon', 'location', 'featured', 'coordinate_source')


def validate_navigation(url, hosts):
    hosts = allowed_hosts(hosts or [])
    if not hosts or not isinstance(url, str) or not url.isascii() or not url.isprintable() or '\\' in url:
        raise ValueError('Supply an HTTPS URL and matching exact --allowed-host')
    p = urlsplit(url)
    if p.scheme != 'https' or p.netloc not in hosts or p.fragment:
        raise ValueError('Initial URL must match an explicit exact HTTPS host')
    return hosts


def redact_url(url):
    """Treat every query value and fragment as potentially secret, including unknown keys."""
    p = urlsplit(url)
    host = p.netloc.rsplit('@', 1)[-1]
    return urlunsplit((p.scheme, host, p.path,
                       urlencode([(k, '[REDACTED]') for k, _ in parse_qsl(p.query, keep_blank_values=True)]), ''))


def request_flags(headers, method='GET'):
    keys = {str(k).lower() for k in headers}
    return dict(header_names=sorted(keys), has_cookie='cookie' in keys,
                has_authorization='authorization' in keys, has_referer='referer' in keys,
                has_origin='origin' in keys, has_csrf=any('csrf' in k or 'xsrf' in k for k in keys),
                method=method)


def classify_response(url, content_type='', resource_type=''):
    p = urlsplit(url)
    if SKIP.search(p.path) or ANALYTICS.search(p.netloc + p.path):
        return None
    mime = content_type.partition(';')[0].strip().lower()
    if p.path.lower().endswith(('.m3u8', '.mpd')) or mime in MANIFEST_TYPES:
        return 'playlist'
    if RELEVANT.search(p.path) and (resource_type in ('xhr', 'fetch') or 'json' in mime):
        return 'api'
    return None


def decode_json(body, max_bytes):
    if len(body) > max_bytes:
        return None
    try:
        return json.loads(body)
    except (ValueError, UnicodeError):
        return None


def clean_text(value):
    # Metadata is untrusted: avoid terminal controls, URL tokens and header values in previews.
    if not isinstance(value, str) or not value.isprintable() or '\\' in value:
        return ''
    if re.search(r'https?://|cookie\s*[:=]|authorization\s*[:=]|csrf|token\s*[:=]', value, re.I):
        return ''
    return value[:200]


def camera_metadata(payload, source):
    """Associate explicit fields only with stream URLs in the same JSON object."""
    found = {}

    def visit(obj):
        if isinstance(obj, list):
            for child in obj:
                visit(child)
        elif isinstance(obj, dict):
            urls = [v for v in obj.values() if isinstance(v, str)
                    and v.startswith('https://') and urlsplit(v).path.lower().endswith(('.m3u8', '.mpd'))]
            for url in urls:
                item = {'name': clean_text(obj.get('name') or obj.get('nama') or obj.get('nama_cctv')),
                        'location': clean_text(obj.get('location')), 'lat': '', 'lon': '', 'coordinate_source': ''}
                lat, lon = obj.get('lat', obj.get('latitude')), obj.get('lon', obj.get('longitude', obj.get('lng')))
                try:
                    if isinstance(lat, bool) or isinstance(lon, bool) or lat is None or lon is None:
                        raise ValueError
                    lat, lon = float(lat), float(lon)
                    if not math.isfinite(lat + lon) or not (-90 <= lat <= 90 and -180 <= lon <= 180):
                        raise ValueError
                    item.update(lat=lat, lon=lon, coordinate_source=redact_url(source))
                except (TypeError, ValueError, OverflowError):
                    pass
                found[url] = item
            for child in obj.values():
                if isinstance(child, (dict, list)):
                    visit(child)
    visit(payload)
    return found


def playlist_metadata(url, body, page_host):
    text = body.decode('utf-8-sig', errors='replace')
    kind = 'unknown'
    if text.startswith('#EXTM3U'):
        kind = 'master' if '#EXT-X-STREAM-INF:' in text else ('media' if '#EXTINF:' in text else 'unknown')
    elif '<MPD' in text:
        kind = 'dash'
    refs = [line.strip() for line in text.splitlines() if line.strip() and not line.startswith('#')]
    refs += re.findall(r'URI="([^"]+)"', text)
    if kind == 'dash':
        refs = re.findall(r'<BaseURL[^>]*>([^<]+)</BaseURL>', text)
    hosts = sorted({urlsplit(urljoin(url, ref)).hostname for ref in refs} - {None})
    return dict(playlist_kind=kind, referenced_hosts=hosts,
                external_reference_hosts=[h for h in hosts if h != page_host])


class Recorder:
    def __init__(self, url, hosts, provider, max_json_bytes=MAX_JSON):
        self.url, self.hosts, self.provider = url, set(hosts), provider
        self.max_json_bytes = max_json_bytes
        self.streams, self.apis, self.websockets, self.metadata = {}, [], [], {}
        self.errors = 0

    def request(self, url, method, headers, resource_type=''):
        if classify_response(url, resource_type=resource_type) == 'playlist':
            self.streams.setdefault(url, {}).update(url=url, method=method, headers=dict(headers))

    def response(self, url, method, headers, status, content_type, resource_type, body=None):
        kind = classify_response(url, content_type, resource_type)
        if kind == 'playlist':
            record = self.streams.setdefault(url, {})
            record.update(url=url, method=method, headers=dict(headers), status=status, content_type=content_type)
            if body is not None and len(body) <= MAX_PLAYLIST:
                record.update(playlist_metadata(url, body, urlsplit(self.url).hostname))
                record['playlist_text'] = body.decode('utf-8-sig', errors='replace')
        elif kind == 'api':
            payload = decode_json(body, self.max_json_bytes) if body is not None else None
            self.apis.append(dict(url=url, method=method, headers=dict(headers), status=status,
                                  payload=payload, body_saved=payload is not None))
            if payload is not None:
                self.metadata.update(camera_metadata(payload, url))

    def catalog(self):
        items = []
        wake = any(r['method'] == 'POST' and re.search(r'start|wake|heartbeat', urlsplit(r['url']).path, re.I)
                   for r in self.apis)
        for url, raw in self.streams.items():
            # A technical ID identifies a captured URL; it is not a claimed camera name.
            slug = 'capture-' + hashlib.sha256(url.encode()).hexdigest()[:16]
            host = urlsplit(url).hostname or ''
            try:
                validate_candidate(url, [host])
                stage_e_compatible = True
            except ValueError:
                stage_e_compatible = False
            item = dict(id=slug, slug=slug, url=redact_url(url), stream_host=host,
                        status=raw.get('status', 'unobserved'), content_type=raw.get('content_type', ''),
                        name='', lat='', lon='', location='', coordinate_source='',
                        enabled=False, featured=False, needs_coordinates=True,
                        has_query_token=bool(urlsplit(url).query), needs_explicit_allowlist=host not in self.hosts,
                        stage_e_compatible=stage_e_compatible,
                        start_api_observed=wake, start_api_required='unverified',
                        **request_flags(raw.get('headers', {}), raw.get('method', 'GET')))
            item.update(self.metadata.get(url, {}))
            item['needs_coordinates'] = item['lat'] == '' or item['lon'] == ''
            for field in ('playlist_kind', 'referenced_hosts', 'external_reference_hosts'):
                item[field] = raw.get(field, 'unknown' if field == 'playlist_kind' else [])
            item['session_dependency'] = ('observed headers/control; requirement unverified' if any(
                item[k] for k in ('has_cookie', 'has_authorization', 'has_referer', 'has_origin', 'has_csrf', 'start_api_observed'))
                else 'no session dependency observed; public access unverified')
            items.append(item)
        return dict(version=1, provider=self.provider, target_url=redact_url(self.url),
                    allowed_hosts=sorted(self.hosts), items=items, capture_errors=self.errors)

    def session(self):
        return dict(target_url=self.url, timestamp_wib=datetime.now(timezone(timedelta(hours=7))).isoformat(),
                    provider=self.provider, streams=list(self.streams.values()), apis=self.apis,
                    websockets=self.websockets, discovered_stream_hosts=sorted({
                        urlsplit(u).hostname for u in self.streams} - {None}), capture_errors=self.errors)


def is_gitignored(path):
    result = subprocess.run(['git', 'check-ignore', '--quiet', '--', str(path.resolve())],
                            cwd=Path(__file__).resolve().parents[1], capture_output=True, check=False)
    return result.returncode == 0


def confined_path(path, provider):
    base = (CAPTURE_ROOT / provider).resolve()
    resolved = path.resolve()
    if not resolved.is_relative_to(base):
        raise ValueError('All output artifacts must stay under .tmp/cctv-capture/<provider>/')
    return resolved


def prepare_out_dir(path, provider):
    if not is_gitignored(path / 'capture-protection-check.json'):
        print('WARNING: --out-dir is not gitignored. No capture will start.')
        raise ValueError('Output directory must be gitignored')
    path = confined_path(path, provider)
    path.mkdir(parents=True, exist_ok=True)
    return path


def persist(recorder, out_dir, cookies, state):
    for suffix, value in (('cookies', cookies), ('state', state), ('session', recorder.session()),
                          ('catalog', recorder.catalog())):
        atomic_write_json(out_dir / f'{recorder.provider}_{suffix}.json', value)
    catalog = recorder.catalog()
    lines = ['# Passive CCTV capture', '', 'Observed traffic does not prove authentication requirements or redistribution permission.',
             'No activation or allowlist changes were made.', f'Capture errors: {recorder.errors}', '']
    for item in catalog['items']:
        lines.append(f"- {item['slug']}: {item['stream_host']}; HTTP {item['status']}; {item['session_dependency']}; "
                     f"needs_explicit_allowlist={str(item['needs_explicit_allowlist']).lower()}")
        for host in item['external_reference_hosts']:
            lines.append(f'- Referenced host: {host}; needs_explicit_allowlist={str(host not in recorder.hosts).lower()}')
    (out_dir / f'{recorder.provider}_capture_report.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')


def parse_selection(value, items):
    value = value.strip()
    if value.lower() == 'q':
        return []
    if value.lower() == 'all':
        return list(items)
    ids = {item['id']: i for i, item in enumerate(items)}
    chosen = set()
    for part in value.split(','):
        if part in ids:
            chosen.add(ids[part])
            continue
        if not re.fullmatch(r'[1-9][0-9]*(?:-[1-9][0-9]*)?', part.strip()):
            raise ValueError('Choose indices/ranges, IDs, all, or q')
        ends = [int(n) for n in part.split('-')]
        start, end = ends[0], ends[-1]
        if not 1 <= start <= end <= len(items):
            raise ValueError('Selection outside catalog')
        chosen.update(range(start - 1, end))
    return [item for i, item in enumerate(items) if i in chosen]


def print_catalog(catalog):
    print('[#] slug | name | stream_host | status | coords? | auth/cookie? | start-API? | token?')
    for n, item in enumerate(catalog['items'], 1):
        print(f"[{n}] {item['slug']} | {item['name'] or '(missing)'} | {item['stream_host']} | {item['status']} | "
              f"{not item['needs_coordinates']} | {item['has_authorization']}/{item['has_cookie']} | "
              f"{item['start_api_observed']} (requirement unverified) | {item['has_query_token']}")
        if item['needs_explicit_allowlist']:
            print(f"  external stream_host={item['stream_host']} needs_explicit_allowlist=true")
        for host in item['external_reference_hosts']:
            if host not in catalog['allowed_hosts']:
                print(f'  referenced stream_host={host} needs_explicit_allowlist=true')


def pick(items):
    while True:
        try:
            return parse_selection(input('Pick 1,3,5-7 / IDs / all / q: '), items)
        except ValueError:
            print('Invalid selection. Use indices/ranges, IDs, all, or q.')
        except EOFError:
            return []


def load_catalog(path):
    """Rebuild a schema-only preview; never trust extra/raw fields in a replay file."""
    data = json.loads(path.read_text(encoding='utf-8'))
    provider = provider_tag(data['provider'])
    hosts = allowed_hosts(data['allowed_hosts'])
    validate_navigation(data['target_url'], hosts)
    clean_items = []
    for item in data['items']:
        url = item['url']
        if not isinstance(url, str) or urlsplit(url).scheme not in ('https', 'http'):
            raise ValueError('Invalid catalog stream URL')
        # Replay is metadata-only; observed HTTP/ports remain reviewable, never exportable.
        allowed_hosts([urlsplit(url).hostname])
        if not url.isascii() or not url.isprintable() or '\\' in url or urlsplit(url).username:
            raise ValueError('Invalid catalog stream URL')
        recorder = Recorder(data['target_url'], hosts, provider)
        recorder.streams[url] = dict(url=url, method='GET', headers={})
        # Metadata helper requires a manifest URL; MIME-only streams can have arbitrary paths.
        metadata_url = 'https://metadata.example/camera.m3u8'
        recorder.metadata[url] = camera_metadata({'url': metadata_url, 'name': item.get('name'),
            'lat': item.get('lat'), 'lon': item.get('lon'), 'location': item.get('location')}, '')[metadata_url]
        original = item
        item = recorder.catalog()['items'][0]
        status = original.get('status')
        item['status'] = status if type(status) is int and 100 <= status <= 599 else 'unobserved'
        for field in ('has_cookie', 'has_authorization', 'has_referer', 'has_origin', 'has_csrf', 'start_api_observed', 'has_query_token'):
            item[field] = bool(original.get(field)) or item[field]
        # Preserve stable picker IDs across replay, including query-redacted URLs.
        if re.fullmatch(r'capture-[a-f0-9]{16}', str(original.get('id', ''))):
            item['id'] = item['slug'] = original['id']
        item['coordinate_source'] = redact_url(original.get('coordinate_source') or '')
        item['stage_e_compatible'] = item['stage_e_compatible'] and original.get('stage_e_compatible') is True
        item['external_reference_hosts'] = sorted(allowed_hosts(original.get('external_reference_hosts', [])))
        item['playlist_kind'] = original.get('playlist_kind') if original.get('playlist_kind') in ('master', 'media', 'dash') else 'unknown'
        clean_items.append(item)
    if len({item['id'] for item in clean_items}) != len(clean_items):
        raise ValueError('Duplicate catalog IDs')
    return dict(version=1, provider=provider, target_url=redact_url(data['target_url']),
                allowed_hosts=sorted(hosts), items=clean_items)


def export_selected(items, hosts, provider, csv_path, sql_path=None):
    """Stage E accepts only clean HTTPS HLS URLs; never strip a captured query."""
    rows = []
    for item in items:
        try:
            if item['has_query_token'] or not item.get('stage_e_compatible', False):
                raise ValueError('Token-bearing stream')
            validate_candidate(item['url'], hosts)
        except ValueError:
            print(f"Skipped {item['slug']}: Stage E needs an explicitly allowed, query-free HTTPS .m3u8 URL.")
            if item['stream_host'] not in hosts:
                print(f"  To approve this host for a later replay export, pass --allowed-host {item['stream_host']}")
            continue
        rows.append({key: (False if key == 'featured' else item.get(key, '')) for key in FIELDS})
    with csv_path.open('w', encoding='utf-8', newline='') as dst:
        writer = csv.DictWriter(dst, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    if sql_path:
        from scripts.probe_djka_trafiklive import manifest, sql_export
        sql_path.write_text(sql_export(manifest(rows, hosts=hosts, provider=provider)) if rows
                            else '-- No Stage E compatible selected candidates.\n', encoding='utf-8')
    if rows:
        flags = ' '.join('--allowed-host ' + h for h in sorted({urlsplit(row['url']).hostname for row in rows}))
        quote = lambda value: "'" + str(value).replace("'", "''") + "'"
        print(f"& .\\.venv\\Scripts\\python.exe -m scripts.probe_djka_trafiklive --input {quote(csv_path)} "
              f"{flags} --provider {provider} --output-json {quote(csv_path.with_suffix('.review.json'))}")
    return rows


async def capture(recorder, out_dir):
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        raise RuntimeError('Install: .\\.venv\\Scripts\\python.exe -m pip install playwright; '
                           '.\\.venv\\Scripts\\python.exe -m playwright install chromium') from None
    async with async_playwright() as p:
        if not Path(p.chromium.executable_path).is_file():
            raise RuntimeError('Chromium missing. Run: .\\.venv\\Scripts\\python.exe -m playwright install chromium')
        browser = await p.chromium.launch(headless=False)
        context = await browser.new_context(viewport={'width': 1440, 'height': 900}, ignore_https_errors=False)
        closed, entered = asyncio.Event(), asyncio.Event()
        tasks = set()
        cached_cookies, cached_state = [], {'cookies': [], 'origins': []}

        def schedule(coro):
            task = asyncio.create_task(coro)
            tasks.add(task)
            task.add_done_callback(tasks.discard)

        async def snapshot():
            nonlocal cached_cookies, cached_state
            try:
                cached_cookies = await context.cookies()
                cached_state = await context.storage_state()
                persist(recorder, out_dir, cached_cookies, cached_state)
            except Exception:
                recorder.errors += 1

        async def request(req):
            try:
                kind = classify_response(req.url, resource_type=req.resource_type)
                if kind == 'playlist':
                    recorder.request(req.url, req.method, await req.all_headers(), req.resource_type)
                elif kind == 'api':
                    # Save observed control requests even if no response completes.
                    recorder.apis.append(dict(url=req.url, method=req.method, headers=await req.all_headers(),
                                              status='unobserved', payload=None, post_data=req.post_data))
            except Exception:
                recorder.errors += 1

        async def response(resp):
            try:
                req = resp.request
                mime = resp.headers.get('content-type', '')
                kind = classify_response(resp.url, mime, req.resource_type)
                if kind is None:
                    return
                limit = MAX_PLAYLIST if kind == 'playlist' else recorder.max_json_bytes
                size = resp.headers.get('content-length', '')
                body = None
                # Traffic already downloaded by the operator's browser; never fetch/replay it.
                # Playwright buffers body() for unknown lengths; only bounded decoded bodies are retained.
                if not size.isdecimal() or int(size) <= limit:
                    body = await resp.body()
                    if len(body) > limit:
                        body = None
                recorder.response(resp.url, req.method, await req.all_headers(), resp.status, mime, req.resource_type, body)
                await snapshot()
            except Exception:
                recorder.errors += 1

        context.on('request', lambda req: schedule(request(req)))
        context.on('response', lambda resp: schedule(response(resp)))
        browser.on('disconnected', lambda: closed.set())

        def attach_page(page):
            page.on('websocket', lambda ws: recorder.websockets.append({'url': ws.url}))
        context.on('page', attach_page)
        page = await context.new_page()
        print('1) In Chromium, navigate/click/play the CCTV streams you want. Complete any access checks manually.')
        print('2) Return to this terminal and press Enter to save and pick, or close Chromium.')
        print('Capture is passive. No start/stop API is called by this script.')
        await snapshot()
        try:
            await page.goto(recorder.url, wait_until='domcontentloaded', timeout=30000)
        except Exception:
            print('Navigation did not complete; continue manually in Chromium if it remains open.')
        async def terminal_wait():
            # Polling avoids leaving a blocked input thread competing with the subsequent picker.
            if os.name == 'nt':
                import msvcrt
                while not closed.is_set():
                    if msvcrt.kbhit() and msvcrt.getwch() in ('\r', '\n'):
                        entered.set()
                        return
                    await asyncio.sleep(0.1)
            else:
                import select
                while not closed.is_set():
                    if select.select([sys.stdin], [], [], 0)[0]:
                        sys.stdin.readline()
                        entered.set()
                        return
                    await asyncio.sleep(0.1)
        terminal = asyncio.create_task(terminal_wait())

        async def periodic():
            while not closed.is_set():
                await asyncio.sleep(2)
                await snapshot()
        ticker = asyncio.create_task(periodic())
        waits = [asyncio.create_task(event.wait()) for event in (closed, entered)]
        try:
            await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
            ticker.cancel()
            await asyncio.gather(ticker, return_exceptions=True)
            if tasks:
                done, pending = await asyncio.wait(list(tasks), timeout=5)
                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
            if browser.is_connected():
                await snapshot()
            persist(recorder, out_dir, cached_cookies, cached_state)
        finally:
            terminal.cancel()
            ticker.cancel()
            for task in waits:
                task.cancel()
            if browser.is_connected():
                await browser.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--url')
    mode.add_argument('--replay-catalog', type=Path)
    parser.add_argument('--allowed-host', action='append', required=True)
    parser.add_argument('--provider')
    parser.add_argument('--out-dir', type=Path)
    parser.add_argument('--capture-only', action='store_true')
    parser.add_argument('--pick', action='store_true')
    parser.add_argument('--select')
    parser.add_argument('--output-csv', type=Path)
    parser.add_argument('--output-sql', type=Path)
    parser.add_argument('--max-json-bytes', type=int, default=MAX_JSON)
    args = parser.parse_args(argv)
    try:
        hosts = allowed_hosts(args.allowed_host)
        if args.max_json_bytes <= 0:
            raise ValueError('max-json-bytes must be positive')
        catalog = load_catalog(args.replay_catalog) if args.replay_catalog else None
        provider = provider_tag(args.provider or (catalog['provider'] if catalog else 'djka_official'))
        if catalog and provider != catalog['provider']:
            raise ValueError('Replay provider must match catalog')
        if not catalog:
            validate_navigation(args.url, hosts)
            if not sys.stdin.isatty():
                raise ValueError('Capture requires an interactive terminal; use --replay-catalog offline')
        out_dir = prepare_out_dir(args.out_dir or CAPTURE_ROOT / provider, provider)
        csv_path = confined_path(args.output_csv or out_dir / 'selected.csv', provider)
        sql_path = confined_path(args.output_sql, provider) if args.output_sql else None
        for path in (csv_path, sql_path):
            if path:
                path.parent.mkdir(parents=True, exist_ok=True)
        if not catalog:
            recorder = Recorder(args.url, hosts, provider, args.max_json_bytes)
            asyncio.run(capture(recorder, out_dir))
            catalog = recorder.catalog()
        print_catalog(catalog)
        print('Never commit or share the *_cookies.json, *_state.json, *_session.json files or exports.')
        if args.capture_only:
            return 0
        selected = parse_selection(args.select, catalog['items']) if args.select else (
            pick(catalog['items']) if args.pick or sys.stdin.isatty() else [])
        if selected:
            export_selected(selected, hosts, provider, csv_path, sql_path)
        return 0
    except RuntimeError as exc:
        # Only our fixed readiness errors; do not echo Playwright exceptions containing URLs.
        if str(exc).startswith(('Install:', 'Chromium missing.')):
            print(str(exc), file=sys.stderr)
            return 2
        parser.error('Capture failed; inspect local artifacts privately')
    except (ValueError, TypeError, KeyError, OSError, csv.Error):
        parser.error('Invalid inputs or inaccessible files; use exact hosts and protected local output paths')
    except Exception:
        parser.error('Browser capture failed; no upstream exception details are printed to protect session secrets')


if __name__ == '__main__':
    raise SystemExit(main())
