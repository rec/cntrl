# Build the browser demo

The browser demo runs the same native emulator as the desktop app. The static
page displays the firmware's RGB565 output and sends switch events and MIDI
to the WebAssembly build. CNTRL's setup compiler prepares the setup, fonts,
language packs and MIDI files ahead of time. Each visit opens a fresh session
in the browser.

With the project's Python environment and Emscripten 5.0.5 active, run these
commands from the repository root.

```sh
uv run --frozen python -m cntrl.emulator.web_demo \
  --setup cntrl/maker/roland/fantom-07/rehearsal/browser-demo.toml \
  --title "CNTRL: FANTOM-07" \
  --input-label "Simulated FANTOM-07" \
  --output build/web-demo
node cntrl/maker/roland/fantom-07/rehearsal/check-web.mjs build/web-demo
```

Serve the output directory over HTTP or HTTPS. Keep its revision-specific
asset directory alongside the HTML. The browser uses the same faceplate and
placements as the desktop emulator. Each LCD uses one physical screen pixel
per firmware pixel. On narrower windows, the faceplate scrolls horizontally.
The check runs the same Wasm and frame decoder, selects both scenes and
verifies the outgoing MIDI.

With Emscripten and Node.js on your path, run the shared scene replay from
the repository root.

```sh
uv run --frozen pytest cntrl/maker/roland/fantom-07/test_web_replay.py
```

The test compares page focus and timed MIDI output from the desktop emulator
and the browser demo's WebAssembly runtime. It runs without a browser window.

The demo starts with simulated output. To send to a local device, choose
**Connect MIDI Output**, grant MIDI and SysEx access, and select a port. The
FANTOM-07 layer switches use SysEx. Choose **Simulated output** to stop sending
to the port. The MIDI log stays active in either mode.

The public copy lives under `try/` on the existing GitHub Pages branch.
Publish the contents of the build output in that directory alongside the
documentation.
