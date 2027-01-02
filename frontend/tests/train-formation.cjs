const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const ts = require('typescript');

const { outputText } = ts.transpileModule(readFileSync(__dirname + '/../src/lib/polylineAnim.ts', 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
});
const lib = {};
new Function('exports', outputText)(lib);

const pts = [
  [106.8, -6.2, 0],
  [106.81, -6.2, 1000],
  [106.81, -6.21, 2000],
].map(([lon, lat, cum_dist_m]) => ({lon,lat,cum_dist_m}));

test('airport livery and extra near roof details do not imply a consist',()=>{
  const airport=lib.trainFormation(1300,pts,{route_id:'KRL:BASOETTA'},18);
  assert.equal(airport.style,'airport');
  assert.equal(airport.cars.length,0);
  assert.equal(lib.trainRoofDetails(pts,airport,18).filter(d=>d.kind==='vent').length,4);
});

test('unknown counts use one neutral train marker, never invented coaches', () => {
  const unknown = count => lib.trainFormation(1300, pts, {car_count: count, car_length_m: 20}, 15);
  assert.deepEqual(unknown(8), unknown(12));
  assert.deepEqual(unknown(10), lib.trainFormation(1300, pts, {car_count: 10, car_count_verified: false}, 15));
  assert.equal(unknown(10).cars.length, 0);
  assert.ok(unknown(10).coordinates.length >= 2);
});

test('explicitly verified 8, 10, 12-car formations show exact separated coaches at close zoom', () => {
  let previousLength = 0;
  for (const n of [8, 10, 12]) {
    const visual = lib.trainFormation(1300, pts, {car_count: n, car_count_verified: true, car_length_m: 20}, 15);
    assert.equal(visual.cars.length, n);
    assert.ok(visual.front - visual.rear > previousLength);
    previousLength = visual.front - visual.rear;
    for (let i=0; i<n; i++) {
      assert.ok(visual.cars[i].length >= 2);
      if (i>0) assert.notDeepEqual(visual.cars[i-1].at(-1),visual.cars[i][0]);
    }
  }
});

test('low zoom keeps a compact silhouette, and invalid counts are neutral', () => {
  const form = count => lib.trainFormation(1300, pts, {car_count: count, car_count_verified: true}, 11);
  assert.equal(form(8).cars.length, 0);
  assert.ok(form(12).front-form(12).rear > form(8).front-form(8).rear);
  assert.deepEqual(form(0), lib.trainFormation(1300, pts, {}, 11));
  assert.deepEqual(form(99), lib.trainFormation(1300, pts, {}, 11));
  assert.deepEqual(form(8.5), lib.trainFormation(1300, pts, {}, 11));
});


test('unverified train silhouettes get longer and stay unsegmented as map zoom increases', () => {
  const longTrack = [{lon:106.8,lat:-6.2,cum_dist_m:0},{lon:106.9,lat:-6.2,cum_dist_m:10000},{lon:107,lat:-6.2,cum_dist_m:20000}];
  const formation = {car_count:10,car_count_verified:false,car_length_m:20};
  const visualAt = zoom => {
    const v = lib.trainFormation(13000,longTrack,formation,zoom);
    assert.equal(v.cars.length,0);
    return (v.front - v.rear) / (77_800 / 2 ** zoom);
  };
  assert.ok(visualAt(11) >= 28 - 1e-6);
  assert.ok(visualAt(15) >= 50);
  assert.ok(visualAt(18) >= 130);
  assert.ok(visualAt(19) <= 180 + 1e-6);
});


test('illustrative train roof preserves unknown consist and keeps details zoom-aware', () => {
  const unknown = lib.trainFormation(1300, pts, {car_count: 10, car_count_verified: false}, 15);
  assert.equal(unknown.cars.length, 0);
  const details = lib.trainRoofDetails(pts, unknown, 15);
  assert.deepEqual(details.map(d=>d.kind), ['windscreen','vent','vent']);
  assert.ok(details.every(d=>d.coordinates.length >= 2));
  const wide = lib.trainFormation(1300, pts, {}, 11);
  assert.deepEqual(lib.trainRoofDetails(pts, wide, 11), []);
});

test('verified coach roof has one windscreen with vents contained along the formation', () => {
  for (const n of [8,10,12]) {
    const visual = lib.trainFormation(1300, pts, {car_count: n, car_count_verified: true, car_length_m: 20}, 15);
    const details = lib.trainRoofDetails(pts, visual, 15);
    assert.equal(visual.cars.length,n);
    assert.equal(details.filter(d=>d.kind==='windscreen').length, 1);
    assert.equal(details.filter(d=>d.kind==='vent').length, n);
    for (const d of details) assert.ok(d.coordinates.length>=2);
  }
});

test('close map zoom reveals cab light without implying a carriage count', () => {
  const visual = lib.trainFormation(1300, pts, {}, 18);
  const details = lib.trainRoofDetails(pts, visual, 18);
  assert.equal(visual.cars.length, 0);
  assert.equal(details.filter(d=>d.kind==='headlight').length,1);
  assert.equal(details.filter(d=>d.kind==='windscreen').length,1);
});


test('LRT Jakarta uses a shorter standard two-car LRV visual, not verified trip metadata', () => {
  const lrt = {route_id:'LRTJ:S',car_count:10,car_count_verified:false,car_length_m:20};
  const commuter = {route_id:'KRL:BOGOR',car_count:10,car_count_verified:false};
  for (const z of [12,15,18,19]) {
    const a = lib.trainFormation(1300,pts,lrt,z);
    const b = lib.trainFormation(1300,pts,commuter,z);
    assert.equal(a.style,'lrtj');
    assert.equal(a.cars.length,z>=13.5?2:0);
    assert.equal(b.cars.length,0);
    assert.ok(a.front-a.rear < b.front-b.rear);
    assert.deepEqual(a,lib.trainFormation(1300,pts,{route_id:'LRTJ:S'},z));
  }
  assert.equal(lrt.car_count_verified,false);
  assert.equal(lib.trainFormation(1300,pts,{...lrt,car_count:4,car_count_verified:true},18).cars.length,4);
});

test('MRT and LRT Jabodebek have medium symbolic silhouettes without invented counts', () => {
  const props = route_id=>lib.trainFormation(1300,pts,{route_id},18);
  const length = v=>v.front-v.rear;
  assert.ok(length(props('KRL:BOGOR'))>length(props('MRT:NS')));
  assert.ok(length(props('MRT:NS'))>length(props('LRT:CB')));
  assert.ok(length(props('LRT:CB'))>length(props('LRTJ:S')));
  assert.equal(props('MRT:NS').cars.length,0);
  assert.equal(props('LRT:CB').cars.length,0);
});

test('mode-specific train style expressions are valid MapLibre paint', () => {
  const { createPropertyExpression, latest } = require('@maplibre/maplibre-gl-style-spec');
  for (const key of ['line-width','line-offset']) {
    const expression = ['interpolate',['linear'],['zoom'],13,lib.trainWidth(5),19,lib.trainWidth(10)];
    const parsed=createPropertyExpression(expression,latest.paint_line[key]);
    assert.equal(parsed.result,'success',JSON.stringify(parsed.value));
    const evaluate=train_style=>parsed.value.evaluate({zoom:19},{type:'LineString',properties:{train_style}});
    assert.equal(evaluate('lrtj'),8);
    assert.equal(evaluate('commuter'),10);
  }
  assert.equal(createPropertyExpression(lib.trainRoof,latest.paint_line['line-color']).result,'success');
});

test('same textured geometry survives far zoom, bends and verified counts',()=>{
  for(const zoom of [8,11,13,15,16,17,18.5,19]){
    const shape=lib.trainDrawing(1000,pts,{route_id:'KRL:BOGOR'},zoom);
    assert.equal(shape.cars.length,0);
    assert.deepEqual(shape.details.map(d=>d.kind),['windscreen','headlight','vent','vent','vent','vent']);
    assert.ok(shape.details.every(d=>d.coordinates.every(p=>p.every(Number.isFinite))));
    assert.ok((shape.front-shape.rear)/(77800/2**zoom)>12);
    if(zoom<=16) assert.equal(shape.coordinates.length,2);
    const verified=lib.trainDrawing(1300,pts,{car_count:8,car_count_verified:true},zoom);
    assert.equal(verified.cars.length,8);
  }
});

test('projected train dimensions grow smoothly across fractional camera zoom',()=>{
  const {createPropertyExpression,latest}=require('@maplibre/maplibre-gl-style-spec');
  const width=createPropertyExpression(lib.railSize(20.4,30),latest.paint_line['line-width']);
  assert.equal(width.result,'success');
  const track=[{lon:106,lat:-6,cum_dist_m:0},{lon:107,lat:-6,cum_dist_m:110000}];
  let last=0,priorWidth=0;
  for(let i=160;i<=380;i++){
    const zoom=i/20;
    const train=lib.trainDrawing(55000,track,{},zoom);
    const px=(train.front-train.rear)/(77800/2**zoom);
    const w=width.value.evaluate({zoom},{type:'LineString',properties:{train_style:'commuter'}});
    assert.ok(px>last && w>priorWidth);
    if(last) assert.ok(px/last<1.03 && w/priorWidth<1.03);
    if(zoom===10) assert.ok(px<25 && w<5);
    if(zoom===18.5) assert.ok(Math.abs(px-161)<.01 && Math.abs(w-28.4)<.01);
    last=px; priorWidth=w;
  }
});
