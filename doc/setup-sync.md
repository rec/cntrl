# Put your first setup on the pedal

After [trying show.toml](patches.md) on your computer, add it to a project.
Copy the project’s State to a [pedal running CNTRL](firmware.md) to play it.
State includes all the setups, the selected setup, the song library and
device preferences.

## Identify the pedal

Connect the pedal to the computer by USB. Close the emulator and any editor or terminal using the pedal’s serial connection. CNTRL selects the only connected CNTRL pedal automatically or asks you to choose if several are connected.

Use `--port` to select an endpoint explicitly, for example `--port COM4` on Windows, `--port /dev/cu.usbmodem1234` on macOS, or `--port /dev/ttyACM0` on Linux. Use it in scripts when several pedals are connected.

For commands such as `compile` that need a controller target file, the
bundled MC6 Pro target is
`cntrl/maker/morningstar/mc/distribution/target.toml` from the repository root.
Leave the target file beside its fonts.

## Copy, check and play

Run these commands from the directory containing `show.toml`. Use the
controller model of your pedal and skip the first command if you already
have a project.

```sh
cntrl project create mc6-pro
cntrl --offline project.configs.setup.show += show.toml
```

The assignment adds `show.toml` and selects `show`. Run `cntrl project` to
check the result. If you have setups, songs or preferences on the pedal
that you want to keep, [bring them into the project](sync.md) before copying.

```sh
cntrl project copy
```

Review the listed changes before confirming. CNTRL backs up the pedal and
replaces its whole State. Find Live in Browser, press B to highlight Flute
and press A to send it. Play a note on your instrument to check the sound.

## Work from another computer

Open a copy of the project or create an empty one for the same controller.
Use [project sync](sync.md) to recover setups and other State from the
pedal into editable files. To keep a snapshot for recovery,
[make a ZIP backup](backup.md).

## Organize more than one setup

Use these directory names for reusable files.

- `instr/` for instruments, `patch/` for patches, `list/` for patch lists, and `setup/` for setups.
- `song/` for songs and `set/` for setlists.
- `control/` for bindings and multi-state switches, `route/` for MIDI routing, `page/` for page layouts, and `style/` for display styles.
- `media/` for MIDI files, artwork, fonts, and animations.
