import json

import pytest

from scripts import inspect_station_cctv as cctv


HTML = '''<button type="button" class="x showStream" data-iter="0">1 - <span>Peron 1/2</span></button>
<input type="hidden" id="videoUrl0" value="/stream.html?src=Gambir-1" />
<button data-iter="1" class="showStream">2 - Peron 3/4</button>
<input id="videoUrl1" type="hidden" value="/stream.html?src=Gambir-2" />'''


def test_extract_only_explicit_public_camera_controls():
    items = cctv.inventory_html(HTML,'gambir')
    assert items == [dict(label='1 - Peron 1/2',source_id='Gambir-1',viewer_url=cctv.ORIGIN+'/stream.html?src=Gambir-1'),
                     dict(label='2 - Peron 3/4',source_id='Gambir-2',viewer_url=cctv.ORIGIN+'/stream.html?src=Gambir-2')]
    for bad in ('https://other.example/stream.html?src=Gambir-1','/stream.html?src=Gambir-1&token=x',
                '/api/ws?src=Gambir-1','/stream.html?src=../secret'):
        with pytest.raises(ValueError, match='viewer link'):
            cctv.inventory_html(HTML.replace('/stream.html?src=Gambir-1',bad),'gambir')
    with pytest.raises(ValueError,match='labels'):
        cctv.inventory_html(HTML.split('<input id="videoUrl1"')[0],'gambir')


def test_inventory_never_starts_or_guesses_and_stops_on_rate_limit(monkeypatch):
    requests=[]
    def read(client,url):
        requests.append(url)
        if 'manggarai' in url:
            raise ValueError('HTTP 429: restricted/rate limited; stopped without retry')
        return HTML
    monkeypatch.setattr(cctv,'read_page',read)
    monkeypatch.setattr(cctv.time,'sleep',lambda _:None)
    result=cctv.inventory(('manggarai','gambir'))
    assert len(requests)==1 and '429' in result['stations'][0]['error']
    requests.clear()
    result=cctv.inventory(('gambir',),'Gambir-999')
    assert len(requests)==1 and 'not uniquely listed' in result['stations'][0]['error']
    requests.clear()
    result=cctv.inventory(('gambir',),'Gambir-1')
    assert requests==[cctv.ORIGIN+cctv.STATION_PATH+'gambir',cctv.ORIGIN+'/stream.html?src=Gambir-1']
    assert result['stations'][0]['hls_url'] is None


def test_har_is_offline_and_never_exports_secrets_or_unrelated_traffic():
    def entry(method,url,status,mime=''):
        return {'request':{'method':method,'url':url,'headers':[{'name':'Cookie','value':'SECRET'}],
                           'postData':{'text':'SECRET'}},'response':{'status':status,'content':{'mimeType':mime,'text':'SECRET'}}}
    entries=[entry('GET',cctv.ORIGIN+'/public/stasiun/live/manggarai',200),
             entry('GET','wss://'+cctv.HOST+'/api/ws?src=SECRET&token=SECRET',101),
             entry('POST',cctv.ORIGIN+'/api/secret/SECRET?token=SECRET',403),
             entry('GET',cctv.ORIGIN+'/api/hls/SECRET/index.m3u8?token=SECRET',200,'application/vnd.apple.mpegurl'),
             entry('GET','https://other.example/SECRET.m3u8',200)]
    result=cctv.inspect_har({'log':{'entries':entries}})
    assert result['station_pages']==['manggarai']
    assert {x['kind'] for x in result['observations']}=={'station_page','websocket','other_public_origin_post','hls_playlist'}
    assert 'SECRET' not in json.dumps(result) and 'other.example' not in json.dumps(result)

def test_har_inventory_uses_only_captured_public_controls_and_matches_requests():
    import base64
    def entry(url, status, mime='', text=None, encoding=None):
        content={'mimeType':mime}
        if text is not None:
            content['text']=text
        if encoding is not None:
            content['encoding']=encoding
        return {'request':{'method':'GET','url':url,'cookies':[{'value':'PRIVATE'}]},
                'response':{'status':status,'content':content}}
    html=HTML.replace('/stream.html?src=Gambir-1',cctv.ORIGIN+'/stream.html?src=Gambir-1')
    html=html.replace('/stream.html?src=Gambir-2','/stream.html?src=Gambir-2&token=PRIVATE')
    entries=[
        entry(cctv.ORIGIN+cctv.STATION_PATH+'gambir',200,'text/html',
              base64.b64encode(html.encode()).decode(),'base64'),
        entry(cctv.ORIGIN+'/stream.html?src=Gambir-1',200,'text/html'),
        entry('wss://'+cctv.HOST+'/api/ws?src=Gambir-1',101),
        entry('wss://'+cctv.HOST+'/api/ws?src=PRIVATE',101),
        entry(cctv.ORIGIN+'/api/hls/PRIVATE/index.m3u8?token=PRIVATE',200,'application/vnd.apple.mpegurl'),
    ]
    result=cctv.inspect_har({'log':{'entries':entries}})
    row=result['station_inventory'][0]
    assert row['captured_public_html'] and row['camera_count']==2
    first,second=row['cameras']
    assert first['source_id']=='Gambir-1'
    assert {e['kind'] for e in first['observations']}=={'viewer','websocket'}
    assert second['label']=='2 - Peron 3/4'
    assert second['viewer_url'] is None and second['source_id'] is None
    assert 'PRIVATE' not in json.dumps(result)
    assert any(e['kind']=='hls_playlist' for e in result['observations'])


def test_har_missing_html_does_not_invent_camera_labels(tmp_path):
    har={'log':{'entries':[
        {'request':{'method':'GET','url':cctv.ORIGIN+cctv.STATION_PATH+'manggarai'},
         'response':{'status':200,'content':{'mimeType':'text/html'}}}
    ]}}
    result=cctv.inspect_hars([har,har])
    assert result['station_inventory']==[{'station':'manggarai','captured_public_html':False,'camera_count':0,'cameras':[]}]
    path=cctv.save_har_report(result,tmp_path)
    assert json.loads(path.read_text(encoding='utf-8'))==result
    assert cctv.save_har_report(result,tmp_path)==path

def test_ws_frames_report_only_negotiation_types_and_binary_counts():
    frames = [
        {'type': 'send', 'opcode': 1, 'data': '{"type":"webrtc/offer","value":"PRIVATE_SDP"}'},
        {'type': 'receive', 'opcode': 1, 'data': '{"type":"mse","value":"PRIVATE_MEDIA"}'},
        {'type': 'receive', 'opcode': 2, 'data': 'PRIVATE_BINARY'},
        {'type': 'receive', 'opcode': 1, 'data': '{"type":"PRIVATE_LABEL","value":"PRIVATE"}'},
    ]
    har = {'log': {'entries': [
        {'request': {'url': cctv.ORIGIN+cctv.STATION_PATH+'gambir', 'method':'GET'},
         'response': {'status': 200, 'content': {'mimeType':'text/html','text':HTML}}},
        {'request': {'url': 'wss://'+cctv.HOST+'/api/ws?src=Gambir-1','method':'GET'},
         'response': {'status':101, 'content':{}}, '_webSocketMessages':frames},
    ]}}
    result=cctv.inspect_har(har)
    first=result['station_inventory'][0]['cameras'][0]
    assert {f['kind'] for f in first['websocket_frames']}=={'webrtc/offer','mse','binary','text'}
    assert 'PRIVATE' not in json.dumps(result)
