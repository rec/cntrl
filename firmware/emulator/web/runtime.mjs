import createEmulator from './emulator.mjs';

const decoder = new TextDecoder();

export async function startEmulator(config, receive) {
  let starting = true;
  let startupError;
  const module = await createEmulator({
    noInitialRun: true,
    locateFile(path, prefix) {
      // Emscripten resolves the data package against the page by default.
      return typeof window === 'undefined' ? prefix + path : new URL(path, import.meta.url).href;
    },
    cntrlFrame(frame) {
      if (starting && frame[0] === 3) startupError = decoder.decode(frame.subarray(1));
      receive(frame);
    },
  });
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
    if (bytes[0] === 0xf0) pending.set(endpoint, {bytes: [], size: 0});
    const message = pending.get(endpoint);
    if (!message || bytes[0] >= 0xf8) {
      receive(endpoint, bytes, bytes.length);
      return;
    }
    for (const byte of bytes) {
      if (message.size < 64) message.bytes.push(byte);
      message.size++;
    }
    if (bytes[bytes.length - 1] === 0xf7) {
      pending.delete(endpoint);
      receive(endpoint, message.bytes, message.size);
    }
  };
}
