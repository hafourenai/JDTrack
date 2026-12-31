const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const ts = require('typescript');
const { outputText } = ts.transpileModule(readFileSync(__dirname + '/../src/lib/kciTimeline.ts', 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
});
const lib = {};
new Function('exports', outputText)(lib);

const itinerary = ['A','B','A','C'].map(stop_id => ({stop_id}));
const stops = itinerary.map((s,i) => ({...s,stop_seq:i,stop_dist_m:[0,100,250,500][i],dwell_sec:20}));

test('timeline follows along-track progress without guessing by repeated station names', () => {
  assert.deepEqual(lib.tripProgress(itinerary,{stops,distanceM:175,status:'IN_TRANSIT'}),{kind:'between',from:1,to:2,fraction:.5});
  assert.deepEqual(lib.tripProgress(itinerary,{stops,distanceM:250,status:'STOPPED_AT'}),{kind:'at-stop',index:2});
  assert.deepEqual(lib.tripProgress(itinerary,{stops,distanceM:500,status:'STOPPED_AT'}),{kind:'at-stop',index:3});
  assert.deepEqual(lib.tripProgress(itinerary,{stops,distanceM:0,status:'IN_TRANSIT'}),{kind:'between',from:0,to:1,fraction:0});
});

test('unknown and mismatched patterns never claim model progress', () => {
  for (const position of [undefined,{stops,distanceM:NaN},{stops,distanceM:600},
    {stops:stops.slice(1),distanceM:200},{stops:stops.map((s,i)=>({...s,stop_id:i===2?'X':s.stop_id})),distanceM:200}]) {
    assert.deepEqual(lib.tripProgress(itinerary,position),{kind:'unknown'});
  }
});

test('timeline source times remain unbroken, and reduced motion is honored', () => {
  const source = readFileSync(__dirname + '/../src/components/KciTripSchedule.tsx','utf8');
  assert.match(source,/tabular-nums whitespace-nowrap/);
  assert.match(source,/motion-reduce:transition-none/);
  assert.match(source,/KAI Commuter · \{data\.capture_date\}/);
  assert.match(source,/Jam tebal: jadwal resmi\. ~: perkiraan tiba\./);
  assert.match(source,/hari layanan belum dipastikan/);
  assert.doesNotMatch(source,/Posisi model berdasarkan jadwal|Snapshot KCI|TERLEWATI \(EST\.\)/);
  assert.match(source,/Lihat posisi/);
  const shell = readFileSync(__dirname + '/../src/components/TransitShell.tsx','utf8');
  assert.match(shell,/Perkiraan posisi · bukan GPS/);
  assert.match(shell,/Perkiraan kecepatan/);
  assert.doesNotMatch(shell,/Keyakinan model/);
});


test('every rail segment connects the center of consecutive station dots', () => {
  const source = readFileSync(__dirname + '/../src/components/KciTripSchedule.tsx','utf8');
  const lines = source.split(String.fromCharCode(10));
  assert.ok(lines.find(line => line.includes('data-timeline-rail') && line.includes('left-[15px] top-[21px] bottom-[-21px]')));
  assert.ok(lines.find(line => line.includes('data-timeline-stop') && line.includes('left-[15px] top-[21px]')));
  assert.ok(source.includes('i < data.stops.length - 1'));
});
