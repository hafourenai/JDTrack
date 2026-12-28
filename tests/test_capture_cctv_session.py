"""Offline capture fixtures only: no real browser or external connections."""
import asyncio
import builtins
import csv
import json
import socket
import sys
import types

import pytest

from scripts import capture_cctv_session as cli
from scripts import probe_djka_trafiklive as stage_e

PAGE = 'https://portal.example/station/live'
URL = 'https://portal.example/cameras/one.m3u8'
EXTERNAL = 'https://streams.example/cameras/two.m3u8'
PROVIDER = 'fixture_official'
WS = 'wss://portal.example/api/ws?src=Manggarai-302'
MEDIA = b'#EXTM3U\n#EXTINF:5,\nhttps://segments.example/part.ts?token=segment-secret\n'
HEADERS = {'Cookie': 'cookie-secret', 'Authorization': 'Bearer auth-secret',
           'X-CSRF-Token': 'csrf-secret', 'Referer': PAGE + '?key=referer-secret', 'Origin': 'https://portal.example'}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    original_connect = socket.socket.connect

    def connect(sock, address):
        # Windows asyncio creates its internal socketpair over loopback.
        if address[0] in ('127.0.0.1', '::1'):
            return original_connect(sock, address)
        forbidden()

    def forbidden(*args, **kwargs):
        pytest.fail('No network or real browser in offline tests')
    monkeypatch.setattr(socket.socket, 'connect', connect)
    monkeypatch.setattr(socket, 'getaddrinfo', forbidden)
    monkeypatch.setitem(sys.modules, 'playwright.async_api', types.SimpleNamespace(async_playwright=forbidden))


@pytest.fixture
def output(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, 'CAPTURE_ROOT', tmp_path / 'cctv-capture')
    monkeypatch.setattr(cli, 'is_gitignored', lambda path: True)
    path = cli.CAPTURE_ROOT / PROVIDER
    path.mkdir(parents=True)
    return path


def recorder():
    result = cli.Recorder(PAGE, ['portal.example'], PROVIDER)
    result.response(URL, 'GET', HEADERS, 200, 'application/vnd.apple.mpegurl', 'xhr', MEDIA)
    result.response(EXTERNAL, 'GET', {}, 403, 'application/vnd.apple.mpegurl', 'fetch', b'blocked')
    return result


def test_stage_f_websocket_entry_appears_in_catalog():
    result = cli.Recorder(PAGE, ['portal.example'], PROVIDER)
    result.websockets.append({'url': WS})
    items = result.catalog()['items']
    assert len(items) == 1
    item = items[0]
    assert item['protocol'] == 'ws' and item['delivery_hint'] == 'ws_relay_review'
    assert item['src_id'] == 'Manggarai-302' and item['ws_path'] == '/api/ws'
    assert item['status'] == 'unobserved' and item['name'] == ''
    assert item['needs_coordinates'] and not item['enabled']


def test_live_logs_are_flushed_redacted_and_deduplicated(monkeypatch):
    from unittest.mock import Mock
    printer = Mock()
    monkeypatch.setattr(builtins, 'print', printer)
    result = cli.Recorder(PAGE, ['portal.example'], PROVIDER)
    for _ in range(2):
        result.response(URL + '?token=query-secret', 'GET', HEADERS, 200, 'application/x-mpegurl', '', MEDIA)
        result.response('https://portal.example/camera.mpd?key=key-secret', 'GET', HEADERS,
                        200, 'application/dash+xml', '', b'<MPD/>')
        result.response(PAGE + '/camera/list?jwt=jwt-secret', 'GET', HEADERS, 200, 'application/json', 'fetch', b'{}')
        result.websocket(WS + '&session=session-secret')
    lines = [call.args[0] for call in printer.call_args_list]
    assert len(lines) == 4
    assert all(call.kwargs.get('flush') is True for call in printer.call_args_list)
    assert [line.split(']')[0] for line in lines] == ['[HLS', '[DASH', '[API', '[WS']
    assert 'src="Manggarai-302"' in lines[-1]
    assert not any(secret in '\n'.join(lines) for secret in ('query-secret', 'key-secret', 'jwt-secret',
                                                             'cookie-secret', 'auth-secret', 'session-secret'))
    result.quiet = True
    result.websocket(WS.replace('302', '802'))
    assert printer.call_count == 4


def test_replay_session_cli_separates_ws_review_from_hls_csv(output, capsys):
    result = recorder()
    result.websockets = [{'url': WS}, {'url': WS}, {'url': WS + '&token=query-secret'}]
    cli.persist(result, output, [{'value': 'cookie-secret'}], {'origins': []})
    raw_path = output / f'{PROVIDER}_session.json'
    protected = {p: p.read_bytes() for p in output.glob('*.json') if not p.name.endswith('_catalog.json')}
    args = ['--replay-session', str(raw_path), '--allowed-host', 'portal.example', '--select', 'all',
            '--output-manifest', str(output / 'review.json')]
    assert cli.main(args) == 0
    catalog = json.loads((output / f'{PROVIDER}_catalog.json').read_text())
    assert len(catalog['items']) == 4
    ws = [i for i in catalog['items'] if i['protocol'] == 'ws']
    assert len(ws) == 2
    assert all(i['delivery_hint'] == 'ws_relay_review' and not i['enabled'] and i['needs_coordinates'] for i in ws)
    rows = stage_e.read_rows(output / 'selected.csv')
    assert len(rows) == 1 and rows[0]['url'] == URL
    review = json.loads((output / 'review.json').read_text())
    assert len(review['items']) == 2 and all(i['protocol'] == 'ws' for i in review['items'])
    assert all(not i['enabled'] for i in review['items'])
    assert all(p.read_bytes() == content for p, content in protected.items())
    assert 'ws=2' in (output / f'{PROVIDER}_capture_report.md').read_text()
    output_text = capsys.readouterr().out
    assert 'WebSocket review' in output_text and 'query-secret' not in output_text and 'cookie-secret' not in output_text


def test_ws_catalog_replay_preserves_protocol_and_redaction(output, monkeypatch):
    result = cli.Recorder(PAGE, ['portal.example'], PROVIDER, quiet=True)
    result.websocket(WS + '&token=query-secret')
    result.websocket('wss://external.example/api/ws?src=PJL+1+(A)')
    cli.persist(result, output, [], {})
    path = output / f'{PROVIDER}_catalog.json'
    replay = cli.load_catalog(path)
    assert [i['id'] for i in replay['items']] == [i['id'] for i in result.catalog()['items']]
    assert all(i['protocol'] == 'ws' for i in replay['items'])
    assert replay['items'][0]['has_query_token'] and replay['items'][0]['src_id'] == 'Manggarai-302'
    assert replay['items'][1]['needs_explicit_allowlist']
    assert replay['items'][1]['src_id'] == 'PJL 1 (A)'
    monkeypatch.setattr(builtins, 'input', lambda *args: 'all')
    assert cli.main(['--replay-catalog', str(path), '--allowed-host', 'portal.example', '--pick']) == 0
    assert len(json.loads((output / f'{PROVIDER}_ws_review.json').read_text())['items']) == 2


@pytest.mark.parametrize('src,expected', [
    ('Bekasi-302', 'Bekasi-302'), ('PJL 1 (A)', 'PJL 1 (A)'), ('PJL 1/02', 'PJL 1/02'),
    ('a' * 80, '[REDACTED]'), ('aB7cD9eF2gH4jK6m', '[REDACTED]'),
    ('QwErTyUiOpAsDfGh', '[REDACTED]'), ('camera\n302', '[REDACTED]'),
    ('jwt.secret.value', '[REDACTED]'), ('camera|302', '[REDACTED]'),
])
def test_src_labels_are_preserved_only_when_human_readable(src, expected):
    assert cli.safe_src_id(src) == expected


@pytest.mark.parametrize('url', [
    WS.replace('wss:', 'ws:'), WS.replace('portal.example', 'user:pass@portal.example'),
    WS.replace('portal.example', '127.0.0.1'), WS.replace('portal.example', 'portal.example.'),
    WS.replace('portal.example', '*.go.id'), WS.replace('portal.example', 'portal.example:443'),
    WS + '#fragment', WS + '\n',
])
def test_rejects_unsafe_websocket_urls(url):
    with pytest.raises(ValueError):
        cli.validate_ws_url(url)


def test_websocket_requires_exact_approval_or_external_flag():
    with pytest.raises(ValueError):
        cli.validate_ws_url(WS, ['different.example'])
    assert cli.validate_ws_url(WS, ['portal.example']).hostname == 'portal.example'
    result = cli.Recorder(PAGE, ['different.example'], PROVIDER, quiet=True)
    result.websocket(WS)
    assert result.catalog()['items'][0]['needs_explicit_allowlist']


def test_manifest_requests_log_before_any_response(capsys):
    result = cli.Recorder(PAGE, ['portal.example'], PROVIDER)
    result.request(URL + '?auth=private-value', 'GET', HEADERS)
    result.request(URL + '?auth=private-value', 'GET', HEADERS)
    result.request('https://portal.example/camera.mpd', 'GET', {})
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 2 and lines[0].startswith('[HLS]') and lines[1].startswith('[DASH]')
    assert all('status=unobserved' in line for line in lines)
    assert 'private-value' not in '\n'.join(lines)


def test_fresh_cli_quiet_suppresses_live_events(output, monkeypatch, capsys):
    monkeypatch.setattr(sys.stdin, 'isatty', lambda: True)

    async def fake_capture(result, out_dir):
        result.websocket(WS)
        result.response(URL, 'GET', {}, 200, 'application/x-mpegurl', '', MEDIA)

    monkeypatch.setattr(cli, 'capture', fake_capture)
    args = ['--url', PAGE, '--provider', PROVIDER, '--allowed-host', 'portal.example', '--capture-only', '--live']
    assert cli.main(args + ['--quiet']) == 0
    text = capsys.readouterr().out
    assert '[WS]' not in text and '[HLS]' not in text
    assert 'ws_stream' in text
    assert cli.main(args) == 0
    text = capsys.readouterr().out
    assert '[WS]' in text and '[HLS]' in text


def test_replay_fourteen_stage_f_ws_selectors(output):
    result = cli.Recorder(PAGE, ['portal.example'], PROVIDER, quiet=True)
    for number in range(14):
        result.websockets.append({'url': f'wss://portal.example/api/ws?src=Fixture-{number}'})
    cli.persist(result, output, [], {})
    replay = cli.load_session(output / f'{PROVIDER}_session.json', ['portal.example'])
    assert len(replay.catalog()['items']) == 14
    assert all(i['protocol'] == 'ws' and i['needs_coordinates'] and not i['enabled'] for i in replay.catalog()['items'])


def test_ambiguous_selector_and_secret_query_are_redacted(capsys):
    result = cli.Recorder(PAGE, ['portal.example'], PROVIDER)
    url = 'wss://portal.example/api/ws?src=Fixture-1&src=Fixture-2&jwt=private-value&key=private-key'
    result.websocket(url)
    item = result.catalog()['items'][0]
    assert item['src_id'] == '[REDACTED]' and item['has_query_token']
    text = capsys.readouterr().out + json.dumps(item)
    assert not any(secret in text for secret in ('private-value', 'private-key', 'Fixture-1', 'Fixture-2'))


def test_replay_session_refuses_insecure_ws(output):
    result = cli.Recorder(PAGE, ['portal.example'], PROVIDER, quiet=True)
    result.websockets = [{'url': WS.replace('wss:', 'ws:')}]
    cli.persist(result, output, [], {})
    with pytest.raises(ValueError):
        cli.load_session(output / f'{PROVIDER}_session.json', ['portal.example'])


@pytest.mark.parametrize('host', ['*.go.id', '127.0.0.1', '[::1]', 'portal.example.',
                                  'user@portal.example', 'https://portal.example', 'portal.example:443'])
def test_exact_hosts(host):
    with pytest.raises(ValueError):
        cli.validate_navigation(PAGE, [host])


@pytest.mark.parametrize('url,hosts', [(PAGE, []), (PAGE, ['other.example']),
    (PAGE.replace('https:', 'http:'), ['portal.example']),
    (PAGE.replace('portal.example', 'user@portal.example'), ['portal.example']),
    (PAGE.replace('portal.example', 'portal.example.'), ['portal.example']),
    (PAGE + '\n', ['portal.example'])])
def test_navigation_before_launch(url, hosts):
    with pytest.raises(ValueError):
        cli.validate_navigation(url, hosts)


def test_navigation_success():
    assert cli.validate_navigation(PAGE + '?token=private', ['portal.example']) == {'portal.example'}


@pytest.mark.parametrize('path,mime,resource,expected', [
    ('/one.m3u8', '', '', 'playlist'), ('/one.mpd', '', '', 'playlist'),
    ('/manifest', 'application/dash+xml', 'fetch', 'playlist'),
    ('/camera/list', 'application/json', 'fetch', 'api'),
    ('/start-stream', 'text/plain', 'xhr', 'api'), ('/stop-stream', '', 'fetch', 'api'),
    ('/station/metadata', 'application/json', '', 'api'),
    ('/one.ts', 'application/json', 'fetch', None), ('/one.m4s', '', 'fetch', None),
    ('/one.mp4', '', 'fetch', None), ('/camera.jpg', 'application/json', 'fetch', None),
    ('/camera.css', '', 'fetch', None), ('/camera.woff2', '', 'fetch', None),
    ('/analytics/camera', 'application/json', 'fetch', None),
    ('/unrelated', 'application/json', 'fetch', None),
])
def test_filter(path, mime, resource, expected):
    assert cli.classify_response('https://portal.example' + path, mime, resource) == expected


def test_bounded_json_and_metadata():
    result = cli.Recorder(PAGE, ['portal.example'], PROVIDER, max_json_bytes=10)
    body = json.dumps({'name': 'Fixture', 'url': URL, 'lat': -6, 'lon': 106}).encode()
    result.response(PAGE + '/camera/list', 'GET', {}, 200, 'application/json', 'fetch', body)
    assert result.apis[0]['payload'] is None
    assert not result.metadata
    assert cli.decode_json(b'{bad', 10) is None
    assert cli.decode_json(b'{}', 1) is None
    result.max_json_bytes = 1000
    result.response(PAGE + '/camera/list', 'GET', {}, 200, 'application/json', 'fetch', body)
    result.request(URL, 'GET', {})
    item = result.catalog()['items'][0]
    assert item['name'] == 'Fixture' and item['lat'] == -6 and item['lon'] == 106
    assert item['coordinate_source'] == PAGE + '/camera/list'
    assert not item['needs_coordinates'] and not item['enabled']


@pytest.mark.parametrize('lat,lon', [(True, 106), ('nan', 106), (-91, 106), (-6, 181), (None, 106)])
def test_never_invent_coordinates(lat, lon):
    meta = cli.camera_metadata({'name': 'Known', 'url': URL, 'lat': lat, 'lon': lon}, PAGE)[URL]
    assert meta['lat'] == meta['lon'] == ''
    assert not cli.camera_metadata({'name': 'Station', 'lat': -6, 'lon': 106, 'child': {'url': URL}}, PAGE)[URL]['name']


def test_secret_safe_catalog_and_raw_session(output, capsys):
    result = recorder()
    secret_url = URL + '?token=query-secret&custom=other-secret#fragment-secret'
    result.response(secret_url, 'GET', HEADERS, 200, 'application/x-mpegurl', '', MEDIA)
    result.response(PAGE + '/start-stream?csrf=api-secret', 'POST', HEADERS, 200,
                    'application/json', 'fetch', b'{"token":"payload-secret"}')
    cli.persist(result, output, [{'value': 'cookie-secret'}], {'origins': [{'value': 'storage-secret'}]})
    catalog = json.loads((output / f'{PROVIDER}_catalog.json').read_text())
    cli.print_catalog(catalog)
    safe = json.dumps(catalog) + capsys.readouterr().out + (output / f'{PROVIDER}_capture_report.md').read_text()
    for secret in ('cookie-secret', 'auth-secret', 'csrf-secret', 'referer-secret', 'query-secret',
                   'other-secret', 'fragment-secret', 'api-secret', 'payload-secret', 'segment-secret', 'storage-secret'):
        assert secret not in safe
    raw = json.loads((output / f'{PROVIDER}_session.json').read_text())
    assert raw['streams'][0]['headers'] == HEADERS
    assert raw['streams'][2]['url'] == secret_url
    assert raw['timestamp_wib'].endswith('+07:00')
    assert raw['apis'][0]['payload']['token'] == 'payload-secret'
    assert catalog['items'][2]['has_query_token']
    item = catalog['items'][0]
    assert item['has_cookie'] and item['has_authorization'] and item['has_csrf'] and item['has_referer']
    assert item['start_api_observed'] and item['start_api_required'] == 'unverified'
    assert 'cookie' in item['header_names']
    assert catalog['items'][1]['needs_explicit_allowlist']
    assert item['external_reference_hosts'] == ['segments.example']
    assert item['needs_coordinates'] and item['name'] == ''


def test_playlist_inspection():
    meta = cli.playlist_metadata(URL, MEDIA, 'portal.example')
    assert meta['playlist_kind'] == 'media'
    master = b'#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=100\nvariant.m3u8\n'
    assert cli.playlist_metadata(URL, master, 'portal.example')['playlist_kind'] == 'master'
    assert cli.playlist_metadata(URL, b'<MPD><BaseURL>https://dash.example/</BaseURL></MPD>', 'portal.example')['external_reference_hosts'] == ['dash.example']


@pytest.mark.parametrize('value,indices', [('1', [0]), ('1,2-3', [0, 1, 2]), ('all', [0, 1, 2]),
                                        ('q', []), ('1,1', [0]), ('b', [1])])
def test_picker_parser(value, indices):
    items = [{'id': name} for name in ('a', 'b', 'c')]
    assert cli.parse_selection(value, items) == [items[i] for i in indices]


@pytest.mark.parametrize('value', ['', '0', '4', '3-1', '1-999999999999', '1,,2', 'unknown'])
def test_invalid_selection(value):
    with pytest.raises(ValueError):
        cli.parse_selection(value, [{'id': 'a'}])


def test_interactive_pick(monkeypatch):
    values = iter(['bad', '1'])
    monkeypatch.setattr(builtins, 'input', lambda *args: next(values))
    assert cli.pick([{'id': 'a'}]) == [{'id': 'a'}]


def test_csv_sql_and_stage_e_compatibility(output, capsys):
    result = recorder()
    result.metadata[URL] = cli.camera_metadata({'url': URL, 'name': "Fixture O'Brien", 'lat': -6, 'lon': 106}, PAGE)[URL]
    items = result.catalog()['items']
    path, sql = output / 'selected.csv', output / 'selected.sql'
    rows = cli.export_selected(items, ['portal.example', 'streams.example'], PROVIDER, path, sql)
    loaded = stage_e.read_rows(path)
    data = stage_e.manifest(loaded, hosts=['portal.example', 'streams.example'], provider=PROVIDER)
    assert len(rows) == 2 and len(data['cameras']) == 1
    assert loaded[1]['lat'] == loaded[1]['lon'] == ''
    assert all(row['featured'] == 'False' for row in loaded)
    assert all(not row['enabled'] for row in data['_review'])
    text = sql.read_text()
    assert 'ON CONFLICT (camera_id) DO NOTHING' in text and "O''Brien" in text
    assert 'FALSE' in text and 'capture-' in text
    output_text = capsys.readouterr().out
    assert '--allowed-host portal.example --allowed-host streams.example' in output_text
    assert '--live' not in output_text


def test_no_token_dash_or_unapproved_host_export(output):
    result = recorder()
    result.request(URL + '?access_token=private', 'GET', {})
    result.request('https://portal.example/one.mpd', 'GET', {})
    result.request('https://portal.example:8443/one.m3u8', 'GET', {})
    result.request('https://user:password-secret@portal.example/one.m3u8', 'GET', {})
    result.request(URL + '#secret-fragment', 'GET', {})
    result.request(URL.replace('https:', 'http:'), 'GET', {})
    rows = cli.export_selected(result.catalog()['items'], ['portal.example'], PROVIDER,
                               output / 'selected.csv', output / 'selected.sql')
    assert len(rows) == 1 and rows[0]['url'] == URL
    assert 'INSERT' not in (output / 'selected.sql').read_text()
    cli.persist(result, output, [], {})
    replay = cli.load_catalog(output / f'{PROVIDER}_catalog.json')
    assert len(replay['items']) == len(result.streams)
    rows = cli.export_selected(replay['items'], ['portal.example'], PROVIDER, output / 'replayed.csv')
    assert len(rows) == 1
    assert ':8443/' in replay['items'][4]['url']


def test_replay_offline_cli_and_stable_ids(output, monkeypatch, capsys):
    result = recorder()
    result.request(URL + '?token=private', 'GET', HEADERS)
    cli.persist(result, output, [], {})
    path = output / f'{PROVIDER}_catalog.json'
    replay = cli.load_catalog(path)
    assert [i['id'] for i in replay['items']] == [i['id'] for i in result.catalog()['items']]
    assert replay['items'][0]['has_cookie']
    assert replay['items'][2]['has_query_token']
    args = ['--replay-catalog', str(path), '--allowed-host', 'portal.example', '--select', 'all']
    assert cli.main(args) == 0
    assert len(stage_e.read_rows(output / 'selected.csv')) == 1
    monkeypatch.setattr(builtins, 'input', lambda *args: '1')
    assert cli.main(args[:-2] + ['--pick']) == 0
    assert cli.main(args + ['--capture-only']) == 0
    assert 'private' not in capsys.readouterr().out


def test_replay_same_redacted_url_different_tokens(output):
    result = cli.Recorder(PAGE, ['portal.example'], PROVIDER)
    for token in ('one', 'two'):
        result.request(URL + '?token=' + token, 'GET', {})
    cli.persist(result, output, [], {})
    replay = cli.load_catalog(output / f'{PROVIDER}_catalog.json')
    assert len(replay['items']) == 2


def test_nonignored_warning_and_confinement(output, monkeypatch, capsys):
    monkeypatch.setattr(cli, 'is_gitignored', lambda path: False)
    with pytest.raises(ValueError):
        cli.prepare_out_dir(output, PROVIDER)
    assert 'WARNING' in capsys.readouterr().out
    with pytest.raises(ValueError):
        cli.confined_path(output.parent / 'escaped.json', PROVIDER)
    with pytest.raises(ValueError):
        cli.confined_path(output / '..' / 'escaped', PROVIDER)


def test_capture_refuses_noninteractive_and_invalid_url(monkeypatch):
    monkeypatch.setattr(sys.stdin, 'isatty', lambda: False)
    for args in (['--url', PAGE, '--allowed-host', 'other.example'],
                 ['--url', PAGE, '--allowed-host', 'portal.example']):
        with pytest.raises(SystemExit) as exc:
            cli.main(args)
        assert exc.value.code == 2


def test_missing_playwright_is_lazy(output, monkeypatch):
    monkeypatch.setitem(sys.modules, 'playwright.async_api', None)
    with pytest.raises(RuntimeError, match='pip install playwright'):
        asyncio.run(cli.capture(recorder(), output))


@pytest.mark.parametrize('size_mode', ['known', 'unknown', 'oversized'])
def test_mocked_browser_close_saves_without_enter(output, monkeypatch, size_mode):
    """Drive production listener wiring with mocked Playwright events, never a real launch."""
    callbacks = {}
    launches = []
    body_calls = []

    class Request:
        url, method, resource_type = URL, 'GET', 'fetch'

        async def all_headers(self):
            return HEADERS

    class Response:
        url, request, status = URL, Request(), 200
        headers = {'content-type': 'application/vnd.apple.mpegurl'}
        if size_mode != 'unknown':
            headers['content-length'] = str(len(MEDIA) if size_mode == 'known' else cli.MAX_PLAYLIST + 1)

        async def body(self):
            body_calls.append(True)
            return MEDIA

    class Page:
        def on(self, event, callback):
            callbacks[event] = callback

        async def goto(self, *args, **kwargs):
            callbacks['request'](Request())
            callbacks['response'](Response())
            callbacks['websocket'](types.SimpleNamespace(url='wss://portal.example/socket?token=private'))
            await asyncio.sleep(0.01)
            browser.connected = False
            callbacks['disconnected']()

    class Context:
        def on(self, event, callback):
            callbacks[event] = callback

        async def new_page(self):
            page = Page()
            callbacks['page'](page)
            return page

        async def cookies(self):
            return [{'value': 'cookie-secret'}]

        async def storage_state(self):
            return {'cookies': [], 'origins': []}

    class Browser:
        connected = True

        def on(self, event, callback):
            callbacks[event] = callback

        async def new_context(self, **kwargs):
            assert kwargs['ignore_https_errors'] is False
            return Context()

        def is_connected(self):
            return self.connected

    browser = Browser()

    class Chromium:
        executable_path = __file__

        async def launch(self, **kwargs):
            launches.append(kwargs)
            return browser

    class Playwright:
        async def __aenter__(self):
            return types.SimpleNamespace(chromium=Chromium())

        async def __aexit__(self, *args):
            pass

    monkeypatch.setitem(sys.modules, 'playwright.async_api', types.SimpleNamespace(async_playwright=Playwright))
    asyncio.run(asyncio.wait_for(cli.capture(cli.Recorder(PAGE, ['portal.example'], PROVIDER), output), timeout=2))
    assert launches == [{'headless': False}]
    raw = json.loads((output / f'{PROVIDER}_session.json').read_text())
    assert raw['streams'][0]['headers'] == HEADERS
    assert raw['websockets'][0]['url'].endswith('token=private')
    assert (output / f'{PROVIDER}_cookies.json').exists()
    assert bool(body_calls) == (size_mode != 'oversized')
    assert ('playlist_text' in raw['streams'][0]) == (size_mode != 'oversized')
