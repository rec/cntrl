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
const {localMidiOutput, localSceneInput, midiMessages, startEmulator, updateDisplay} = await import(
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
const sent = [];
const port = {
  id: 'fantom', name: 'FANTOM-07', state: 'connected',
  send(bytes) { sent.push(Array.from(bytes)); },
};
const otherPort = {id: 'other', name: 'Other port', state: 'connected', send: assert.fail};
const access = new EventTarget();
access.outputs = new Map([[port.id, port], [otherPort.id, otherPort]]);
access.sysexEnabled = true;
let requests = 0;
const browser = {
  async requestMIDIAccess(options) {
    assert.deepEqual(options, {sysex: true});
    if (++requests === 1) throw new DOMException('Denied', 'NotAllowedError');
    return access;
  },
};
let connectOutput;
const connect = {addEventListener(_, listener) { connectOutput = listener; }};
function portPicker() {
  const picker = new EventTarget();
  picker.options = [{value: ''}];
  picker.append = option => picker.options.push(option);
  picker.ownerDocument = {createElement: () => ({})};
  return picker;
}
const picker = portPicker();
const midiStatus = {};
const local = localMidiOutput(browser, connect, picker, midiStatus);
const receiveMidi = midiMessages((_, bytes) => {
  messages.push(Array.from(bytes));
  local.send(bytes);
});
const emulator = await startEmulator(config, frame => {
  if (frame[0] === 1) updateDisplay(frame, displays);
  if (frame[0] === 2) receiveMidi(frame[9], frame.subarray(10));
  if (frame[0] === 3 || frame[0] === 10) failures.push(new TextDecoder().decode(frame.subarray(1)));
});
const input = Object.assign(new EventTarget(), {id: 'fantom-in', name: 'FANTOM-07', state: 'connected'});
const inputAccess = Object.assign(new EventTarget(), {inputs: new Map([[input.id, input]])});
const inputBrowser = {async requestMIDIAccess(options) {
  assert.equal(options, undefined);
  return inputAccess;
}};
let connectInput;
const inputButton = {addEventListener(_, listener) { connectInput = listener; }};
const inputPicker = portPicker();
const inputStatus = {};
const sceneSelections = [];
function selectScene(index) {
  sceneSelections.push(index);
  emulator.midi(config.scenes[index].midi);
}
localSceneInput(inputBrowser, inputButton, inputPicker, inputStatus, config.scenes, selectScene);
function receiveScene(...bytes) {
  input.dispatchEvent(Object.assign(new Event('midimessage'), {data: Uint8Array.from(bytes)}));
}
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
selectScene(0);
advance(300000);
assert.ok(displays.every(d => d.dirty && d.image.data.some(v => v === 255)));
assert.ok(displays.some(d => d.image.data.some((v, i, rgb) =>
  i % 4 === 0 && Math.max(v, rgb[i + 1], rgb[i + 2]) - Math.min(v, rgb[i + 1], rgb[i + 2]) > 12,
)));
const firstScene = displays.map(d => d.image.data.slice());
press('A');
assert.equal(requests, 0);
assert.deepEqual(sent, []);
messages.length = 0;

await connectOutput();
assert.match(midiStatus.textContent, /Could not get MIDI and SysEx access/);
assert.equal(connect.disabled, false);
await connectOutput();
assert.deepEqual(picker.options.map(option => option.value), ['', port.id, otherPort.id]);
assert.equal(picker.value, '');
assert.deepEqual(sent, []);
picker.value = port.id;
picker.dispatchEvent(new Event('change'));
press('A');
press('B');
press('C');
advance(1500000);
await connectInput();
assert.deepEqual(inputPicker.options.map(option => option.value), ['', input.id]);
receiveScene(0xcf, 1);
assert.deepEqual(sceneSelections, [0]);
inputPicker.value = input.id;
inputPicker.dispatchEvent(new Event('change'));
receiveScene(0xbf, 0, 85);
receiveScene(0xbf, 32, 0);
receiveScene(0xce, 1);
receiveScene(0xcf, 2);
assert.deepEqual(sceneSelections, [0]);
receiveScene(0xcf, 1);
assert.deepEqual(sceneSelections, [0, 1]);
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
assert.deepEqual(sent, messages);
input.state = 'disconnected';
inputAccess.dispatchEvent(new Event('statechange'));
assert.match(inputStatus.textContent, /disconnected/);
assert.equal(inputPicker.value, '');
input.state = 'connected';
inputAccess.dispatchEvent(new Event('statechange'));
receiveScene(0xcf, 0);
assert.deepEqual(sceneSelections, [0, 1]);
selectScene(0);
assert.deepEqual(sceneSelections, [0, 1, 0]);
assert.ok(groups.every(bytes => bytes.at(-1) === 0xf7));
local.send([0x92, 60, 90]);
picker.value = '';
picker.dispatchEvent(new Event('change'));
assert.deepEqual(sent.at(-1), [0x82, 60, 0]);
local.send([0xb0, 1, 21]);
assert.deepEqual(sent.at(-1), [0x82, 60, 0]);
picker.value = port.id;
picker.dispatchEvent(new Event('change'));
port.state = 'disconnected';
access.dispatchEvent(new Event('statechange'));
assert.match(midiStatus.textContent, /disconnected/);
assert.equal(picker.value, '');
port.state = 'connected';
access.dispatchEvent(new Event('statechange'));
local.send([0xb0, 1, 22]);
assert.deepEqual(sent.at(-1), [0x82, 60, 0]);

const longSysEx = [0xf0, ...Array.from({length: 70}, (_, i) => i), 0xf7];
const assembled = [];
const collect = midiMessages((_, bytes) => assembled.push(bytes));
for (let offset = 0; offset < longSysEx.length; offset += 3) {
  collect(0, longSysEx.slice(offset, offset + 3));
}
assert.deepEqual(assembled, [longSysEx]);
console.log('Browser emulator rendered both FANTOM-07 scenes and sent the expected MIDI.');
