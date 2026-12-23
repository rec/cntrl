// Feed the desktop replay's requests through the web GUI's Wasm transport.
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {resolve} from 'node:path';
import {pathToFileURL} from 'node:url';

async function loadDemo(page) {
  const html = readFileSync(resolve(page, 'index.html'), 'utf8');
  const entry = html.match(/import\('\.\/([^']+)\/config\.mjs'\)/);
  const css = html.match(/href="([^"]+\/demo\.css)"/);
  assert.ok(entry && css, 'Web demo links are missing');
  const demo = await import(pathToFileURL(resolve(page, entry[1], 'config.mjs')));
  assert.equal(pathToFileURL(resolve(page, css[1])).href, new URL('demo.css', demo.runtime).href);
  return demo;
}

const site = resolve(process.argv[2]);
const {default: config, runtime, startEmulator} = await loadDemo(site);
const rehearsal = await loadDemo(resolve(site, 'demos', 'rehearsal'));
assert.equal(rehearsal.runtime.href, runtime.href);
assert.equal(rehearsal.startEmulator, startEmulator);
assert.equal(config.scenes[0].name, 'Keyboard Layers');
assert.equal(rehearsal.default.scenes[0].name, 'First Light');
assert.deepEqual(
  Object.values(rehearsal.default.files).sort(),
  ['/demo/session/cntrl/midi/rehearsal-phrase.mid', '/demo/setup.bin'],
);
const midi = [];
const pages = [];
let focus = 0;
const emulator = await startEmulator(config, frame => {
  if (frame[0] === 2) {
    const time = new DataView(frame.buffer, frame.byteOffset).getBigUint64(1, true);
    midi.push([Number(time), frame[9], Buffer.from(frame.subarray(10)).toString('hex')]);
  }
  if (frame[0] === 11) focus = frame[1];
  if (frame[0] === 3 || frame[0] === 10) {
    assert.fail(new TextDecoder().decode(frame.subarray(1)));
  }
});
for (const request of JSON.parse(readFileSync(0, 'utf8'))) {
  emulator.request(Buffer.from(request, 'hex'));
  pages.push(focus);
}

const rehearsalMidi = [];
const second = await startEmulator(rehearsal.default, frame => {
  if (frame[0] === 2) rehearsalMidi.push(Buffer.from(frame.subarray(10)).toString('hex'));
  if (frame[0] === 3 || frame[0] === 10) {
    assert.fail(new TextDecoder().decode(frame.subarray(1)));
  }
});
second.advance(1_000_000);
second.midi(rehearsal.default.scenes[0].midi);
second.advance(1_100_000);
const tap = (index, releasedAt) => {
  second.button(index, true);
  second.advance(releasedAt);
  second.button(index, false);
};
tap(3, 1_180_000); // D fades three channels in First Light.
second.advance(2_200_000);
assert.deepEqual(rehearsalMidi.slice(0, 3), ['b00b60', 'b10b60', 'bb0b60']);
tap(2, 2_280_000); // C plays the per-demo MIDI file.
second.advance(3_900_000);
assert.ok(rehearsalMidi.includes('9b3c58'));
console.log(JSON.stringify({pages, midi}));
