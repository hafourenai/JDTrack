"""Offline CAP regression fixtures. Never fetch operator data or a local registry."""
import asyncio
from datetime import datetime
from xml.sax.saxutils import escape

import pytest

from backend.api import bmkg, osint


def ring(west=106.6, south=-6.7, east=106.7, north=-6.6):
    return f'{south},{west} {south},{east} {north},{east} {north},{west} {south},{west}'


def cap(title='Hujan Lebat disertai Petir di Jakarta', area='Jakarta', polygons=None, duplicate=False):
    shapes = [ring()] if polygons is None else polygons
    info = f'''<info><language>id-ID</language><severity>Moderate</severity>
    <effective>2026-12-30T15:40:00+07:00</effective><expires>2026-12-30T17:00:00+07:00</expires>
    <headline>{escape(title)}</headline><description>BABAKAN MADANG, CIGOMBONG, CIJERUK, MEGAMENDUNG, PAMIJAHAN, TAMANSARI</description>
    <area><areaDesc>{area}</areaDesc>{''.join('<polygon>'+p+'</polygon>' for p in shapes)}</area></info>'''
    return f'<alert><identifier>fixture</identifier><status>Actual</status><msgType>Alert</msgType><sent>2026-12-30T15:30:00+07:00</sent>{info * (2 if duplicate else 1)}</alert>'.encode()


def rss(titles):
    return ('<rss><channel>' + ''.join(f'<item><title>{t}</title><link>{bmkg.ROOT}{bmkg.RSS}/X{i}_alert.xml</link></item>' for i, t in enumerate(titles)) + '</channel></rss>').encode()


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    import socket
    monkeypatch.setattr(socket, 'create_connection', lambda *a, **k: pytest.fail('network forbidden'))
    monkeypatch.setattr(bmkg, 'now', lambda: datetime.fromisoformat('2026-12-30T16:00:00+07:00'))


def test_per_polygon_bbox_and_raw_labels():
    # LIVE_FINDING_2: 10 southern polygons are west of the display bbox; poly[7] intersects.
    shapes = [ring(105.8, -6.9, 106.2, -6.7) for _ in range(11)]
    shapes[7] = ring(106.241, -6.902, 106.526, -6.674)
    body = cap('Hujan Lebat disertai Petir di Banten', 'Banten', shapes)
    data = bmkg.warnings(lambda path: rss(['Banten']) if path == bmkg.RSS else body, ())
    assert len(data['items']) == 1 and len(data['items'][0]['polygons']) == 1
    assert data['outside_region_count'] == 10
    # LIVE_FINDING_1: upstream Jakarta label and Moderate must survive Bogor description.
    shapes = [ring(106.588+i*.01, -6.788, 106.7+i*.01, -6.503) for i in range(6)]
    data = bmkg.warnings(lambda path: rss(['Jakarta']) if path == bmkg.RSS else cap(polygons=shapes), ())
    item, = data['items']
    assert item['headline'] == 'Hujan Lebat disertai Petir di Jakarta'
    assert item['areas'] == ['Jakarta'] and item['severity'] == 'Moderate'
    assert 'CIGOMBONG' in item['description'] and len(item['polygons']) == 6


@pytest.mark.parametrize('name', ['Tangerang Selatan','Kota Tangerang','Kab. Tangerang','Kabupaten Tangerang',
                                 'Kota Bekasi','Kab. Bekasi','Kabupaten Bekasi','Kota Bogor','Kab. Bogor',
                                 'Kabupaten Bogor','Kepulauan Seribu','Jabodetabek','Tangsel'])
def test_text_only_keywords(name):
    body = cap(name, name, [])
    data = bmkg.warnings(lambda path: rss([name]) if path == bmkg.RSS else body, ())
    assert data['items'][0]['polygons'] == []
    assert data['text_only_count'] == 1


def test_priority_unbounded_candidates_isolation_and_dedup():
    calls = []
    titles = ['Banten'] * 12 + ['Jakarta']
    def get(path):
        calls.append(path)
        if path == bmkg.RSS:
            return rss(titles)
        if 'X0_' in path:
            return b'broken'
        return cap(polygons=['invalid',ring(),ring()], duplicate=True)
    data = bmkg.warnings(get, ())
    assert calls[1].endswith('X12_alert.xml') and len(calls) == 14
    assert len(data['items']) == 1 and len(data['items'][0]['polygons']) == 1
    assert data['partial'] and data['failed_count'] == 1


def test_deadline_retains_partial_results():
    calls = []
    def get(path):
        calls.append(path)
        if path == bmkg.RSS:
            return rss(['Jakarta'] * 14)
        if len(calls) > 3:
            raise bmkg.BudgetExhausted()
        return cap()
    data = bmkg.warnings(get, ())
    assert data['partial'] and data['skipped_count'] == 12 and len(data['items']) == 1


def test_last_good_backoff_original_timestamp_and_expiry(monkeypatch):
    clock = [0.]
    monkeypatch.setattr(osint, 'monotonic', lambda: clock[0])
    attempts = []
    def refresh(target):
        attempts.append(target)
        if len(attempts) > 1:
            return None, None
        return {'items': [1]}, 'original'
    read = osint.resilient_reader(refresh, 300, failure_ttl=45)
    async def check():
        assert await read(()) == ({'items':[1]}, 'original', False)
        clock[0] = 301
        assert await read(()) == ({'items':[1]}, 'original', True)
        clock[0] = 340
        await read(())
        assert len(attempts) == 2
        clock[0] = 347
        await read(())
        assert len(attempts) == 3
    asyncio.run(check())


@pytest.mark.parametrize('limit', ['time', 'bytes'])
def test_endpoint_partial_budget_and_fallback(monkeypatch, limit):
    clock = [0.]
    monkeypatch.setattr(bmkg, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(osint, 'monotonic', lambda: clock[0])
    monkeypatch.setenv('OSINT_BMKG_WARNINGS_ENABLED', '1')
    monkeypatch.setenv('OSINT_BMKG_WARNINGS_URL', bmkg.ROOT + bmkg.RSS)
    calls, fail = [], [False]
    def download(host, path, **kwargs):
        calls.append(kwargs)
        if fail[0]:
            raise OSError('must not leak sensitive exception text')
        if path == bmkg.RSS:
            return rss(['Jakarta'] * 14)
        if len(calls) == 3:
            if limit == 'time':
                clock[0] += 19
                return cap()
            raise osint.DownloadLimitError('limit')
        return cap()
    monkeypatch.setattr(osint, 'download', download)
    snapshot = bmkg.handler('warnings', bmkg.warnings, 300)
    async def check():
        first = await snapshot()
        assert first['partial'] and len(first['items']) == len(first['features']) == 1
        assert first['features'][0]['properties']['severity'] == 'Moderate'
        assert first['features'][0]['properties']['areas'] == ['Jakarta']
        assert len(calls) == 3 and all(c['timeout'] <= 5 for c in calls)
        clock[0] += 301
        fail[0] = True
        stale = await snapshot()
        assert stale['stale'] and stale['fetched_at'] == first['fetched_at']
        monkeypatch.setattr(bmkg, 'now', lambda: datetime.fromisoformat('2026-12-30T17:01:00+07:00'))
        expired = await snapshot()
        assert expired['stale'] and expired['items'] == expired['features'] == []
        empty = await bmkg.handler('warnings', bmkg.warnings, 300)()
        assert empty['status'] == 'unavailable'
    asyncio.run(check())


def test_bbox_boundary_inclusive():
    west, south, east, north = bmkg.JABODETABEK_BBOX
    assert bmkg.intersects(bmkg.polygon(ring(west-.1, south, west, south+.1)))
    assert not bmkg.intersects(bmkg.polygon(ring(west-.2, south, west-.01, south+.1)))


def test_all_invalid_details_never_look_like_an_empty_success():
    body = cap().replace(b'2026-12-30T17:00:00+07:00', b'bad-expiry')
    with pytest.raises(ValueError):
        bmkg.warnings(lambda path: rss(['Jakarta']) if path == bmkg.RSS else body, ())
