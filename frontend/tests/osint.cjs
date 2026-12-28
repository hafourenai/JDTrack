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
    ['reset Jabodetabek', 'view', 'jabodetabek'],
  ]) assert.deepEqual(parseVoice(text), { type, value });
  for (const phrase of ['do not turn on earthquakes', 'globe on', 'gempa on off', '', 'ke London'])
    assert.equal(parseVoice(phrase), null);
});
