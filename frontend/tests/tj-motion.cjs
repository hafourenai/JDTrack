const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const ts = require('typescript');
function load(name) {
  const source = fs.readFileSync(path.join(__dirname,'../src/lib',name+'.ts'),'utf8');
  const out = {};
  new Function('exports','require',ts.transpileModule(source,{compilerOptions:{
    target:ts.ScriptTarget.ES2022, module:ts.ModuleKind.CommonJS
  }}).outputText)(out,id=>id.startsWith('./')?load(id.slice(2)):require(id));
  return out;
}
const {compileTJ,instances,visibleTJ,sampleTJ,TJ_CAP,TJ_LABEL}=load('tjMotion');
const view={west:106,east:108,north:-5,south:-7};
const band={start:'24:00:00',end:'24:02:00',seconds:60,days:1,since:'20270104',until:'20270104',exact:true};
const route_id='TJ:1',pattern_id='TJ:static:a';
const pattern={pattern_id,route_id,tj_offsets:[[0,0],[50,70],[120,120]],
  points:[0,1,2].map(i=>({lon:106.8+i*.004,lat:-6.2,cum_dist_m:i*450})),
  stops:[0,1,2].map(i=>({stop_id:String(i),stop_dist_m:i*450}))};
const make=(windows,p=pattern)=>compileTJ([{route_id,tj:{variants:[{pattern:pattern_id,windows}]}}],[p]);
const t=Date.parse('2027-01-05T00:00:00+07:00')/1000;
const at=(tracks,time)=>instances(tracks,time,view,null,'Semua');
test('WIB previous service day, exclusive end, dwell and motion',()=>{
  const tracks=make([band]);
  assert.equal(at(tracks,t-1).length,0);
  assert.equal(at(tracks,t+60).length,2);
  assert.equal(at(tracks,t+120).length,1);
  assert.equal(at(tracks,t+180).length,0);
  assert.equal(at(tracks,t+86400).length,0);
  assert.equal(at(make([{...band,days:2}]),t).length,0);
  const [bus]=at(tracks,t);
  assert.equal(sampleTJ(bus,t+25).distance,225);
  assert.equal(sampleTJ(bus,t+55).stopped,true);
  assert.equal(sampleTJ(bus,t+69).distance,450);
  assert.equal(sampleTJ(bus,t+120),null);
  assert.equal(visibleTJ([bus],t,{...view,east:105}).length,0);
});
test('approximate service stays stable, conflicting or missing data fails closed',()=>{
  const tracks=make([{...band,exact:false}]);
  assert.deepEqual(at(tracks,t+59),at(tracks,t+59.5));
  assert.equal(at(tracks,t+59).length,1);
  assert.equal(make([band,band]).length,0);
  assert.equal(make([band],{...pattern,tj_offsets:null}).length,0);
  assert.equal(make([band],{...pattern,points:[]}).length,0);
  assert.equal(TJ_LABEL,'Simulasi berdasarkan interval resmi TJ');
});
const dir=path.join(__dirname,'../../.tmp/tj-20270102/motion');
test('real bundle through frontend adapters and viewport cap',{skip:!fs.existsSync(dir)},()=>{
  const {adaptPatterns,adaptCore}=load('staticAdapter');
  const read=file=>JSON.parse(fs.readFileSync(path.join(dir,file),'utf8'));
  const files=read('manifest.json').files;
  const paths=adaptPatterns(read(files.patterns));
  const {routes}=adaptCore(read(files.core),paths);
  const tracks=compileTJ(routes,paths);
  console.log('tracks',tracks.length,'routes',new Set(tracks.map(x=>x.route.route_id)).size);
  assert.equal(tracks.length,681);
  assert.equal(tracks.flatMap(x=>x.bands).length,734);
  const now=t+12*3600;
  const buses=at(tracks,now);
  assert.equal(new Set(buses.map(b=>b.key)).size,buses.length);
  assert.equal(instances(tracks,now,view,null,'KRL').length,0);
  const one=instances(tracks,now,view,'TJ:1','TransJakarta');
  assert.ok(one.length && one.every(b=>b.track.route.route_id==='TJ:1'));
  const start=performance.now();
  for(let i=0;i<50;i++) assert.equal(visibleTJ(buses,now+i/10,view).length,TJ_CAP);
  console.log('instances',buses.length,'ms per sample',(performance.now()-start)/50);
});

test('bus livery and foreground meet WCAG text contrast',()=>{
  const {liveries,ink,badge}=load('vehicleArt');
  for(const bg of liveries){
    const [r,g,b]=bg.slice(1).match(/../g).map(h=>parseInt(h,16)/255)
      .map(v=>v<=0.04045?v/12.92:((v+.055)/1.055)**2.4);
    const L=.2126*r+.7152*g+.0722*b;
    assert.ok((ink(bg)==='#ffffff'?1.05/(L+.05):(L+.05)/.05)>=4.5);
  }
  for(const short_name of ['P11','B41','X']) {
    assert.equal(badge({tj:{},short_name,color:'ffdd22'}).color,'#000000');
  }
});

test('journey card preserves official intervals, model identity and stop order',()=>{
  const src=fs.readFileSync(path.join(__dirname,'../src/components/useTjMotion.ts'),'utf8');
  const doc={createElement:tag=>({tag,style:{setProperty(){}},children:[],dataset:{},
    append(child){this.children.push(child)},setAttribute(){}})};
  const out={};
  new Function('exports','require','document',ts.transpileModule(src,{compilerOptions:{
    target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS
  }}).outputText)(out,id=>id.startsWith('@/lib/')?load(id.split('/').at(-1)):{},doc);
  const [bus]=at(make([band]),t);
  bus.track.route.short_name='P11';
  bus.track.route.long_name='Lintasan uji';
  const names=new Map([['0','Awal'],['1','Tengah'],['2','Awal']]);
  const flatten=el=>[el.textContent,...el.children.flatMap(flatten)];
  for(const detail of [true,false]){
    const card=out.busCard({bus,pos:sampleTJ(bus,t+55)},names,detail);
    const words=flatten(card).join(' ');
    assert.match(words,/Interval resmi TJ/);
    assert.match(words,/ID model P11-/);
    assert.match(words,/Di Tengah/);
    assert.match(words,/Kembali ke Awal/);
    assert.match(words,/Prediksi tiba .* Awal 00:02 WIB/);
    assert.equal(words.includes('3 halte'),detail);
    assert.doesNotMatch(words,/Sim TJ|GPS|LIVE/);
  }
});

test('map hook emits moving simulation features and clears the layer',()=>{
  const source=fs.readFileSync(path.join(__dirname,'../src/components/useTjMotion.ts'),'utf8');
  const out={};
  let tick,cleanup,data,installed=false,now=t+10;
  const layers=[];
  const map={
    getSource:()=>installed?{loaded:()=>true,setData:v=>{data=v}}:undefined,
    hasImage:()=>true,project:()=>({x:120,y:40}),getZoom:()=>14,getContainer:()=>({addEventListener(){},removeEventListener(){}}),
    addSource:()=>{installed=true},addLayer:l=>layers.push(l),on:()=>{},off:()=>{},
    getBounds:()=>({getWest:()=>106,getEast:()=>108,getSouth:()=>-7,getNorth:()=>-5})
  };
  const react={useMemo:f=>f(),useEffect:f=>{cleanup=f()}};
  const browser={matchMedia:()=>({matches:false}),setInterval:f=>{tick=f},clearInterval:()=>{}};
  new Function('exports','require','window','document','Date',ts.transpileModule(source,{compilerOptions:{
    target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS
  }}).outputText)(out,id=>id==='react'?react:id==='maplibre-gl'?{}:load(id.split('/').at(-1)),browser,{hidden:false},{now:()=>now*1000});
  out.installTJ(map);
  const byId=id=>layers.find(l=>l.id===id);
  assert.equal(byId('tj-dot').maxzoom,byId('tj-motion').minzoom);
  assert.equal(byId('tj-hit').maxzoom,14);
  assert.deepEqual(byId('tj-dot').paint['circle-color'],['get','color']);
  const route={route_id,short_name:'1',tj:{variants:[{pattern:pattern_id,windows:[band]}]}};
  out.useTjMotion({current:map},[route],[pattern],[],null,'Semua',true,()=>{});
  tick();
  const first=data.features[0];
  assert.equal(first.properties.label,'1');
  assert.equal(first.properties.plate,'tj-code-1');
  assert.ok(Number.isFinite(first.properties.bearing));
  assert.match(first.properties.icon,/^local[0-9]+$/);
  assert.match(first.properties.color,/^#[0-9a-f]{6}$/i);
  now+=5;
  tick();
  assert.equal(first.properties.key,data.features[0].properties.key);
  assert.ok(first.geometry.coordinates[0]<data.features[0].geometry.coordinates[0]);
  cleanup();
  assert.equal(data.features.length,0);
});
