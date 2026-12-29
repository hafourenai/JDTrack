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
  new Function('exports', outputText)(out);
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
