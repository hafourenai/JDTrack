const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const ts = require('typescript');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');

function load(name) {
  const fileName = path.join(__dirname, '../src', name);
  const {outputText} = ts.transpileModule(fs.readFileSync(fileName, 'utf8'), {
    fileName, compilerOptions: {target:ts.ScriptTarget.ES2022, module:ts.ModuleKind.CommonJS, jsx:ts.JsxEmit.ReactJSX}
  });
  const out = {};
  new Function('exports','require',outputText)(out, id => id === './journey' ? load('lib/journey.ts') : require(id));
  return out;
}
const {TjDetails, tjInterval, servesDay} = load('components/TjDetails.tsx');
const window = {start:'05:00:00',end:'22:00:00',seconds:360,days:31,since:'20040115',until:'20281231',exact:false};

test('origin intervals respect Jakarta weekdays and expire', () => {
  assert.equal(servesDay(window,'2027-01-02'),false);
  assert.equal(servesDay(window,'2027-01-04'),true);
  assert.equal(servesDay({...window,days:64},'2027-01-03'),true);
  assert.equal(servesDay(window,'2029-01-01'),false);
  assert.match(tjInterval(window),/sekitar 6 menit/);
  assert.match(tjInterval({...window,exact:true}),/setiap 6 menit/);
});

const dir = path.join(__dirname,'../../.tmp/tj-20270102/review-dp');
test('static adapter and route panel read real JDTrack API payloads', {skip:!fs.existsSync(dir)}, () => {
  const {adaptPatterns, adaptCore} = load('lib/staticAdapter.ts');
  const read = file => JSON.parse(fs.readFileSync(path.join(dir,file),'utf8'));
  const files = read('manifest.json').files;
  const patterns = adaptPatterns(read(files.patterns));
  const {routes, stops} = adaptCore(read(files.core),patterns);
  const buses = routes.filter(r => r.tj);
  assert.equal(buses.length,242);
  assert.equal(buses.filter(r=>r.mode==='Feeder').length,98);
  const byId = new Map(stops.map(s => [s.stop_id,s]));
  const render = code => renderToStaticMarkup(React.createElement(TjDetails,{
    route:buses.find(r=>r.short_name===code),patterns,stops:byId,focus:()=>{}
  }));
  const html = render('1');
  assert.match(html,/PT Transportasi Jakarta/);
  assert.match(html,/CC BY 4.0/);
  assert.match(html,/Blok M/i);
  assert.doesNotMatch(html,/GPS|live|undefined/);
  assert.match(render('JAK.30'),/Satu arah/);
  assert.match(render('1X'),/hanya tercantum di GTFS/);
});
