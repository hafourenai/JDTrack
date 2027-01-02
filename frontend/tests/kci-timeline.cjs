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


test('dated rail prediction uses the backend model for travel, dwell and midnight',()=>{
  const id='2027-01-02:gapeka:BOGOR:1302';
  const sample={vehicle_id:id,source:'schedule_sim',next_stop_name:'Cawang',updated_at:'2027-01-02T16:04:31.166+07:00',
    eta_next_stop_sec:149,next_arrival_sec:58020,delay_sec:0};
  const names=[{name:'Manggarai'},{name:'Cawang'}];
  const leg={kind:'between',from:0,to:1,fraction:.3};
  const at=(s,progress=leg,t=Date.parse(s.updated_at))=>lib.railPrediction(id,names,progress,s,t);
  assert.deepEqual(at(sample),{index:1,station:'Cawang',seconds:58020,remaining:149});
  assert.deepEqual(at(sample,{kind:'at-stop',index:0}),at(sample));
  assert.equal(at(sample,{kind:'at-stop',index:1}),null);
  assert.equal(at(sample,{kind:'unknown'}),null);
  assert.equal(at(sample,leg,Date.parse(sample.updated_at)+61000),null);
  assert.deepEqual(at({...sample,delay_sec:60,eta_next_stop_sec:209}),
    {index:1,station:'Cawang',seconds:58080,remaining:209});
  assert.equal(at({...sample,eta_next_stop_sec:0,updated_at:'2027-01-02T16:07:00+07:00'}),null);
  assert.equal(lib.timelineEta(at(sample),0,58020,0),null);
  assert.equal(lib.timelineEta(at(sample),1,null,0),58020);
  assert.equal(lib.timelineEta(at(sample),2,null,0),null);
  assert.equal(lib.timelineEta(at(sample),2,58320,15),58335);
  assert.equal(lib.timelineEta(at(sample),2,58010,0),null);
  const overnight={...sample,updated_at:'2027-01-02T23:59:30+07:00',next_arrival_sec:86430,delay_sec:10,eta_next_stop_sec:70};
  assert.deepEqual(at(overnight),{index:1,station:'Cawang',seconds:86440,remaining:70});
  for(const change of [{eta_next_stop_sec:null},{next_arrival_sec:null},{next_stop_name:'X'},
    {vehicle_id:'wrong'},{updated_at:'bad'},{source:'live_gps'},{delay_sec:150}])
    assert.equal(at({...sample,...change}),null);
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
  assert.match(source,/'KCI' : operator === 'gapeka' \? 'GAPEKA 2026' : 'LRT Jakarta'/);
  assert.match(source,/<details /);
  assert.match(source,/Data jadwal bersumber dari operator\./);
  assert.match(source,/data\.capture_date/);
  assert.match(source,/Jam tebal menunjukkan jadwal resmi\. Tiba menunjukkan prediksi model/);
  assert.match(source,/hari layanan belum dipastikan/);
  assert.doesNotMatch(source,/Posisi model berdasarkan jadwal|Snapshot KCI|TERLEWATI \(EST\.\)/);
  assert.match(source,/Lihat posisi/);
  const shell = readFileSync(__dirname + '/../src/components/TransitShell.tsx','utf8');
  assert.match(shell,/Estimasi posisi dari jadwal resmi/);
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

test('operator schedule parser keeps LRT source arrival and departure separate', () => {
  const { outputText } = ts.transpileModule(readFileSync(__dirname + '/../src/lib/railSchedule.ts', 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
  });
  const parser = {};
  new Function('exports',outputText)(parser);
  const raw={vehicle_id:'2026-12-31:lrtj:a',capture_date:'2026-12-31',source:'lrtj_snapshot',origin:'A',destination:'C',
    stops:[
      {stop_id:'A',name:'A',source_arrival_seconds:null,source_departure_seconds:7200},
      {stop_id:'B',name:'B',source_arrival_seconds:7300,source_departure_seconds:7320},
      {stop_id:'C',name:'C',source_arrival_seconds:7400,source_departure_seconds:null},
    ]};
  const parsed=parser.parseRailItinerary(raw,'lrtj');
  assert.deepEqual(parsed.stops.map(s=>[s.primary_seconds,s.arrival_seconds,s.arrival_kind]),[
    [7200,null,'official'],[7320,7300,'official'],[7400,null,'official']]);
  assert.equal(parser.parseRailItinerary(raw,'kci'),null);
  assert.equal(parser.parseRailItinerary({...raw,stops:[raw.stops[0],{...raw.stops[2],source_arrival_seconds:null}]},'lrtj'),null);
  const kci={...raw,train_number:'123',stops:[
    {stop_id:'A',name:'A',source_seconds:7200,estimated_arrival_seconds:null},
    {stop_id:'C',name:'C',source_seconds:7400,estimated_arrival_seconds:7380},
  ]};
  assert.equal(parser.parseRailItinerary(kci,'kci').stops[1].arrival_kind,'estimated');
});

test('GAPEKA parser preserves the distinction between official printed and estimated times', () => {
  const { outputText } = ts.transpileModule(readFileSync(__dirname + '/../src/lib/railSchedule.ts', 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
  });
  const parser = {};
  new Function('exports',outputText)(parser);
  const raw={vehicle_id:'2027-01-02:gapeka:BOGOR:1000',capture_date:'2026-12-31',source:'gapeka_planned',origin:'A',destination:'C',
    stops:[
      {stop_id:'A',name:'A',arrival_seconds:null,departure_seconds:7200,time_estimated:false},
      {stop_id:'B',name:'B',arrival_seconds:7300,departure_seconds:7320,time_estimated:true},
      {stop_id:'C',name:'C',arrival_seconds:7400,departure_seconds:null,time_estimated:false},
    ]};
  const itinerary=parser.parseRailItinerary(raw,'gapeka');
  const official={...raw,source_label:'Jadwal resmi KCI',stops:raw.stops.map(s=>({...s,time_estimated:false}))};
  const middle=official.stops[1];
  Object.assign(middle,{arrival_model:'kci_dwell_v1',estimated_arrival_seconds:7290});
  const read=()=>parser.parseRailItinerary(official,'gapeka').stops[1];
  assert.equal(read().arrival_seconds,7300);
  middle.arrival_seconds=null;
  assert.equal(read().arrival_seconds,7290);
  assert.equal(read().arrival_kind,'estimated');
  middle.estimated_arrival_seconds=7200;
  assert.equal(read().arrival_seconds,null);
  assert.equal(itinerary.stops[1].primary_estimated,true);
  assert.equal(itinerary.stops[1].arrival_kind,'estimated');
  assert.equal(itinerary.stops[2].primary_estimated,false);
  assert.equal(parser.parseRailItinerary({...raw,source:'kci_snapshot'},'gapeka'),null);
});

test('KCI published timetable positions are simulated and dated', () => {
  const { outputText } = ts.transpileModule(readFileSync(__dirname + '/../src/lib/journey.ts', 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
  });
  const journey = {};
  new Function('exports', outputText)(journey);
  const position = journey.telemetry({source:'schedule_sim', vehicle_id:'2027-01-05:gapeka:CIKARANG:5505/5506',
    schedule_provenance:'gapeka_planned', schedule_source_label:'Jadwal resmi KCI',
    schedule_effective_from:'2027-01-02', schedule_effective_until:'2027-01-07'});
  assert.equal(position.label,'Estimasi berdasarkan jadwal resmi');
  assert.match(position.notice,/Jadwal resmi KCI/);
  assert.equal(position.realtime,false);
});
