import createEmulator from './emulator.mjs';

const decoder = new TextDecoder();

export async function startEmulator(config, receive) {
  let starting = true;
  const isLocal = import.meta.url.startsWith('file:') && typeof process !== 'undefined';
  const localPath = isLocal ? (await import('node:url')).fileURLToPath : null;
  const readFile = isLocal ? (await import('node:fs/promises')).readFile : async url => {
    const response = await fetch(url);
    if (!response.ok) throw new Error(`Could not load ${url.pathname} (${response.status})`);
    return new Uint8Array(await response.arrayBuffer());
  };
  const files = Promise.all(Object.entries(config.files).map(async ([name, path]) => [
    path, await readFile(new URL(name, config.url)),
  ]));
  let startupError;
  const [module, data] = await Promise.all([createEmulator({
    noInitialRun: true,
    locateFile(path) {
      const url = new URL(path, import.meta.url);
      return localPath ? localPath(url) : url.href;
    },
    cntrlFrame(frame) {
      if (starting && frame[0] === 3) startupError = decoder.decode(frame.subarray(1));
      receive(frame);
    },
  }), files]);
  for (const [path, bytes] of data) {
    module.FS.mkdirTree(path.slice(0, path.lastIndexOf('/')));
    module.FS.writeFile(path, bytes);
  }
  module.callMain(config.arguments);
  starting = false;
  if (startupError) throw new Error(startupError);

  const commandBuffer = module._malloc(65536);
  if (!commandBuffer) throw new Error('The emulator could not allocate a command buffer.');
  function request(bytes) {
    if (!bytes.length || bytes.length > 65536) throw new RangeError('Invalid command size.');
    module.HEAPU8.set(bytes, commandBuffer);
    module._cntrl_request(commandBuffer, bytes.length);
  }
  const tick = new Uint8Array(9);
  const tickTime = new DataView(tick.buffer);
  tick[0] = 1;
  return {
    request,
    advance(time) {
      tickTime.setBigUint64(1, BigInt(time), true);
      request(tick);
    },
    button(index, pressed) {
      request([2, index, Number(pressed)]);
    },
    midi(bytes) {
      request(bytes);
    },
  };
}

export function updateDisplay(frame, displays) {
  const view = new DataView(frame.buffer, frame.byteOffset, frame.byteLength);
  const screen = displays[view.getUint16(1, true)];
  const x = view.getUint16(3, true);
  const y = view.getUint16(5, true);
  const width = view.getUint16(7, true);
  const height = view.getUint16(9, true);
  const pixels = screen.image.data;
  let offset = 11;
  for (let col = x; col < x + width; col++) {
    for (let row = y; row < y + height; row++) {
      const rgb = view.getUint16(offset);
      const i = 4 * (row * screen.image.width + col);
      pixels[i] = Math.round(((rgb >> 11) & 31) * 255 / 31);
      pixels[i + 1] = Math.round(((rgb >> 5) & 63) * 255 / 63);
      pixels[i + 2] = Math.round((rgb & 31) * 255 / 31);
      pixels[i + 3] = 255;
      offset += 2;
    }
  }
  screen.dirty = true;
}

export function describeMidi(bytes) {
  const [status, a, b] = bytes;
  const channel = (status & 15) + 1;
  if (status === 0xf0) return 'SysEx';
  switch (status >> 4) {
    case 8: return `Note off ${a} · Ch ${channel}`;
    case 9: return b ? `Note ${a} · velocity ${b} · Ch ${channel}` : `Note off ${a} · Ch ${channel}`;
    case 11: return `CC ${a} · value ${b} · Ch ${channel}`;
    case 12: return `Program ${a + 1} · Ch ${channel}`;
    case 14: return `Pitch bend ${(a | b << 7) - 8192} · Ch ${channel}`;
    default: return 'MIDI';
  }
}

export function midiMessages(receive) {
  const pending = new Map();
  return (endpoint, bytes) => {
    const status = bytes[0];
    if (status >= 0xf8) {
      receive(endpoint, bytes);
      return;
    }
    if (status === 0xf0) pending.set(endpoint, []);
    else if (status >= 0x80 && status !== 0xf7) {
      pending.delete(endpoint);
      receive(endpoint, bytes);
      return;
    }
    const message = pending.get(endpoint);
    if (!message) return;
    message.push(...bytes);
    if (bytes[bytes.length - 1] === 0xf7) {
      pending.delete(endpoint);
      receive(endpoint, message);
    }
  };
}

export function localMidiOutput(browser, connect, picker, status) {
  let access;
  let output;
  const notes = new Set();

  function stop(message = 'Simulated output') {
    const previous = output;
    output = undefined;
    if (previous?.state === 'connected') {
      try {
        for (const note of notes) previous.send([0x80 | (note >> 7), note & 0x7f, 0]);
      } catch {
        message = 'Could not release notes on the local port. Simulated output.';
      }
    }
    notes.clear();
    picker.value = '';
    status.textContent = message;
  }

  function refreshPorts() {
    const ports = Array.from(access.outputs.values()).filter(port => port.state === 'connected');
    const disconnected = output && !ports.includes(output);
    if (disconnected) stop('Local MIDI port disconnected. Simulated output.');
    updateMidiPortOptions(picker, ports, output);
    if (!output && !disconnected) {
      status.textContent = ports.length ? 'Choose a local MIDI port.' : 'No local MIDI output ports available. Simulated output.';
    }
  }

  if (!browser.requestMIDIAccess) {
    connect.disabled = true;
    status.textContent = 'Local MIDI output is unavailable in this browser. Simulated output.';
  }
  connect.addEventListener('click', async () => {
    connect.disabled = true;
    try {
      const midiAccess = await browser.requestMIDIAccess({sysex: true});
      if (!midiAccess.sysexEnabled) {
        status.textContent = 'SysEx permission is required for FANTOM layer switching. Simulated output.';
        return;
      }
      access = midiAccess;
      access.addEventListener('statechange', refreshPorts);
      refreshPorts();
      picker.hidden = false;
      connect.hidden = true;
    } catch {
      status.textContent = 'Could not get MIDI and SysEx access. Simulated output.';
    } finally {
      connect.disabled = false;
    }
  });
  picker.addEventListener('change', () => {
    const selected = picker.value;
    stop();
    const port = access?.outputs.get(selected);
    if (port?.state !== 'connected') return;
    output = port;
    picker.value = selected;
    status.textContent = 'Sending to the selected local MIDI port.';
  });

  return {
    stop,
    send(bytes) {
      if (!output) return;
      try {
        output.send(bytes);
        const [statusByte, number, velocity] = bytes;
        const kind = statusByte & 0xf0;
        const note = ((statusByte & 0x0f) << 7) | number;
        if (kind === 0x90 && velocity) notes.add(note);
        else if (kind === 0x80 || kind === 0x90) notes.delete(note);
      } catch {
        stop('Could not send to the local MIDI port. Simulated output.');
      }
    },
  };
}

export function localSceneInput(browser, connect, picker, status, scenes, selectScene) {
  let access;
  let input;

  function receive({data}) {
    if (data.length !== 2 || (data[0] & 0xf0) !== 0xc0) return;
    const matches = scenes.filter(({midi}) => midi[2] === data[0] && midi[3] === data[1]);
    if (matches.length === 1) selectScene(scenes.indexOf(matches[0]));
  }

  function stop(message = 'Simulated picker available.') {
    input?.removeEventListener('midimessage', receive);
    input = undefined;
    picker.value = '';
    status.textContent = message;
  }

  function refreshPorts() {
    const ports = Array.from(access.inputs.values()).filter(port => port.state === 'connected');
    const disconnected = input && !ports.includes(input);
    if (disconnected) stop('Local MIDI input disconnected.');
    updateMidiPortOptions(picker, ports, input);
    if (!input && !disconnected) {
      status.textContent = ports.length ? 'Choose a local MIDI input.' : 'No local MIDI inputs available.';
    }
  }

  connect.disabled = !browser.requestMIDIAccess;
  if (connect.disabled) status.textContent = 'Local MIDI input is unavailable in this browser.';
  connect.addEventListener('click', async () => {
    connect.disabled = true;
    try {
      access = await browser.requestMIDIAccess();
      access.addEventListener('statechange', refreshPorts);
      refreshPorts();
      picker.hidden = false;
      connect.hidden = true;
    } catch {
      status.textContent = 'Could not get MIDI input access.';
    } finally {
      connect.disabled = false;
    }
  });
  picker.addEventListener('change', () => {
    const port = access?.inputs.get(picker.value);
    stop();
    if (port?.state !== 'connected') return;
    input = port;
    picker.value = port.id;
    port.addEventListener('midimessage', receive);
    status.textContent = 'Listening for scene changes.';
  });
  return stop;
}

function updateMidiPortOptions(picker, ports, selected) {
  picker.options.length = 1;
  for (const port of ports) {
    const option = picker.ownerDocument.createElement('option');
    option.value = port.id;
    option.textContent = port.name || 'Unnamed MIDI port';
    picker.append(option);
  }
  picker.value = selected?.id ?? '';
  picker.disabled = ports.length === 0;
}
