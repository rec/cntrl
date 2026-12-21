import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {resolve} from 'node:path';
import {pathToFileURL} from 'node:url';
import {runInNewContext} from 'node:vm';

const directory = resolve(process.argv[2]);
const page = readFileSync(resolve(directory, 'index.html'), 'utf8');
const startup = page.match(/<script>([\s\S]*?)<\/script>/);
const browserAssets = page.match(/import\('\.\/([^']+)\/demo\.mjs'\)/);
assert.ok(startup);
assert.ok(browserAssets);
const fallback = [];
runInNewContext(startup[1], {
  location: {protocol: 'file:'},
  document: {
    createElement: () => ({}),
    querySelector: () => ({replaceChildren: (...nodes) => fallback.push(...nodes)}),
  },
});
assert.match(fallback[0], /HTTP or HTTPS/);
assert.equal(fallback[2].href, 'https://rec.github.io/cntrl/try/');

const assets = resolve(directory, browserAssets[1]);
process.chdir(assets);
const {default: config} = await import(pathToFileURL(resolve(assets, 'config.mjs')));
const {midiMessages, startEmulator, updateDisplay} = await import(
  pathToFileURL(resolve(assets, 'runtime.mjs'))
);
assert.equal(config.layout.faceplate, 'mc6-pro.svg');
assert.equal(config.layout.width, 1200);
assert.equal(config.layout.height, 640);
assert.match(readFileSync(config.layout.faceplate, 'utf8'), /<title>MC6 Pro front panel<\/title>/);
assert.ok(config.controls.find(c => c.label === 'D').placement.y < config.displays[0].placement.y);
assert.ok(config.controls.find(c => c.label === 'A').placement.y > config.displays[0].placement.y);
const displays = config.displays.map(({width, height}) => ({
  image: {width, data: new Uint8ClampedArray(width * height * 4)},
}));
const messages = [];
const failures = [];
const receiveMidi = midiMessages((_, bytes) => messages.push(Array.from(bytes)));
const emulator = await startEmulator(config, frame => {
  if (frame[0] === 1) updateDisplay(frame, displays);
  if (frame[0] === 2) receiveMidi(frame[9], frame.subarray(10));
  if (frame[0] === 3 || frame[0] === 10) failures.push(new TextDecoder().decode(frame.subarray(1)));
});
let time = 0;
function advance(elapsed) {
  emulator.advance(time += elapsed);
}
function press(label) {
  const index = config.controls.findIndex(control => control.label === label);
  assert.notEqual(index, -1);
  emulator.button(index, true);
  advance(100000);
  emulator.button(index, false);
  advance(100000);
}

advance(1000000);
assert.deepEqual(config.scenes.map(s => s.name), ['Keyboard Layers', 'MIDI Modulation']);
emulator.midi(config.scenes[0].midi);
advance(300000);
assert.ok(displays.every(d => d.dirty && d.image.data.some(v => v === 255)));
assert.ok(displays.some(d => d.image.data.some((v, i, rgb) =>
  i % 4 === 0 && Math.max(v, rgb[i + 1], rgb[i + 2]) - Math.min(v, rgb[i + 1], rgb[i + 2]) > 12,
)));
const firstScene = displays.map(d => d.image.data.slice());
press('A');
press('B');
press('C');
advance(1500000);
emulator.midi(config.scenes[1].midi);
advance(2000000);
assert.ok(displays.some((d, i) => d.image.data.some((v, j) => v !== firstScene[i][j])));
press('B');
press('D');
advance(1000000);

const groups = messages.filter(bytes => bytes[0] === 0xf0);
assert.equal(groups.length, 2);
assert.notDeepEqual(groups[0], groups[1]);
assert.equal(messages.filter(([status, , velocity]) => status >> 4 === 9 && velocity).length, 4);
assert.ok(messages.some(([status, controller, value]) => status === 0xb0 && controller === 91 && value > 0));
assert.ok(new Set(messages.filter(([status, controller]) => status === 0xb0 && controller === 1).map(bytes => bytes[2])).size > 2);
assert.deepEqual(messages.filter(([status, controller]) => status === 0xb0 && controller === 11).map(bytes => bytes[2]), [96, 64, 32, 0]);
assert.ok(!messages.some(([status]) => status >> 4 === 12));
assert.deepEqual(failures, []);
console.log('Browser emulator rendered both FANTOM-07 scenes and sent the expected MIDI.');
