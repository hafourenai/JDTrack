"""Production smoke check using installed Python Playwright and Chrome; no backend needed.

Start Next on 127.0.0.1:3092 before running this file. All API, websocket,
basemap and glyph requests are fixtures. No operator service is contacted.
"""
import json
import re
import os
from urllib.parse import urlsplit
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = 'http://127.0.0.1:3092'
VERSION = '1234567890abcdef'
routes, stops, patterns, vehicles = [], [], [], []
for i, (rid, name, source, number) in enumerate([
    ('KRL:BOGOR', 'KRL Bogor Nambo', 'schedule_sim', 'NMO-01'),
    ('MRT:NS', 'MRT Jakarta', 'schedule_sim', 'MRT-W0-001'),
    ('TJ:1', 'TransJakarta', 'schedule_traffic_sim', 'TJ-SYNTH'),
    ('KRL:LIVE', 'KRL GPS', 'live_gps', '1192'),
]):
    lat = -6.187 - i * .004
    rail = i != 2
    coords = [[106.820, lat], [106.826, lat], [106.832, lat]]
    routes.append(dict(route_id=rid, short_name=['B', 'M', '1', 'GPS'][i],
                       long_name=name, mode_category='rail' if rail else 'brt',
                       operator_code='TJ' if i == 2 else 'KRL',
                       color_hex=['#E30A16', '#1D4ED8', '#f97316', '#16a34a'][i]))
    refs = []
    names = ['Pondok Rajeg', 'Cibinong', 'Nambo'] if i == 0 else ['Origin', 'Middle', 'Destination']
    for j, name in enumerate(names):
        sid = ['KRL:PDRG', 'KRL:CBN', 'KRL:NMO'][j] if i == 0 else f'{i}-{j}'
        stops.append(dict(stop_id=sid, name=name, lon=coords[j][0], lat=lat, routes=[rid]))
        refs.append(dict(stop_id=sid, stop_seq=j, stop_dist_m=j * 650))
    patterns.append(dict(pattern_id=f'p{i}', route_id=rid, direction_id=0, coords=coords,
                         cum_dist_m=[0, 650, 1300], total_length_m=1300, stops=refs))
    vehicles.append(dict(vehicle_id=f'v{i}', route_id=rid, pattern_id=f'p{i}', lat=lat,
                         lon=106.826, bearing=90, speed_mps=0, delay_sec=0, source=source,
                         confidence=.8, updated_at='2026-12-30T03:00:00Z',
                         mode_category='rail' if rail else 'brt', train_number=number,
                         headsign=names[-1], car_count=6 if rail else 1, car_length_m=20,
                         dist_m=650, status='STOPPED_AT', prev_stop_name=names[1],
                         next_stop_name=names[2], eta_next_stop_sec=90, next_arrival_sec=40000))

for rid, entries in [('KRL:CIKARANG', [('KRL:CKR', 'Cikarang'), ('KRL:KAT', 'Karet')]),
                     ('KRL:RANGKASBITUNG', [('KRL:RK', 'Rangkasbitung')]),
                     ('KRL:TANGERANG', [('KRL:TNG', 'Tangerang')])]:
    refs = []
    for index, (sid, name) in enumerate(entries):
        stops.append(dict(stop_id=sid, name=name, lon=106.82 + index * .001, lat=-6.20, routes=[rid]))
        refs.append(dict(stop_id=sid, stop_seq=index, stop_dist_m=index * 650))
    patterns.append(dict(pattern_id=rid, route_id=rid, direction_id=0,
                         coords=[[106.82, -6.20], [106.83, -6.20]], cum_dist_m=[0, 650],
                         total_length_m=650, stops=refs))

META = dict(connected=True, stream_active=True, active_vehicles=4,
            counts_by_source=dict(live_gps=1, crowd=0, schedule_sim=2, schedule_traffic_sim=1),
            counts_by_route={v['route_id']: dict(live=int(v['source'] == 'live_gps'),
                                               est=int(v['source'] != 'live_gps')) for v in vehicles},
            static_version=VERSION, server_time='2026-12-30T03:00:00Z')
STYLE = dict(version=8, glyphs='https://s1-fixture.invalid/{fontstack}/{range}.pbf',
             sources={'base': dict(type='geojson', data=dict(type='FeatureCollection', features=[]),
                                   attribution='© OpenStreetMap contributors')},
             layers=[dict(id='background', type='background', paint={'background-color': '#11192C'})])
OPENKRL_FAILURES = 0
EXPECTED_503 = 0

# Locate the existing map ref through React for GeoJSON assertions. Product code
# has no test globals. Inspector selection below uses actual rendered map clicks.
MAP = """() => {
 const el=document.querySelector('main'); if(!el)return false;
 const key=Object.keys(el).find(k=>k.startsWith('__reactFiber'));
 const seen=new Set(); function find(f){if(!f||seen.has(f))return null;seen.add(f);
 const m=f.memoizedProps?.mapInstanceRef?.current;if(m?.getSource)return m;
 return find(f.child)||find(f.sibling);}
 window.__s1map=find(el[key]);return !!window.__s1map?.getSource('trains-src');
}"""


def requests(route):
    url = route.request.url
    if '/api/' in url:
        if '/meta' in url:
            body = META
        elif 'core-' in url:
            body = dict(routes=routes, stops=stops)
        elif 'patterns-' in url:
            body = dict(patterns=patterns)
        elif '/api/openkrl/' in url:
            global OPENKRL_FAILURES, EXPECTED_503
            if OPENKRL_FAILURES:
                OPENKRL_FAILURES -= 1
                EXPECTED_503 += 1
                route.fulfill(status=503, json={'detail': 'Jadwal Open-KRL belum tersedia'})
                return
            station = url.rsplit('/', 1)[1]
            body = dict(station=station, openkrl_station_id=None if station == 'KAT' else station,
                        available_day_types=['sunday'] if station == 'CBN' else ['weekday', 'sunday'],
                        metadata=dict(captures=dict(weekday='2026-10-12', saturday=None, sunday='2026-10-11')),
                        departures=dict(weekday=[dict(time='07:15:00', service_seconds=26100,
                            train_id='1501C', dest='JAKARTAKOTA', route='NAMBO-JAKARTAKOTA', dest_time='02:40:00')],
                            saturday=[], sunday=[dict(time='06:50:00', service_seconds=24600,
                            train_id='1401C', dest='JAKARTAKOTA', route='NAMBO-JAKARTAKOTA')] ))
        elif '/cctv/cameras' in url:
            body = dict(cameras=[dict(camera_id='s1cam', name='Camera fixture', corridor='Fixture',
                         operator='Fixture', lat=-6.18, lon=106.834, status='online', featured=True,
                         stream_type='snapshot', stream_url=BASE + '/brand/jdt-mark.png')])
        elif '/traffic/' in url:
            body = dict(corridors=[dict(corridor_id='traffic', name='Fixture', zone='Fixture',
                        coords=[[106.818, -6.207], [106.835, -6.207]], speed_mps=4,
                        free_flow_mps=10, congestion_ratio=.4, source='historical_mock',
                        updated_at=META['server_time'])])
        else:
            body = dict(status='ok', items=[], features=[])
        route.fulfill(json=body)
    elif 's1-fixture.invalid' in url:
        route.fulfill(body=b'', content_type='application/x-protobuf')
    elif 'openfreemap' in url or (route.request.resource_type == 'fetch' and '/_next/' not in url):
        route.fulfill(json=STYLE)
    elif url.startswith(BASE):
        build = os.environ.get('JDTRACK_BROWSER_BUILD')
        if build:
            path = urlsplit(url).path
            root = Path(build).resolve()
            if path == '/':
                asset = root / '.next/server/app/index.html'
            elif path.startswith('/_next/static/'):
                asset = root / '.next/static' / path.removeprefix('/_next/static/')
            else:
                asset = root / 'public' / path.lstrip('/')
            if asset.resolve().is_relative_to(root) and asset.is_file():
                route.fulfill(path=str(asset))
            else:
                route.fulfill(status=404)
        else:
            route.continue_()
    else:
        route.fulfill(body='', status=200)


def features(page):
    return page.evaluate("""['trains-src','vehicles-src'].flatMap(id=>
      window.__s1map.getSource(id)?._data?.features||[]).filter(f=>f.properties.vehicle_id)
      .map(f=>f.properties)""")


def select(page, index):
    point = page.evaluate("""i=>{const v=window.__s1vehicles[i];
      const p=window.__s1map.project([v.lon,v.lat]);
      const r=window.__s1map.getCanvas().getBoundingClientRect();return [r.x+p.x,r.y+p.y];}""", index)
    page.mouse.click(*point)


if __name__ == '__main__':
    with sync_playwright() as p:
        browser = p.chromium.launch(channel='chrome', headless=True,
                                    args=['--use-angle=swiftshader', '--enable-webgl'])
        for theme in ['light', 'dark']:
            for width, height in [(360, 740), (768, 900), (1280, 800), (1440, 900)]:
                context = browser.new_context(viewport=dict(width=width, height=height), reduced_motion='reduce')
                page = context.new_page()
                errors = []
                EXPECTED_503 = 0
                page.on('pageerror', lambda e: errors.append(str(e)))
                def console(message):
                    global EXPECTED_503
                    if message.type == 'error' and '503 (Service Unavailable)' in message.text and EXPECTED_503:
                        EXPECTED_503 -= 1
                        return
                    if message.type == 'error' or (message.type == 'warning' and
                            not message.text.startswith('Canvas2D:') and 'GPU stall due to ReadPixels' not in message.text):
                        errors.append(message.text)
                page.on('console', console)
                page.route('**/*', requests)
                page.add_init_script("""localStorage.setItem('jdtrack-theme-pref',THEME);
                  window.__s1vehicles=VEHICLES;window.__s1sockets=[];
                  window.WebSocket=class {constructor(){this.readyState=1;window.__s1sockets.push(this);
                  setTimeout(()=>{this.onopen?.();this.emit({type:'hello',static_version:VERSION});
                  this.emit({type:'feed',...META});this.send();},100);}
                  emit(data){this.onmessage?.({data:JSON.stringify(data)});}
                  send(){this.emit({type:'snap',vehicles:window.__s1vehicles,truncated:false});}close(){}};
                  """.replace('THEME', json.dumps(theme)).replace('VEHICLES', json.dumps(vehicles))
                      .replace('VERSION', json.dumps(VERSION)).replace('META', json.dumps(META)))
                page.goto(BASE, wait_until='networkidle')
                try:
                    page.wait_for_function(MAP, timeout=20000)
                except Exception:
                    print('Browser diagnostics:', errors, page.locator('body').inner_text()[:1200], flush=True)
                    print(page.evaluate("({map:!!window.__s1map,loaded:window.__s1map?.isStyleLoaded(),sockets:window.__s1sockets.length})"), flush=True)
                    raise
                page.evaluate("window.__s1map.jumpTo({center:[106.826,-6.193],zoom:13})")
                page.wait_for_timeout(500)
                assert [f['vehicle_id'] for f in features(page)] == ['v3'], features(page)
                page.get_by_role('button', name='Halte', exact=True).filter(visible=True).click()
                page.get_by_role('button', name='Jadwal via Open-KRL').click()
                assert page.get_by_text('Open-KRL · data jadwal CC-BY 4.0; koordinat OSM ODbL. Tidak berafiliasi dengan KAI Commuter.').is_visible()
                assert page.get_by_text('Jadwal statis, bukan GPS langsung atau status keterlambatan.', exact=False).is_visible()
                page.get_by_label('Stasiun keberangkatan').select_option('KRL:NMO')
                page.get_by_label('Tipe hari layanan').select_option('weekday')
                page.get_by_text('1501C', exact=True).wait_for()
                assert page.get_by_text('07:15:00', exact=True).is_visible()
                assert not page.get_by_text('02:40:00', exact=True).count()
                assert page.get_by_label('Tipe hari layanan').locator('option[value="saturday"]').is_disabled()
                page.get_by_label('Tipe hari layanan').select_option('sunday')
                assert page.get_by_text('1401C', exact=True).is_visible()
                page.get_by_label('Lin KRL').select_option('cikarang')
                page.get_by_label('Stasiun keberangkatan').select_option('KRL:KAT')
                page.get_by_text('Stasiun ini belum tersedia dalam tangkapan Open-KRL.').wait_for()
                page.get_by_label('Lin KRL').select_option('rangkasbitung')
                page.get_by_label('Stasiun keberangkatan').select_option('KRL:RK')
                page.get_by_text('1501C', exact=True).wait_for()
                page.get_by_label('Lin KRL').select_option('tangerang')
                page.get_by_label('Stasiun keberangkatan').select_option('KRL:TNG')
                page.get_by_text('1501C', exact=True).wait_for()
                page.get_by_label('Lin KRL').select_option('bogor')
                page.get_by_text('1501C', exact=True).wait_for()
                OPENKRL_FAILURES = 1
                page.get_by_label('Stasiun keberangkatan').select_option('KRL:CBN')
                page.get_by_text('Jadwal Open-KRL belum dapat dimuat.', exact=False).wait_for()
                page.get_by_role('button', name='Coba lagi').click()
                page.get_by_text('Tangkapan Hari Kerja belum tersedia.', exact=False).wait_for()
                page.get_by_role('button', name='Halte', exact=True).filter(visible=True).click()
                nav = page.get_by_role('button', name='Armada', exact=True).filter(visible=True)
                nav.click()
                assert page.get_by_text('KRL GPS', exact=True).is_visible()
                assert page.get_by_text('KRL Bogor Nambo', exact=True).count() == 0
                page.evaluate("window.__s1sockets.forEach(s=>s.emit({type:'snap',vehicles:window.__s1vehicles.slice(0,3),truncated:false}))")
                page.get_by_role('button', name='Aktifkan Simulasi armada', exact=True).click()
                page.get_by_text('KRL Bogor Nambo', exact=True).wait_for()
                nav.click()
                page.wait_for_timeout(400)
                assert {f['vehicle_id'] for f in features(page)} == {'v0', 'v1', 'v2'}
                for i in [0, 1, 2]:
                    select(page, i)
                    card = page.locator('article').filter(has=page.get_by_role('button', name='Tutup inspektor'))
                    card.wait_for()
                    text = card.inner_text()
                    assert 'Ilustrasi jalur' in text and 'Jam tiba dan ETA disembunyikan.' in text, text
                    assert 'Jadwal tiba' not in text and not re.search(r'ETA\s+\d', text), text
                    assert vehicles[i]['train_number'] not in text, text
                    assert ('GTFS belum terverifikasi' if i == 2 else 'jadwal belum resmi') in text, text
                    if i == 2:
                        assert 'PT Transportasi Jakarta (CC BY 4.0)' in text
                    page.get_by_role('button', name=re.compile(r'^(Lapisan|Kontrol)$')).filter(visible=True).click()
                    summary = page.get_by_text('Peta & Lalu Lintas', exact=True)
                    if not page.get_by_role('checkbox', name='Simulasi armada', exact=True).is_visible():
                        summary.click()
                    toggle = page.get_by_role('checkbox', name='Simulasi armada', exact=True)
                    toggle.uncheck()
                    page.get_by_role('button', name='Tutup panel', exact=True).click()
                    assert card.count() == 0
                    page.wait_for_timeout(200)
                    assert features(page) == []
                    page.get_by_role('button', name=re.compile(r'^(Lapisan|Kontrol)$')).filter(visible=True).click()
                    if not toggle.is_visible():
                        page.get_by_text('Peta & Lalu Lintas', exact=True).click()
                    toggle.check()
                    page.get_by_role('button', name='Tutup panel', exact=True).click()
                    page.wait_for_timeout(200)
                page.evaluate("window.__s1sockets.forEach(s=>s.emit({type:'snap',vehicles:window.__s1vehicles,truncated:false}))")
                page.wait_for_timeout(200)
                select(page, 3)
                text = page.locator('article').inner_text()
                assert '1192' in text and 'ETA 2 mnt' in text and 'Jadwal tiba' in text, text
                for source, end, expected, unlocked in [
                    ('schedule_sim', None, 'Estimasi posisi dari jadwal resmi · GAPEKA 2025', True),
                    ('schedule_sim', '2025-12-31', 'Jadwal resmi telah kedaluwarsa', False),
                    ('crowd', None, 'Laporan pengguna', False),
                ]:
                    page.get_by_role('button', name='Tutup inspektor', exact=True).click()
                    page.evaluate("""params=>{
                      Object.assign(window.__s1vehicles[0], params);
                      window.__s1sockets.forEach(s=>s.send());
                    }""", dict(source=source, schedule_provenance='verified_official',
                               schedule_source_label='GAPEKA 2025', schedule_effective_from='2025-12-13',
                               schedule_effective_until=end, train_number='1204'))
                    page.wait_for_timeout(350)
                    select(page, 0)
                    card = page.locator('article')
                    card.get_by_text(expected, exact=False).first.wait_for()
                    text = card.inner_text()
                    assert ('Jadwal tiba' in text) == unlocked and ('1204' in text) == unlocked, text
                    assert ('ETA 2 mnt' in text) == unlocked, text
                assert page.evaluate("['routes-src','stops-rail-src','traffic-corridors-src','cctv-src'].every(id=>window.__s1map.getSource(id)?._data?.features.length > 0)")
                names = page.evaluate("window.__s1map.getSource('stops-rail-src')._data.features.map(f=>f.properties.name)")
                assert all(name in names for name in ['Pondok Rajeg', 'Cibinong', 'Nambo'])
                page.get_by_role('button', name='Tutup inspektor', exact=True).click()
                page.get_by_role('button', name=re.compile(r'^(Lapisan|Kontrol)$')).filter(visible=True).click()
                page.get_by_role('radio', name='Kondisi / Hujan', exact=True).click()
                page.get_by_role('button', name='Tutup panel', exact=True).click()
                credit = page.get_by_text('Sumber: BMKG', exact=True)
                credit.wait_for()
                osm = page.get_by_role('link', name='© OpenStreetMap contributors', exact=True).first
                assert osm.is_visible()
                a, b = credit.bounding_box(), osm.bounding_box()
                assert a['x'] + a['width'] <= b['x'] or b['x'] + b['width'] <= a['x'] or a['y'] + a['height'] <= b['y'] or b['y'] + b['height'] <= a['y']
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                assert not page.evaluate("[...document.querySelectorAll('*')].some(e=>getComputedStyle(e).backdropFilter.includes('blur'))")
                assert not errors, errors
                output = Path('.next/s1-browser')
                output.mkdir(parents=True, exist_ok=True)
                page.screenshot(path=str(output / f'{theme}-{width}x{height}.png'))
                print(f'PASS {theme} {width}x{height}: opt-in/list/inspectors/toggle/live/map sources; zero blur/errors', flush=True)
                context.close()
        browser.close()
