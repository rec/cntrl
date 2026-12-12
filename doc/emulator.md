# Preview a setup

Run this from the checkout, replacing `show.toml` with your setup file.

```sh
cntrl emulate show.toml
```

Click a switch or press its labelled key. Right-click or Shift-click to hold it while you press another switch. Leaving the window releases held controls. Use the MIDI log to check outgoing messages before connecting an instrument.

The emulator keeps changes between runs. Give `--storage` a new directory for a fresh session. Use different directories for simultaneous previews.

## Try the pedal’s saved setup

```sh
cntrl emulate --port COM4
```

Replace `COM4` with the pedal’s USB serial port. This copies the saved setups, selection, assets and preferences into a new local session. Edits in the window stay on the computer.

To repeat a performance, [record a replay](replay.md).
