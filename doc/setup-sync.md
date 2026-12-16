# Put your first setup on the pedal

After [trying show.toml](patches.md) on your computer, copy it to a [pedal running CNTRL](firmware.md). Copying adds the setup to the pedal’s collection. Selecting it makes it the one you play.

## Identify the pedal

Connect the pedal to the computer by USB. Close the emulator and any editor or terminal using the pedal’s serial connection. You’ll need two things.

- The **port** is the computer’s name for this USB connection. On Windows, check Ports in Device Manager for a name such as `COM4`. On macOS, compare `ls /dev/cu.*` before and after connecting. On Linux, look for a new device such as `/dev/ttyACM0`. Replace `COM4` in every command below.
- The **target** is a file describing the controller you’re preparing the setup for. For an MC6 Pro, use `cntrl/maker/morningstar/mc/distribution/target.toml` from the project directory. When another guide says `--target target.toml`, use this full path. Leave the file beside its fonts.

## Copy, check and play

Run these commands from the directory containing `show.toml`. Stop if a command reports an error.

```sh
cntrl setup copy show.toml --target cntrl/maker/morningstar/mc/distribution/target.toml --port COM4
cntrl setup list --port COM4
```

Look for `show` in the list. If it already existed, [check for edits on the pedal](sync.md) before adding `--overwrite` to the copy command. Other setups stay on the pedal.

```sh
cntrl setup set show --port COM4
```

Find Live in Browser. Press B to highlight Flute and A to send it. Play a note on your instrument to check the sound.

## Work from another computer

Use `cntrl setup download -o recovered --port COM4` to get editable files in a fresh directory. Keep the TOML files and their assets together. For an earlier version, see [revision history](setup-revision-history.md). To save the whole collection and preferences, [make a ZIP backup](backup.md).

## Organize more than one setup

Use these directory names for reusable files.

- `instr/` for instruments, `patch/` for patches, `list/` for patch lists, and `setup/` for setups.
- `song/` for songs and `set/` for setlists.
- `control/` for bindings and multi-state switches, `route/` for MIDI routing, `page/` for page layouts, and `style/` for display styles.
- `media/` for MIDI files, artwork, fonts, and animations.
