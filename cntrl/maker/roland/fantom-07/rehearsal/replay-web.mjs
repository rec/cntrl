// Feed the desktop replay's requests through the web GUI's Wasm transport.
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {resolve} from 'node:path';
import {pathToFileURL} from 'node:url';

const site = resolve(process.argv[2]);
const html = readFileSync(resolve(site, 'index.html'), 'utf8');
const entry = html.match(/import\('\.\/([^']+)\/demo\.mjs'\)/);
assert.ok(entry, 'Web demo asset directory is missing');
const assets = resolve(site, entry[1]);
process.chdir(assets);

const {default: config} = await import(pathToFileURL(resolve(assets, 'config.mjs')));
const {startEmulator} = await import(pathToFileURL(resolve(assets, 'runtime.mjs')));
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
console.log(JSON.stringify({pages, midi}));
