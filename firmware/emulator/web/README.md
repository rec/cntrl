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
  --setup cntrl/maker/roland/fantom-07/rehearsal/rehearsal.toml \
  --title "FANTOM-07 rehearsal" \
  --output build/web-demo
node cntrl/maker/roland/fantom-07/rehearsal/check-web.mjs build/web-demo
```

Serve the output directory over HTTP or HTTPS. The page, module, Wasm binary
and data file must stay together. The check runs the same Wasm and browser
frame decoder, selects both scenes and verifies the outgoing MIDI.

The public copy lives under `try/` on the existing GitHub Pages branch.
Publish the contents of the build output in that directory alongside the
documentation.
