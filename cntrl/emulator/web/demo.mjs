import {describeMidi, localMidiOutput, localSceneInput, midiMessages, startEmulator, updateDisplay} from './runtime.mjs';

export async function startDemo(config) {
  const faceplate = document.querySelector('#faceplate');
  const pedal = faceplate.parentElement;
  const screens = document.querySelector('#screens');
  const switches = document.querySelector('#switches');
  const scenePicker = document.querySelector('#scenes');
  const status = document.querySelector('#status');
  const events = document.querySelector('#events');
  const empty = document.querySelector('#empty');
  const clear = document.querySelector('#clear');
  const midiPicker = document.querySelector('#local-midi-port');
  const midiInputPicker = document.querySelector('#local-midi-input');
  const localOutput = localMidiOutput(
    navigator,
    document.querySelector('#connect-midi'),
    midiPicker,
    document.querySelector('#local-midi-status'),
  );
  const decoder = new TextDecoder();

  document.title = config.title;
  document.querySelector('#demo-title').textContent = config.title;
  document.querySelector('#instrument-title').textContent = config.inputLabel;
  faceplate.style.aspectRatio = `${config.layout.width} / ${config.layout.height}`;
  if (config.layout.faceplate) {
    const artwork = document.createElement('img');
    artwork.alt = '';
    artwork.className = 'faceplate-art';
    artwork.src = new URL(config.layout.faceplate, import.meta.url).href;
    artwork.addEventListener('load', () => faceplate.classList.add('has-art'));
    faceplate.prepend(artwork);
  }

  function place(element, {x, y, width, height}) {
    element.style.left = `${100 * x / config.layout.width}%`;
    element.style.top = `${100 * y / config.layout.height}%`;
    element.style.width = `${100 * width / config.layout.width}%`;
    element.style.height = `${100 * height / config.layout.height}%`;
  }

  const displays = config.displays.map(({label, width, height, placement}) => {
    const bezel = document.createElement('div');
    bezel.className = 'lcd';
    place(bezel, placement);
    screens.append(bezel);
    const canvas = document.createElement('canvas');
    canvas.width = width;
    canvas.height = height;
    canvas.setAttribute('role', 'img');
    canvas.setAttribute('aria-label', label);
    bezel.append(canvas);
    const context = canvas.getContext('2d', {alpha: false});
    return {bezel, canvas, context, image: context.createImageData(width, height), dirty: false};
  });

  const viewport = window.visualViewport;

  function displayPixelRatio() {
    return window.devicePixelRatio * (viewport?.scale ?? 1);
  }

  function alignDisplays() {
    const ratio = displayPixelRatio();
    const offsetX = viewport?.offsetLeft ?? 0;
    const offsetY = viewport?.offsetTop ?? 0;
    for (const {bezel, canvas} of displays) {
      const {left, top, width, height} = bezel.getBoundingClientRect();
      const x = Math.round((left - offsetX + width / 2) * ratio - canvas.width / 2);
      const y = Math.round((top - offsetY + height / 2) * ratio - canvas.height / 2);
      canvas.style.left = `${x / ratio + offsetX - left}px`;
      canvas.style.top = `${y / ratio + offsetY - top}px`;
    }
  }

  function sizeDisplays() {
    const ratio = displayPixelRatio();
    // Leave one physical pixel for rounding the centered canvas position.
    const minScale = Math.max(0, ...config.displays.map(({width, height, placement}) =>
      Math.max((width + 1) / placement.width, (height + 1) / placement.height),
    ));
    faceplate.style.minWidth = `${Math.ceil(config.layout.width * minScale / ratio)}px`;
    for (const {canvas} of displays) {
      canvas.style.width = `${canvas.width / ratio}px`;
      canvas.style.height = `${canvas.height / ratio}px`;
    }
    alignDisplays();
  }

  window.addEventListener('resize', sizeDisplays);
  window.addEventListener('scroll', alignDisplays);
  pedal.addEventListener('scroll', alignDisplays);
  viewport?.addEventListener('resize', sizeDisplays);
  viewport?.addEventListener('scroll', alignDisplays);
  sizeDisplays();

  function log(message, detail = '') {
    const row = document.createElement('li');
    const title = document.createElement('span');
    title.textContent = message;
    row.append(title);
    if (detail) {
      const data = document.createElement('code');
      data.textContent = detail;
      row.append(data);
    }
    events.prepend(row);
    if (events.childElementCount > 40) events.lastElementChild.remove();
    empty.hidden = true;
    clear.disabled = false;
  }

  const receiveMidi = midiMessages((endpoint, bytes) => {
    localOutput.send(bytes);
    const hex = Array.from(bytes.slice(0, 64), v => v.toString(16).padStart(2, '0')).join(' ').toUpperCase();
    const suffix = bytes.length > 64 ? ` … (${bytes.length} bytes)` : '';
    log(describeMidi(bytes), `${config.endpoints[endpoint]} · ${hex}${suffix}`);
  });

  function receive(frame) {
    switch (frame[0]) {
      case 1:
        updateDisplay(frame, displays);
        break;
      case 2:
        receiveMidi(frame[9], frame.subarray(10));
        break;
      case 3:
      case 10:
      case 18:
        log(decoder.decode(frame.subarray(1)));
        break;
      case 8:
        if (frame[1]) showStatus('Virtual pedal exited. Reload the page to return to CNTRL.');
        break;
    }
  }

  window.addEventListener('pagehide', () => localOutput.stop());

  function showStatus(message) {
    status.textContent = message;
    status.hidden = false;
    alignDisplays();
  }

  clear.addEventListener('click', () => {
    events.replaceChildren();
    empty.hidden = false;
    clear.disabled = true;
  });

  let runtime;
  let time = 0;
  const controls = config.controls.map(({label, placement}, index) => {
    const button = document.createElement('button');
    const held = new Set();
    button.type = 'button';
    button.className = 'footswitch';
    button.disabled = true;
    button.textContent = label;
    button.setAttribute('aria-label', `Footswitch ${label}`);
    place(button, placement);
    switches.append(button);
    function hold(source, down) {
      if (!runtime) return;
      const before = held.size > 0;
      if (down) held.add(source);
      else held.delete(source);
      const after = held.size > 0;
      if (before === after) return;
      button.classList.toggle('held', after);
      runtime.button(index, after);
    }
    button.addEventListener('pointerdown', event => {
      if (event.button !== 0) return;
      button.setPointerCapture(event.pointerId);
      hold(event.pointerId, true);
    });
    for (const name of ['pointerup', 'pointercancel', 'lostpointercapture']) {
      button.addEventListener(name, event => hold(event.pointerId, false));
    }
    button.addEventListener('click', event => {
      if (event.detail || !runtime) return;
      hold('click', true);
      advance(65000);
      hold('click', false);
    });
    return {button, held, hold, key: label.toLowerCase()};
  });

  const scenes = config.scenes.map(({name}, index) => {
    const button = document.createElement('button');
    button.type = 'button';
    button.disabled = true;
    button.textContent = name;
    button.setAttribute('aria-pressed', 'false');
    button.addEventListener('click', () => selectScene(index));
    scenePicker.append(button);
    return button;
  });
  document.querySelector('#instrument').hidden = scenes.length === 0;

  function selectScene(index) {
    runtime.midi(config.scenes[index].midi);
    scenes.forEach((button, i) => button.setAttribute('aria-pressed', String(i === index)));
  }

  for (const name of ['keydown', 'keyup']) {
    window.addEventListener(name, event => {
      if (event.target === midiPicker || event.target === midiInputPicker || event.ctrlKey || event.altKey || event.metaKey) return;
      const control = controls.find(value => value.key === event.key.toLowerCase());
      if (!control) return;
      event.preventDefault();
      control.hold('keyboard', name === 'keydown');
    });
  }
  window.addEventListener('blur', () => {
    controls.forEach(control => control.held.forEach(source => control.hold(source, false)));
  });

  function advance(elapsed) {
    time += elapsed;
    runtime.advance(time);
  }

  let lastFrame;
  function draw(now) {
    if (lastFrame !== undefined) advance(Math.round(Math.min(now - lastFrame, 50) * 1000));
    lastFrame = now;
    for (const display of displays) {
      if (!display.dirty) continue;
      display.context.putImageData(display.image, 0, 0);
      display.dirty = false;
    }
    requestAnimationFrame(draw);
  }

  try {
    runtime = await startEmulator(config, receive);
    advance(1000000);
    if (scenes.length) {
      selectScene(0);
      const stopInput = localSceneInput(
        navigator,
        document.querySelector('#connect-midi-input'),
        midiInputPicker,
        document.querySelector('#local-midi-input-status'),
        config.scenes,
        selectScene,
      );
      window.addEventListener('pagehide', () => stopInput());
    }
    for (const control of controls) control.button.disabled = false;
    for (const scene of scenes) scene.disabled = false;
    status.hidden = true;
    alignDisplays();
    requestAnimationFrame(draw);
  } catch (error) {
    showStatus('The virtual pedal could not start.');
    log(error.message);
  }
}
