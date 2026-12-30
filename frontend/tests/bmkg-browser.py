"""Offline Stage L5 production matrix. Start Next on 127.0.0.1:3092 first.

Reuses S1's synthetic transit/basemap fixtures; requires already-installed Python
Playwright and Chrome. Writes screenshots only under the ignored .next directory.
"""
import importlib.util
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from playwright.sync_api import sync_playwright

spec = importlib.util.spec_from_file_location('s1', Path(__file__).with_name('schedule-browser.py'))
s1 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(s1)
instant = datetime.now(timezone.utc)
issued = (instant - timedelta(minutes=5)).isoformat()
effective = (instant - timedelta(minutes=2)).isoformat()
expires = (instant + timedelta(hours=2)).isoformat()
features, items = [], []
for index, severity in enumerate(['Extreme','Severe','Moderate','Minor','Unknown']):
    x = 106.809 + index * .006
    geometry = dict(type='Polygon',coordinates=[[[x,-6.197],[x+.004,-6.197],
                    [x+.004,-6.189],[x,-6.189],[x,-6.197]]])
    props = dict(id=str(index),headline='Hujan Lebat disertai Petir di Jakarta',severity=severity,
                 areas=['Jakarta'],description='CIGOMBONG <img src=x onerror="window.__xss=true">',
                 issued=issued,effective=effective,expires=expires)
    feature = dict(type='Feature',geometry=geometry,properties=props)
    features.append(feature)
    items.append(dict(**props,polygons=[feature]))
items.append(dict(id='text',headline='Kepulauan Seribu (teks-only)',description='Peringatan teks asli',
                  severity='Moderate',areas=['Kepulauan Seribu'],issued=issued,
                  effective=effective,expires=expires,polygons=[]))
active = dict(status='ok',items=items,features=features,fetched_at=issued,
              stale=False,partial=False,outside_region_count=10,text_only_count=1)

with sync_playwright() as p:
    browser = p.chromium.launch(channel='chrome',headless=True,args=['--use-angle=swiftshader','--enable-webgl'])
    for theme in ['light','dark']:
        for width,height in [(360,740),(768,900),(1280,800),(1440,900)]:
            context = browser.new_context(viewport=dict(width=width,height=height),reduced_motion='reduce')
            page = context.new_page()
            errors, advisories = [], []
            page.on('pageerror',lambda e:errors.append(str(e)))
            def console(message):
                if message.type not in ('error','warning'):
                    return
                # Software WebGL/screenshot readbacks emit browser performance advisories;
                # keep those separate from application/MapLibre validation warnings.
                if message.type == 'warning' and (message.text.startswith('Canvas2D:') or
                        ('GL Driver Message' in message.text and 'GPU stall due to ReadPixels' in message.text)):
                    advisories.append(message.text)
                else:
                    errors.append(message.text)
            page.on('console',console)
            mode = ['active']
            def request(route):
                url = route.request.url
                if '/api/osint/bmkg/warnings' in url:
                    response = active if mode[0]=='active' else dict(active,stale=True,partial=True) if mode[0]=='stale' else dict(active,items=[],features=[],outside_region_count=0,partial=False,stale=False)
                    if mode[0]=='error':
                        response=dict(response,status='unavailable',message='Refresh gagal',fetched_at=None)
                    route.fulfill(json=response)
                elif '/api/osint/bmkg/weather' in url:
                    row=dict(code='fixture',village='Fixture',city='Jakarta',condition='Hujan Ringan',
                             temperature=28,humidity=80,wind=8,direction='W',issued=issued,valid=expires)
                    route.fulfill(json=dict(status='ok',items=[row],features=[dict(type='Feature',
                        geometry=dict(type='Point',coordinates=[106.824,-6.193]),properties=row)]))
                else:
                    s1.requests(route)
            page.route('**/*',request)
            page.add_init_script("""localStorage.setItem('jdtrack-theme-pref',THEME);
              window.__s1vehicles=VEHICLES;window.__s1sockets=[];
              window.WebSocket=class {constructor(){this.readyState=1;window.__s1sockets.push(this);
              setTimeout(()=>{this.onopen?.();this.emit({type:'hello',static_version:VERSION});
              this.emit({type:'feed',...META});this.send();},100);}
              emit(data){this.onmessage?.({data:JSON.stringify(data)});}
              send(){this.emit({type:'snap',vehicles:window.__s1vehicles,truncated:false});}close(){}};
              """.replace('THEME',json.dumps(theme)).replace('VEHICLES',json.dumps(s1.vehicles))
                  .replace('VERSION',json.dumps(s1.VERSION)).replace('META',json.dumps(s1.META)))
            page.goto(s1.BASE,wait_until='networkidle')
            page.wait_for_function(s1.MAP)
            page.evaluate("window.__s1map.jumpTo({center:[106.824,-6.193],zoom:13})")
            assert [f['vehicle_id'] for f in s1.features(page)] == ['v3']
            control=page.get_by_role('button',name=re.compile(r'^(Lapisan|Kontrol)$')).filter(visible=True)
            control.click()
            toggle=page.get_by_role('checkbox',name='Peringatan Dini BMKG',exact=True)
            toggle.check()
            page.get_by_text(re.compile('Diperbarui')).wait_for()
            assert page.get_by_text('Tanpa area poligon peta (teks-only).',exact=True).is_visible()
            assert page.get_by_text(re.compile('10 area/peringatan di luar')).is_visible()
            # Focus closes the panel and uses bounds from the individual warning.
            page.get_by_role('button',name='Lihat area peringatan',exact=True).first.click()
            page.wait_for_function("!!window.__s1map.getLayer('jd-bmkg-cap-line')")
            colors=page.evaluate("window.__s1map.getPaintProperty('jd-bmkg-cap-line','line-color')")
            assert all(severity in colors for severity in ['Extreme','Severe','Moderate','Minor'])
            point=page.evaluate("()=>{const p=window.__s1map.project([106.811,-6.193]);const r=window.__s1map.getCanvas().getBoundingClientRect();return [r.x+p.x,r.y+p.y];}")
            page.mouse.click(*point)
            popup=page.locator('.bmkg-warning-popup')
            popup.wait_for()
            assert 'di Jakarta' in popup.inner_text() and 'CIGOMBONG <img' in popup.inner_text()
            assert popup.locator('img').count()==0 and not page.evaluate('!!window.__xss')
            assert 'Extreme' in popup.inner_text() and 'Sumber: BMKG' in popup.inner_text()
            output=Path('.next/l5-browser');output.mkdir(parents=True,exist_ok=True)
            page.screenshot(path=str(output/f'{theme}-{width}x{height}-popup.png'))
            control.click()
            # Enable rain AFTER CAP: still below CAP, not above it.
            page.get_by_role('radio',name='Kondisi / Hujan',exact=True).click()
            page.wait_for_function("!!window.__s1map.getLayer('jd-weather-rain-tint')")
            order=page.evaluate("window.__s1map.getStyle().layers.map(l=>l.id)")
            assert order.index('jd-weather-rain-tint') < order.index('jd-bmkg-cap-fill') < order.index('jd-bmkg-cap-line') < order.index('traffic-corridors-line') < order.index('trains-body')
            for case in ['stale','empty','error']:
                toggle.uncheck()
                assert popup.count()==0
                mode[0]=case;toggle.check()
                expected='Snapshot terakhir' if case=='stale' else 'Tidak ada peringatan dini aktif untuk Jabodetabek.' if case=='empty' else 'Gagal memuat / refresh peringatan'
                page.get_by_text(re.compile(re.escape(expected))).wait_for()
                if case=='stale':
                    assert page.get_by_text(re.compile('Data sebagian')).count() > 0
                    assert page.get_by_text(re.compile('Diperbarui')).count() == 1
                if case=='error':
                    assert page.get_by_text('Tidak ada peringatan dini aktif untuk Jabodetabek.',exact=True).count()==0
                page.screenshot(path=str(output/f'{theme}-{width}x{height}-{case}.png'))
            page.get_by_role('button',name='Tutup panel',exact=True).click()
            credit=page.get_by_text('Sumber: BMKG',exact=True).filter(visible=True).first.bounding_box()
            osm=page.get_by_role('link',name='© OpenStreetMap contributors',exact=True).first.bounding_box()
            assert credit and osm and (credit['y']+credit['height'] <= osm['y'] or osm['y']+osm['height'] <= credit['y'] or credit['x']+credit['width'] <= osm['x'] or osm['x']+osm['width'] <= credit['x'])
            assert not page.evaluate("[...document.querySelectorAll('*')].some(e=>getComputedStyle(e).backdropFilter.includes('blur'))")
            assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
            assert not errors,errors
            print(f'PASS {theme} {width}x{height}: severity/popup/XSS/focus/order/text-only/stale/partial/empty/error/credits; zero errors/MapLibre warnings; {len(advisories)} Chrome readback advisories',flush=True)
            context.close()
    browser.close()
