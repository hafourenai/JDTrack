const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const ts = require('typescript');
const { createPropertyExpression, latest } = require('@maplibre/maplibre-gl-style-spec');

function load(name) {
  const source = readFileSync(__dirname + '/../src/lib/' + name + '.ts', 'utf8');
  const { outputText } = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
  });
  const out = {};
  new Function('exports', 'require', outputText)(out, path => load(path.replace('./','')));
  return out;
}

test('circle expressions compile and evaluate with missing or null measurements', () => {
  const { paints } = load('hazards');
  for (const paint of Object.values(paints)) {
    for (const [key, expr] of Object.entries(paint)) {
      if (!Array.isArray(expr)) continue;
      const compiled = createPropertyExpression(expr, latest.paint_circle[key]);
      assert.equal(compiled.result, 'success', JSON.stringify(compiled.result === 'error' && compiled.value));
      for (const properties of [{}, { mag: null, frp: null }, { mag: 'bad', frp: 'bad' }]) {
        const value = compiled.value.evaluate({ zoom: 12 }, { type: 'Point', properties });
        assert.ok(value != null && !Number.isNaN(value));
      }
    }
  }
});

test('voice commands are explicit and bilingual', () => {
  const { parseVoice } = load('voice');
  for (const [text, type, value] of [
    ['Nyalakan gempa!', 'earthquakes', true], ['earthquakes off', 'earthquakes', false],
    ['turn on wildfires', 'wildfires', true], ['matikan karhutla', 'wildfires', false],
    ['hotspot on', 'wildfires', true], ['lalu lintas mati', 'traffic', false],
    ['traffic on', 'traffic', true], ['mode F L I R', 'mode', 'FLIR'],
    ['NVG', 'mode', 'NVG'], ['CRT', 'mode', 'CRT'], ['matikan filter', 'mode', 'Normal'],
    ['dark theme', 'theme', 'dark'], ['tema terang', 'theme', 'light'], ['otomatis', 'theme', 'auto'],
    ['fly to Bogor', 'view', 'bogor'], ['ke Manggarai', 'view', 'manggarai'],
    ['nyalakan cuaca', 'weather', true], ['weather off', 'weather', false],
    ['matikan peringatan', 'warnings', false], ['warnings on', 'warnings', true],
    ['gempa BMKG on', 'bmkg', true],
    ['reset Jabodetabek', 'view', 'jabodetabek'],
  ]) assert.deepEqual(parseVoice(text), { type, value });
  for (const phrase of ['do not turn on earthquakes', 'globe on', 'gempa on off', '', 'ke London'])
    assert.equal(parseVoice(phrase), null);
});


test('BMKG time preserves seconds and source, missing measurements are explicit', () => {
  const { details, paints, wib, safeShake } = load('hazards');
  const time = '2026-12-27T20:48:32+00:00';
  assert.ok(paints.bmkg);
  assert.match(wib(time), /03[.:]48[.:]32 WIB/);
  const text = details('bmkg', 'BMKG', {time, mag: null, felt:'II - III Plered'});
  assert.match(text, /Sumber: BMKG/);
  assert.match(text, /II - III Plered/);
  assert.match(text, /Magnitudo —/);
  const url = 'https://cdn.bmkg.go.id/20261228034832.mmi.jpg';
  assert.equal(safeShake(url), url);
  assert.equal(safeShake(url.replace('.id/', '.id.example/')), null);
});

test('situational presets clear unrelated feeds', () => {
  const { preset } = load('hazards');
  assert.deepEqual(preset('Normal'), { metric:'off', fire:false, alerts:false, quakes:false });
  assert.deepEqual(preset('FLIR'), { metric:'temperature', fire:true, alerts:false, quakes:false });
  assert.deepEqual(preset('NVG'), { metric:'combined', fire:false, alerts:true, quakes:false });
  assert.deepEqual(preset('CRT'), { metric:'off', fire:false, alerts:false, quakes:true });
});

test('wind points downwind only for known bearings', () => {
  const { wind } = load('hazards');
  assert.equal(wind('W').angle, 90);
  assert.equal(wind('NNE').angle, 202.5);
  assert.match(wind('se').label, /tenggara/);
  for (const d of ['CALM','VAR','?',null]) assert.equal(wind(d).angle, null);
});

test('disabled, missing and invalid forecast points remain distinct', () => {
  const { points, feedError } = load('hazards');
  assert.match(feedError('disabled'), /dinonaktifkan/);
  assert.equal(feedError('ok'), '');
  assert.deepEqual(points([]), []);
  const point = coordinates => ({geometry:{type:'Point',coordinates},properties:{code:'x'}});
  assert.deepEqual(points([[],[null,0],[181,0],[0,91],[0,0]].map(point)), [point([0,0])]);
});

test('status requests preserve area and explicit layer commands', () => {
  const { parseVoice } = load('voice');
  for (const [phrase, value] of [['cuaca Depok','depok'],['suhu Bekasi','bekasi'],
    ['angin Jakarta Pusat','jakarta pusat'],['kelembapan Tangerang','tangerang'],['hujan Bogor','bogor']])
    assert.deepEqual(parseVoice(phrase), {type:'forecast',value});
  for (const [phrase,value] of [['peringatan dini','warnings'],['cuaca ekstrem','warnings'],
    ['gempa terbaru','quake'],['cek gempa','quake'],['ringkasan armada','fleet'],
    ['status lalu lintas','fleet'],['bantuan','help']])
    assert.deepEqual(parseVoice(phrase),{type:'report',value});
  for (const [phrase,value] of [['mode suhu','FLIR'],['angin','NVG'],['mode cuaca','NVG'],['mode angin','NVG'],['mode gempa','CRT']])
    assert.deepEqual(parseVoice(phrase),{type:'mode',value});
});

test('fleet distinguishes every source and unknown state', () => {
  const { fleet } = load('voice');
  assert.match(fleet(), /tidak tersedia/);
  assert.match(fleet({live_gps:1,crowd:2,schedule_traffic_sim:3,schedule_sim:4}),
    /GPS langsung 1.*komunitas 2.*simulasi jadwal dengan lalu lintas 3.*simulasi jadwal 4/);
});

test('synthesis cancels stale speech, prefers Indonesian and tolerates missing voices', () => {
  const { speak } = load('voice');
  const calls = [];
  const id = {lang:'id-ID'};
  const synth = {cancel:()=>calls.push('cancel'),getVoices:()=>[{lang:'en-US'},id],speak:u=>calls.push(u)};
  class Utterance { constructor(text){this.text=text;} }
  speak('tes', synth, Utterance);
  assert.equal(calls[0],'cancel');
  assert.equal(calls[1].voice,id);
  synth.getVoices = () => [];
  speak('dua', synth, Utterance);
  assert.equal(calls[3].lang,'id-ID');
  speak('stop', undefined, undefined);
});

test('briefings match villages, report active headlines and select newest quake with explicit source', async () => {
  const { report } = load('briefing');
  const data = {
    'bmkg/weather':{status:'ok',items:[{city:'Kota Depok',village:'Pancoran Mas',wind:6.3,direction:'W',condition:'Hujan Ringan',valid:'2026-12-29T08:00:00Z'}]},
    'bmkg/warnings':{status:'ok',items:[{headline:'Petir',areas:['Bogor']}]},
    'bmkg/earthquakes':{status:'disabled'},
    earthquakes:{status:'ok',features:[1,2].map(time=>({properties:{time,place:'Lokasi '+time,mag:3,depth:4}}))}
  };
  const read = async key => data[key];
  assert.match(await report({type:'forecast',value:'depok'},read),/Pancoran Mas.*Hujan Ringan.*6.3 km.jam dari barat.*WIB.*Sumber: BMKG/s);
  assert.match(await report({type:'forecast',value:'bogor'},read),/tidak ditemukan/);
  assert.match(await report({type:'report',value:'warnings'},read),/1 peringatan.*Petir.*Bogor.*Sumber: BMKG/s);
  assert.match(await report({type:'report',value:'quake'},read),/dinonaktifkan.*Lokasi 2.*Magnitudo 3.*4 km.*USGS/s);
  data['bmkg/warnings'].items = [];
  assert.match(await report({type:'report',value:'warnings'},read),/Tidak ada peringatan aktif/);
});

test('listening prompt can finish before opening microphone', () => {
  const { speak } = load('voice');
  let started = false;
  let prompt;
  const synth = {cancel(){},getVoices:()=>[],speak:u=>{prompt=u;}};
  speak('Mendengarkan',synth,class {},()=>{started=true;});
  assert.equal(started,false);
  prompt.onend();
  assert.equal(started,true);
});

test('briefing works with all feeds off and never requests microphone or map layers', async () => {
  const { report } = load('briefing');
  const calls = [];
  const result = await report({type:'report',value:'all'}, async key => {
    calls.push(key);
    return {status:'disabled'};
  }, {schedule_sim:9});
  assert.deepEqual(calls,['bmkg/weather','bmkg/warnings','bmkg/earthquakes','earthquakes']);
  assert.match(result,/dinonaktifkan.*GPS langsung 0.*simulasi jadwal 9/s);
});

test('camera URL defaults to curated and preserves other query parameters', () => {
  const { cameraUrl } = load('cameras');
  const path = '/api/cctv/cameras';
  assert.equal(cameraUrl(path), path);
  assert.equal(cameraUrl(path + '?zone=depok',true), path + '?zone=depok&all=true');
  assert.equal(cameraUrl(path + '?zone=depok&all=true',false), path + '?zone=depok');
});

test('static cameras exclude disabled rows and opt into non-featured rows', () => {
  const { adaptRest } = load('staticAdapter');
  const row = {camera_id:'a',lat:0,lon:0,stream_url:'/test',featured:true};
  const cameras = [row,{...row,camera_id:'b',featured:false},{...row,camera_id:'c',enabled:false}];
  assert.deepEqual(adaptRest({cameras}).cameras.map(c=>c.camera_id),['a']);
  assert.deepEqual(adaptRest({cctv:cameras},true).cameras.map(c=>c.camera_id),['a','b']);
});

test('catalog accepts only the newest response and selects by returned ID', async () => {
  const { catalogReader, selectedCamera } = load('cameras');
  const requests = [];
  const read = catalogReader((url,options)=>new Promise(resolve=>requests.push({url,options,resolve})));
  const old = read('/catalog',true);
  const fresh = read('/catalog',false);
  assert.deepEqual(requests.map(r=>r.url),['/catalog?all=true','/catalog']);
  assert.equal(requests[0].options.signal.aborted,true);
  const response = cameras=>({ok:true,json:async()=>({cameras})});
  const row = {camera_id:'a',lat:0,lon:0,stream_url:'/test',featured:false};
  requests[1].resolve(response([row]));
  const rows = await fresh;
  requests[0].resolve(response([]));
  assert.equal(await old,undefined);
  assert.equal(selectedCamera(rows,'a').camera_id,'a');
  assert.equal(selectedCamera(rows,'removed'),null);
  const bad = catalogReader(async()=>({ok:false}));
  await assert.rejects(bad('/catalog',false));
  const offline = catalogReader(async()=>{throw new Error('offline');});
  await assert.rejects(offline('/catalog',true), /offline/);
  const pending = read('/catalog',true);
  read.cancel();
  requests[2].resolve(response([row]));
  assert.equal(await pending,undefined);
});

test('camera totals and all five camera badges reflect catalog state', () => {
  const { cameraSummary, cameraLabel } = load('cameras');
  const rows = [{featured:true},{featured:false},{featured:false}];
  assert.doesNotMatch(source('components/TransitShell.tsx') + source('lib/cameras.ts'), /non-unggulan/i);
  assert.equal(cameraSummary(rows,true),'3 kamera');
  assert.equal(cameraSummary(rows.slice(0,1),false),'1 kamera unggulan');
  for (const [status,label] of Object.entries({online:'Online',starting:'Menyalakan',standby:'Standby',offline:'Offline',degraded:'Degraded'}))
    assert.equal(cameraLabel({featured:false,status:status==='starting'?'standby':status,stream_state:status}),label);
});

const source = path => readFileSync(__dirname + '/../src/' + path, 'utf8');

test('brand images are bounded and referenced by the header and site metadata', () => {
  for (const [file, width, limit] of [['favicon-32.png',32,6000],['favicon-192.png',192,150000],['jdt-mark.png',128,40000],['apple-touch-icon.png',180,75000],['og-jdtrack.png',600,600000]]) {
    const png = readFileSync(__dirname + '/../public/brand/' + file);
    assert.equal(png.readUInt32BE(16),width);
    assert.equal(png.readUInt32BE(20),width);
    assert.ok(png.length < limit);
    assert.ok(source(width===128?'components/TransitShell.tsx':'app/layout.tsx').includes('/brand/'+file));
  }
  assert.ok(source('app/layout.tsx').includes('https://jdtrack.web.id'));
  assert.ok(!require('node:fs').existsSync(__dirname + '/../src/app/icon.svg'));
  assert.equal(require('node:crypto').createHash('sha256').update(readFileSync(__dirname + '/../src/app/favicon.ico')).digest('hex'),
    '071624b4fbe293a0bf50afcee0c214d8900debff9799ee68b5236d617b5f1895');
  assert.equal(require('node:crypto').createHash('sha256').update(readFileSync(__dirname + '/../public/brand/favicon-32.png')).digest('hex'),
    'bc5f345e93caef5b543a7092e39b370bd6485d6323f87ac2f2d31ee6f60b957c');
  assert.equal(require('node:crypto').createHash('sha256').update(readFileSync(__dirname + '/../public/brand/favicon-192.png')).digest('hex'),
    'd370777c83463fb76a38d72e9d138c9b68891263cfc13c119df6a128122779de');
  const ico = readFileSync(__dirname + '/../src/app/favicon.ico');
  assert.equal(ico.readUInt16LE(4),3);
  for (const [i,size] of [16,32,48].entries()) {
    const start = ico.readUInt32LE(18+i*16);
    assert.equal(ico.toString('ascii',start+1,start+4),'PNG');
    assert.equal(ico.readUInt32BE(start+16),size);
    assert.equal(ico.readUInt32BE(start+20),size);
  }
});

test('both themes keep AA contrast for signal text, motion controls and readable popups', () => {
  const css = source('app/globals.css');
  assert.doesNotMatch(css,/backdrop-filter\s*:[^;]*blur/);
  for (const rule of ['tabular-nums','prefers-reduced-motion','.maplibregl-popup-tip',
    '.maplibregl-popup-close-button','.maplibregl-popup-content','var(--surface)']) assert.ok(css.includes(rule),rule);
  for (const theme of [':root','.dark']) {
    const block = css.split(theme+' {')[1].split('}')[0];
    const lum = key => {
      const rgb = block.split('--'+key+': ')[1].split(';')[0].split(' ').map(n=>Number(n)/255);
      return rgb.reduce((sum,v,i)=>sum+[.2126,.7152,.0722][i]*(v<=.04045?v/12.92:((v+.055)/1.055)**2.4),0);
    };
    for (const bg of ['surface','surface-container','primary','primary-container','secondary-container','warning-container']) {
      for (const fg of bg.startsWith('surface')?['on-surface','on-surface-variant','primary','secondary','warning','error','crowd']:['on-'+bg]) {
        const [a,b] = [lum(fg),lum(bg)].sort((x,y)=>y-x);
        assert.ok((a+.05)/(b+.05)>=4.5,theme+' '+fg+' on '+bg);
      }
    }
  }
});

test('voice aliases retain internal presets without drawer shortcuts', () => {
  const { modeLabels, preset } = load('hazards');
  const { parseVoice } = load('voice');
  for (const [key,label,alias] of [['Normal','Normal','mode normal'],['FLIR','Suhu','mode suhu'],
    ['NVG','Cuaca & Angin','mode cuaca'],['CRT','Gempa','mode gempa']]) {
    assert.equal(modeLabels[key],label);
    for (const phrase of [alias,key.toLowerCase()]) {
      const command = parseVoice(phrase);
      assert.deepEqual(command,{type:'mode',value:key});
      assert.deepEqual(preset(command.value),preset(key));
    }
  }
});

test('rail filters distinguish LRT Jabodebek from LRT Jakarta by route namespace', () => {
  const { adaptCore } = load('staticAdapter');
  const routes = [{route_id:'LRT:BK',operator_code:'LRTJ'},
    {route_id:'LRTJ:PG',operator_code:'LRTJKT',mode:'LRT'}];
  assert.deepEqual(adaptCore({routes}).routes.map(r=>r.mode),['LRT','LRTJ']);
});

test('custom basemaps retain an explicit OSM credit even without source metadata', () => {
  assert.match(source('components/TransitMap.tsx'),/customAttribution:.*© OpenStreetMap contributors/);
});

test('only trains have collision-aware labels', () => {
  const map = source('components/TransitMap.tsx');
  assert.match(map, /id: 'trains-label'[\s\S]*minzoom: 11.2/);
  const { trainLabel } = load('network');
  assert.equal(trainLabel(' 5222 ', 'B'), '5222');
  assert.equal(trainLabel(' ', 'BK'), 'BK');
  assert.equal(trainLabel(null, 'S'), 'S');
  assert.equal(trainLabel(null), '');
  assert.doesNotMatch(map, /type: 'symbol',\s*source: 'vehicles-src'/);
});

test('motion follows bends, limits stalls and rejects backward jitter', () => {
  const { trainSegment, createAnimatedEntry, advanceVehicle, frameSeconds, turn } = load('polylineAnim');
  const pts = [[0,0,0],[1,0,100],[1,1,200]].map(([lon,lat,cum_dist_m])=>({lon,lat,cum_dist_m}));
  assert.deepEqual(trainSegment(150,pts,100,15),[[0.5,0],[1,0],[1,0.5]]);
  assert.ok(trainSegment(20,pts,100,15)[0][0] > trainSegment(0,pts,100,15)[0][0]);
  assert.equal(turn(350,10,0.5),0);
  assert.equal(frameSeconds(900),0.05);
  const patterns = new Map([['p',pts]]);
  const v = {pattern_id:'p',dist_m:99,speed_mps:20,bearing:350};
  const a = createAnimatedEntry(v,patterns,0);
  for(let ms=10;ms<=100;ms+=10) advanceVehicle(a,pts,ms,false);
  assert.equal(a.lon,1);
  assert.ok(Math.abs(a.lat-0.01)<1e-8);
  const before = a.distance;
  const b = createAnimatedEntry({...v,dist_m:90},patterns,100,a);
  advanceVehicle(b,pts,116,false);
  assert.ok(b.distance >= before && b.distance < before+1);
});

test('traffic expressions suppress green before z12 and preserve slowdowns', () => {
  const {trafficOpacity} = load('network');
  const expr = createPropertyExpression(trafficOpacity, latest.paint_line['line-opacity']);
  assert.equal(expr.result,'success');
  const at = (zoom,ratio)=>expr.value.evaluate({zoom},{properties:{congestion_ratio:ratio}});
  assert.equal(at(11.99,.75),0);
  assert.ok(at(16,1)<=.14 && at(12,.75)>0);
  assert.ok(at(11,.45)>0 && at(11,.44)>0);
  const map = source('components/TransitMap.tsx');
  assert.ok(map.indexOf("id: 'traffic-corridors-line'") < map.indexOf("'routes-rail-casing'"));
});

test('wakes follow rail bends and bus samples expire on jumps', () => {
  const { railWake, sampleBus } = load('polylineAnim');
  const pts = [[0,0,0],[1,0,100],[1,1,200]].map(([lon,lat,cum_dist_m])=>({lon,lat,cum_dist_m}));
  const parts = railWake(120,pts,30);
  assert.equal(parts.length,3);
  assert.deepEqual(parts[0][1],[1,0]);
  const history = [];
  for(let i=0;i<10;i++) sampleBus(history,[i/10000,0]);
  assert.equal(history.length,6);
  assert.equal(history[0][0],.0004);
  sampleBus(history,[1,0]);
  assert.deepEqual(history,[[1,0]]);
});

test('temperature weights clamp and missing readings contribute nothing', () => {
  const { heatWeight } = load('flow');
  assert.deepEqual([null,undefined,NaN,20,22,29,36,40].map(heatWeight),[0,0,0,0,0,.5,1,1]);
});

test('wind interpolates downwind vectors with exact matches and calm air', () => {
  const { vector, interpolateWind } = load('flow');
  const west = vector(12,'W'), north = vector(8,'N');
  assert.ok(Math.abs(west.x-12)<1e-8 && Math.abs(north.y-8)<1e-8);
  assert.equal(vector(null,'E'),null);
  assert.deepEqual(vector(0,null),{x:0,y:0});
  const sites = [{x:0,y:0,v:west},{x:2,y:0,v:north}];
  assert.deepEqual(interpolateWind(sites,0,0),west);
  assert.ok(Math.abs(interpolateWind(sites,1,0).x-6)<1e-8);
});

test('header keeps a single compact theme control and narrow tools trigger', () => {
  const component = name => readFileSync(__dirname + '/../src/components/' + name + '.tsx', 'utf8');
  const bar = component('TransitShell').split('<header className="app-bar">')[1].split('</header>')[0];
  assert.doesNotMatch(bar, /cyclePreference|fleetBadges/);
  assert.match(component('MapTools'), /Kontrol/);
});

test('journey orders stops, distinguishes dwell from travel and handles missing data', () => {
  const { journey } = load('journey');
  const names = new Map(['A','B','C'].map(name => ['id'+name,{name}]));
  const stops = ['A','B','C'].map((stop_id,i) => ({stop_id:"id"+stop_id,stop_seq:i,stop_dist_m:i*100})).reverse();
  const at = (dist_m, extra={}) => journey({source:'live_gps',dist_m,...extra}, {stops}, names, true);
  const mid = at(150);
  assert.deepEqual([mid.origin,mid.destination,mid.previous,mid.current,mid.next,mid.noun],
    ['A','C','B',undefined,'C','Stasiun']);
  const dwell = at(100,{status:'STOPPED_AT',prev_stop_name:'B'});
  assert.deepEqual([dwell.previous,dwell.current,dwell.next],['A','B','C']);
  assert.equal(at(0).previous,undefined);
  assert.equal(at(200).next,undefined);
  assert.equal(at(undefined).next,undefined);
  const bus = journey({headsign:'D',next_stop_name:'E',eta_next_stop_sec:null,next_arrival_sec:null},undefined,names,false);
  assert.deepEqual([bus.noun,bus.origin,bus.destination,bus.next,bus.eta,bus.arrival],
    ['Halte',undefined,'D','E',undefined,undefined]);
  assert.equal(at(100,{eta_next_stop_sec:0}).eta,0);
});

test('camera icons keep five distinct states and fail closed to degraded', () => {
  const { cameraIcon } = load('cameraIcon');
  const states = ['online','offline','standby','starting','degraded'];
  const ids = states.map(status => cameraIcon(status === 'starting' ? 'online' : status,
    status === 'starting' ? 'starting' : undefined));
  assert.deepEqual(ids,states.map(state => 'camera-' + state));
  assert.equal(cameraIcon('offline','starting'),'camera-starting');
  assert.equal(cameraIcon('unknown','live'),'camera-degraded');
});

test('rail paint stays neutral across routes and reveals ties only at detail zoom', () => {
  const { railPaint } = load('network');
  for (const dark of [true,false]) {
    const { casing, core, ties } = railPaint(dark);
    assert.equal(core['line-color'], dark ? '#94A3B8' : '#334155');
    assert.equal(ties['line-color'], casing['line-color']);
    for (const paint of [casing,core,ties]) {
      const { validateStyleMin } = require('@maplibre/maplibre-gl-style-spec');
      const errors = validateStyleMin({
        version: 8,
        sources: { rail: { type: 'geojson', data: { type: 'FeatureCollection', features: [] } } },
        layers: [{ id: 'track', type: 'line', source: 'rail', paint }],
      });
      assert.deepEqual(errors.map(e => e.message), []);
    }
    const opacity = createPropertyExpression(ties['line-opacity'], latest.paint_line['line-opacity']).value;
    assert.equal(opacity.evaluate({zoom:11}),0);
    assert.ok(opacity.evaluate({zoom:13.5}) > 0.6);
  }
});

test('one weather selector drives the HUD and wind without a preset', () => {
  const { weatherView, metrics, forecastText } = load('hazards');
  for (const metric of ['wind','combined']) {
    assert.equal(weatherView(metric,true).flow,true);
    assert.equal(weatherView(metric,true).heading,metrics[metric]);
    assert.equal(weatherView(metric,false).heading,'');
  }
  assert.equal(weatherView('off',false).heading,'');
  assert.equal(weatherView('off',true).heading,'');
  assert.equal(weatherView('condition',true).flow,false);
  assert.equal(metrics.combined,'Kondisi + Angin');
  assert.match(forecastText({code:'test', village:null, city:null}), /^test/);
  const tools = source('components/MapTools.tsx');
  assert.doesNotMatch(tools,/Mode situasi|Lapisan & Cuaca|Cuaca Jabodetabek/);
  assert.doesNotMatch(tools, /<select[^>]*value=\{metric\}/);
  assert.match(tools, /<WeatherMenu metric=\{metric\} chooseMetric=\{chooseMetric\}/);
  for (const label of ['aria-label="Lapisan"', 'Animasi cuaca', 'Matikan lapisan aktif', 'Peringatan & Bencana'])
    assert.ok(tools.includes(label),label);
});

test('rain follows qualitative descriptions, never standalone thunder or missing values', () => {
  const { classifyRain } = load('weatherVisual');
  for (const [level,weight,conditions] of [
    ['none',0,['Cerah','Berawan','',null,undefined,'unknown','Petir']],
    ['light',.35,['Hujan Ringan','GERIMIS']],
    ['moderate',.65,['Hujan Sedang','Hujan']],
    ['heavy',.9,['Hujan Lebat','hujan sangat lebat','Hujan Ekstrem']],
    ['thunder',1,['Hujan Petir','hujan disertai petir','Badai Petir']],
  ]) for (const condition of conditions) {
    const rain = classifyRain(condition);
    assert.equal(rain.level,level);
    assert.equal(rain.weight,weight);
    assert.equal(rain.isRain,weight > 0);
    assert.equal(rain.hasThunder,level === 'thunder' || condition === 'Petir');
  }
});

test('rain remains localized, bounded and static on pause or reduced motion', () => {
  const { dropCount, rainRadius, slant, motionAllowed } = load('weatherVisual');
  assert.equal(dropCount(360,0,1),0);
  assert.equal(dropCount(480,1,1),72);
  assert.equal(dropCount(1280,1,1),150);
  assert.ok(dropCount(1280,9,1)*9 <= 150);
  assert.ok(dropCount(360,1,.35) < dropCount(360,1,.9));
  assert.equal(rainRadius(0),rainRadius(8));
  assert.ok(rainRadius(9)<rainRadius(12));
  assert.equal(rainRadius(15),rainRadius(22));
  assert.equal(slant(null),0);
  assert.equal(slant({x:0,y:0}),0);
  assert.ok(slant({x:-10,y:0})<0);
  for (const playing of [true,false]) for (const reduced of [true,false])
    assert.equal(motionAllowed(playing,reduced),playing && !reduced);
});

test('rain tint compiles in both palettes below traffic', () => {
  const { rainLayer } = load('weatherVisual');
  for (const dark of [true,false]) {
    const layer = rainLayer(dark);
    assert.equal(layer.id,'jd-weather-rain-tint');
    assert.equal(layer.type,'heatmap');
    assert.ok(layer.paint['heatmap-opacity'] >= .22 && layer.paint['heatmap-opacity'] <= .36);
    for (const [key,value] of Object.entries(layer.paint)) {
      const result = createPropertyExpression(value,latest.paint_heatmap[key]);
      assert.equal(result.result,'success',key + JSON.stringify(result.result === 'error' && result.value));
    }
  }
  assert.match(source('hooks/useForecastLayer.ts'),/map.addLayer\(rainLayer\(dark\), map.getLayer\('jd-bmkg-cap-fill'\) \? 'jd-bmkg-cap-fill' : 'traffic-corridors-line'\)/);
});

test('BMKG menu offers six direct radios with roving focus and two-column navigation', () => {
  const { outputText } = ts.transpileModule(source('components/MapTools.tsx'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, jsx: ts.JsxEmit.ReactJSX },
  });
  const out = {};
  new Function('exports','require',outputText)(out, path =>
    path === 'react/jsx-runtime' ? require(path) : path === '@/lib/hazards' ? load('hazards') : {});
  const values = ['off','temperature','humidity','wind','condition','combined'];
  const labels = ['Mati','Suhu (°C)','Kelembapan (%)','Angin','Kondisi / Hujan','Kondisi + Angin'];
  let selected, focused;
  const children = values.map((_,i) => ({ focus: () => { focused = i; } }));
  for (const [i, metric] of values.entries()) {
    const group = out.WeatherMenu({ metric, chooseMetric: value => { selected = value; } });
    assert.equal(group.props.role,'radiogroup');
    assert.equal(group.props['aria-label'],'Cuaca BMKG');
    const buttons = group.props.children;
    assert.deepEqual(buttons.map(b => b.props.children), labels);
    buttons.forEach(({type,props},j) => {
      assert.equal(type,'button');
      assert.equal(props.type,'button');
      assert.equal(props.role,'radio');
      assert.equal(props['aria-checked'],i === j);
      assert.equal(props.tabIndex,i === j ? 0 : -1);
      props.onClick();
      assert.equal(selected,values[j]);
    });
    for (const [key,index] of Object.entries({
      ArrowLeft:(i+5)%6, ArrowRight:(i+1)%6, ArrowUp:(i+4)%6, ArrowDown:(i+2)%6, Home:0, End:5,
    })) {
      let prevented = false;
      selected = focused = undefined;
      buttons[i].props.onKeyDown({key, currentTarget:{parentElement:{children}}, preventDefault(){ prevented=true; }});
      assert.ok(prevented);
      assert.equal(focused,index);
      assert.equal(selected,values[index]);
    }
    buttons[i].props.onKeyDown({key:'Tab', preventDefault: () => assert.fail('Tab must leave the group')});
  }
});


test('telemetry separates observations from unverified schedule payloads', () => {
  const { telemetry, journey } = load('journey');
  for (const source of ['live_gps','crowd','schedule_sim','schedule_traffic_sim']) {
    const v = {source,train_number:'NMO-01',eta_next_stop_sec:90,next_arrival_sec:300,eta_sec:90,scheduled_time:'05:00'};
    const trust = telemetry(v);
    assert.equal(trust.isSimulated, source.startsWith('schedule_'));
    assert.equal(trust.scheduleVerified, false);
    assert.equal(trust.trainNumber, source === 'live_gps' ? 'NMO-01' : undefined);
    const trip = journey(v,undefined,new Map(),true);
    assert.equal(trip.eta, source === 'live_gps' ? 90 : undefined);
    assert.equal(trip.arrival, source === 'live_gps' ? 300 : undefined);
    if (trust.isSimulated) assert.match(trust.notice,/Jam tiba dan ETA disembunyikan/);
    if (source === 'crowd') assert.equal(trust.label,'Laporan pengguna');
  }
});


test('official schedules unlock within their inclusive WIB date window', () => {
  const { telemetry, isScheduleCurrentlyEffective } = load('journey');
  const v = { source:'schedule_sim', train_number:'1204', schedule_provenance:'verified_official',
    schedule_effective_from:'2025-12-13', schedule_source_label:'GAPEKA 2025' };
  assert.equal(telemetry(v,'2025-12-12').trainNumber, undefined);
  assert.equal(telemetry(v,'2025-12-13').trainNumber, '1204');
  assert.match(telemetry(v,'2027-01-01').label, /Estimasi posisi dari jadwal resmi · GAPEKA 2025/);
  for (const end of ['2025-12-30','2025-02-30','']) {
    const expired = {...v, schedule_effective_until:end};
    assert.equal(isScheduleCurrentlyEffective(expired,'2026-01-01'), false);
    assert.equal(telemetry(expired,'2026-01-01').trainNumber, undefined);
  }
  for (const kind of ['synthetic_estimate','gtfs_unverified','headway_only','bogus']) {
    assert.equal(telemetry({...v, schedule_provenance:kind}).trainNumber, undefined);
  }
  assert.match(telemetry({source:'schedule_sim',route_id:'TJ:1'}).notice,/PT Transportasi Jakarta \(CC BY 4\.0\)/);
  assert.equal(telemetry({...v,source:'crowd'}).trainNumber, undefined);
});

test('estimated vehicles appear by default and hidden selections still clear', () => {
  const { DEFAULT_SHOW_ESTIMATED, visibleVehicle, visibleSelection } = load('journey');
  assert.equal(DEFAULT_SHOW_ESTIMATED,true);
  const vehicles = ['live_gps','crowd','schedule_sim','schedule_traffic_sim'].map(source => ({source}));
  assert.deepEqual(vehicles.filter(v => visibleVehicle(v,false)), vehicles.slice(0,2));
  for (const v of vehicles) {
    assert.equal(visibleSelection(v,false), v.source.startsWith('schedule_') ? null : v);
    assert.equal(visibleSelection(v,true),v);
  }
  const shell = readFileSync(__dirname + '/../src/components/TransitShell.tsx','utf8');
  assert.match(shell,/const kciPreview = process\.env\.NEXT_PUBLIC_KCI_PREVIEW === '1'/);
  assert.match(shell,/useState<boolean>\(DEFAULT_SHOW_ESTIMATED\)/);
  assert.doesNotMatch(shell,/Aktifkan Simulasi armada/);
  const header = shell.split('<header className="app-bar">')[1].split('</header>')[0];
  assert.doesNotMatch(header,/Simulasi/);
  assert.match(header,/liveCount \+ estimatedCount/);
  assert.match(shell,/Armada estimasi',showEstimated,setShowEstimated/);
  assert.match(shell,/visibleSelection\(selectedVehicleFallback, showEstimated\)/);
});

test('BMKG warning popup preserves raw labels and escapes every upstream string', () => {
  const { warningHTML, warningStatus, warningBounds, warningLayers } = load('bmkgWarnings');
  const raw = {headline:'Hujan Lebat disertai Petir di Jakarta',severity:'Moderate',areas:['Jakarta'],
    description:'CIGOMBONG <img src=x onerror=alert(1)>',effective:'2026-12-30T08:40:00Z',expires:'2026-12-30T10:00:00Z'};
  const html = warningHTML(raw);
  assert.match(html,/di Jakarta/); assert.doesNotMatch(html,/DKI Jakarta|Severe|<img/);
  assert.match(html,/&lt;img/); assert.match(html,/Moderate/); assert.match(html,/15:40.*17:00.*WIB/);
  assert.match(html,/Sumber: BMKG/);
  assert.match(warningStatus({status:'ok',items:[],features:[]}),/Tidak ada peringatan dini aktif untuk Jabodetabek/);
  assert.match(warningStatus({status:'unavailable',items:[],features:[]}),/Gagal/);
  assert.match(warningStatus({status:'ok',items:[raw],features:[],stale:true,partial:true}),/terakhir.*sebagian/i);
  assert.deepEqual(warningBounds([{geometry:{type:'Polygon',coordinates:[[[106,-7],[107,-7],[107,-6],[106,-7]]]}}]),[[106,-7],[107,-6]]);
  assert.equal(warningBounds([]),null);
  for (const dark of [false,true]) {
    const layers = warningLayers(dark);
    assert.deepEqual(layers.map(l=>l.id),['jd-bmkg-cap-fill','jd-bmkg-cap-line']);
    for (const layer of layers) for (const [key,expr] of Object.entries(layer.paint)) {
      if (!Array.isArray(expr)) continue;
      const compiled = createPropertyExpression(expr,latest['paint_' + layer.type][key]);
      assert.equal(compiled.result,'success');
      const colors = ['Extreme','Severe','Moderate','Minor','Unknown'].map(severity=>compiled.value.evaluate({zoom:12},{type:'Polygon',properties:{severity}}));
      if (key.endsWith('color')) assert.equal(new Set(colors.map(c=>JSON.stringify(c))).size,5);
    }
  }
});

test('warning polling pauses hidden tabs, prevents overlap, resumes and aborts on cleanup', async () => {
  const { pollWarnings, WARNING_POLL_MS, activeWarnings, warningTime, warningPadding } = load('bmkgWarnings');
  let clock=0, callback, event, signal, finish, calls=0;
  const visibility={hidden:false,addEventListener:(name,fn)=>event=fn,removeEventListener:()=>event=null};
  const timers={setTimeout:(fn,delay)=>{callback=fn;return 1;},clearTimeout:()=>{callback=null;}};
  const stop=pollWarnings(s=>{calls++;signal=s;return new Promise(r=>finish=r);},visibility,timers,()=>clock);
  callback(); assert.equal(calls,1);
  visibility.hidden=true;event();assert.equal(signal.aborted,true);
  visibility.hidden=false;clock=WARNING_POLL_MS+1;event();assert.equal(callback,null);
  finish();await new Promise(r=>setImmediate(r));callback();assert.equal(calls,2);
  stop();assert.equal(signal.aborted,true);assert.equal(event,null);finish();
  assert.equal(warningTime('2026-12-30T08:40:00Z'),'15:40 WIB');
  assert.equal(warningPadding(360,740).bottom,355);
  assert.equal(warningPadding(1440,900).left,440);
  const item={effective:'2026-12-30T08:00:00Z',expires:'2026-12-30T09:00:00Z'};
  const data={status:'ok',fetched_at:'original',stale:true,partial:true,items:[item],features:[]};
  assert.equal(activeWarnings(data,Date.parse(item.expires)).items.length,0);
  assert.equal(activeWarnings(data,Date.parse(item.expires)).fetched_at,'original');
});

test('warning overlays stay above weather wash and below traffic with safe popup wiring', () => {
  const map=readFileSync(__dirname+'/../src/components/TransitMap.tsx','utf8');
  const forecast=readFileSync(__dirname+'/../src/hooks/useForecastLayer.ts','utf8');
  assert.match(map,/warningLayers/); assert.match(map,/warningHTML/);
  assert.match(map,/traffic-corridors-line/);
  assert.match(forecast,/jd-bmkg-cap-fill/);
});

test('Open-KRL panel keeps source and service limitations visible', () => {
  const panel=readFileSync(__dirname+'/../src/components/OpenKrlSchedule.tsx','utf8');
  assert.match(panel,/CC-BY 4\.0/);
  assert.match(panel,/ODbL/);
  assert.match(panel,/tidak berafiliasi dengan KAI Commuter/i);
  assert.match(panel,/Tangkapan.*belum tersedia/);
  assert.doesNotMatch(panel,/dangerouslySetInnerHTML|backdrop-filter/);
});

test('dated KCI snapshot reveals only the captured train number, never verified ETA', () => {
  const { telemetry, isScheduleCurrentlyEffective } = load('journey');
  const v = {source:'schedule_sim',route_id:'KRL:BOGOR',vehicle_id:'2026-12-31:kci:2026-12-31:123',
    schedule_provenance:'kci_snapshot_unverified',schedule_effective_from:'2026-12-31',
    schedule_effective_until:'2026-12-31',train_number:'123'};
  const state = telemetry(v);
  assert.equal(state.trainNumber,'123');
  assert.equal(state.scheduleVerified,false);
  assert.equal(isScheduleCurrentlyEffective(v,'2026-12-31'),false);
  assert.match(state.notice,/belum terverifikasi/);
  assert.equal(telemetry({...v,vehicle_id:'2027-01-07:kci:2026-12-31:123'}).trainNumber,undefined);
  assert.equal(telemetry({...v,schedule_effective_until:'2027-01-07'}).trainNumber,undefined);
});

test('dated LRT snapshot shows operator trip detail without invented train ID or verified ETA', () => {
  const { telemetry, journey } = load('journey');
  const v = {source:'schedule_sim',route_id:'LRT:JAKARTA',vehicle_id:'2026-12-31:lrtj:2026-12-31:a',
    schedule_provenance:'lrtj_snapshot_unverified',schedule_effective_from:'2026-12-31',
    schedule_effective_until:'2026-12-31',train_number:'not-a-real-id',eta_next_stop_sec:60};
  const state = telemetry(v);
  assert.equal(state.lrtjSnapshot,true);
  assert.equal(state.kciSnapshot,false);
  assert.equal(state.scheduleVerified,false);
  assert.equal(state.trainNumber,undefined);
  assert.equal(journey(v,undefined,new Map(),true).eta,undefined);
  assert.equal(telemetry({...v,vehicle_id:'2027-01-01:lrtj:2026-12-31:a'}).lrtjSnapshot,false);
  assert.equal(telemetry({...v,vehicle_id:'2026-12-31:lrtj:2027-01-01:a'}).lrtjSnapshot,false);
  assert.equal(telemetry({...v,schedule_effective_until:'2027-01-01'}).lrtjSnapshot,false);
});

test('station CCTV links contain only the two captured public Manggarai viewers', () => {
  const { stationCameraViewers, filterStationCameraViewers } = load('stationCameras');
  assert.deepEqual(stationCameraViewers.map(c => c.id), ['Manggarai-302', 'Manggarai-802']);
  for (const c of stationCameraViewers) {
    const url = new URL(c.url);
    assert.equal(url.origin, 'https://cctv-stasiun.kemenhub.go.id');
    assert.equal(url.pathname, '/stream.html');
    assert.deepEqual([...url.searchParams], [['src', c.id]]);
  }
  assert.equal(filterStationCameraViewers('manggarai').length, 2);
  assert.equal(filterStationCameraViewers('DJKA').length, 2);
  assert.deepEqual(filterStationCameraViewers('802').map(c => c.id), ['Manggarai-802']);
  assert.equal(filterStationCameraViewers('bekasi').length, 0);
});
