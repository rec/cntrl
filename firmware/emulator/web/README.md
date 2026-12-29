# Build the browser demos

The browser demo runs the same native emulator as the desktop app. The static
page displays the firmware's RGB565 output and sends switch events and MIDI
to the WebAssembly build. CNTRL's setup compiler prepares the setup, fonts,
language packs and MIDI files ahead of time. Each visit opens a fresh session
in the browser.

CNTRL ships the WebAssembly runtime for each controller. For a project, use
[preview or publish](../../../doc/state.md#try-a-state-in-a-browser).
To build the standalone demos, run these commands from the repository root.

```sh
uv run --frozen python -m cntrl.emulator.web_demo \
  --setup cntrl/maker/roland/fantom-07/rehearsal/browser-demo.toml \
  --title "CNTRL: FANTOM-07" \
  --input-label "Simulated FANTOM-07" \
  --output build/web-demo
uv run --frozen python -m cntrl.emulator.web_demo \
  --setup cntrl/maker/roland/fantom-07/rehearsal/rehearsal.toml \
  --title "CNTRL: FANTOM-07 rehearsal" \
  --input-label "Simulated FANTOM-07" \
  --demo rehearsal \
  --output build/web-demo
node cntrl/maker/roland/fantom-07/rehearsal/check-web.mjs build/web-demo
```

The first command writes the main demo at the output root. Pass `--demo NAME`
and the same `--output` to add a page at `demos/NAME/`. Both pages load the
same Wasm, controller artwork, firmware fonts and standard language packs
from `assets/`. Each page's `data/` directory holds its compiled setup,
scene picker and any setup-specific files.

Serve the output directory over HTTP or HTTPS. The browser uses the same
faceplate and placements as the desktop emulator. Each LCD uses one physical
screen pixel per firmware pixel. On narrower windows, the faceplate scrolls
horizontally. The check runs the same Wasm and frame decoder, selects both
scenes and verifies the outgoing MIDI.

With Node.js on your path, run the shared scene replay from
the repository root.

```sh
uv run --frozen pytest cntrl/maker/roland/fantom-07/test_web_replay.py
```

The test compares page focus and timed MIDI output from the desktop emulator
and the browser demo's WebAssembly runtime. It also starts the rehearsal setup
in a second instance of the same runtime and plays its MIDI phrase. It runs
without a browser window.

The demo starts with simulated output. To send to a local device, choose
**Connect MIDI Output**, grant MIDI and SysEx access, and select a port. The
FANTOM-07 layer switches use SysEx. Choose **Simulated output** to stop sending
to the port. The MIDI log stays active in either mode.

The public copy lives under `try/` on the existing GitHub Pages branch.
Publish the contents of the build output there. The FANTOM-07 demo stays at
`/try/` and the rehearsal setup is at `/try/demos/rehearsal/`.

## Rebuild the packaged runtimes

After changing firmware, controller capabilities, firmware fonts or language
packs, activate Emscripten 5.0.5 and run this from the repository root.

```sh
uv run --frozen --no-editable python -m cntrl.emulator.web_runtime
uv run --frozen --no-editable pytest test/test_web_state.py cntrl/maker/roland/fantom-07/test_web_replay.py
```

Commit the generated `.web.zip` files beside their controller profiles.
Each archive contains the emulator, loader, preloaded data, license notices
and a manifest identifying the build. The HTML, CSS and browser modules live
in `cntrl/emulator/web/` and can be edited without recompiling the firmware.
