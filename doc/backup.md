# Back up or restore your pedal

Save any edits on the pedal first. Choose a new ZIP filename.

```sh
cntrl backup rehearsal.zip
```

This saves CNTRL setups, history, songs, playback assets, selection and preferences. Add `--copy` to include original authoring files retained by `setup copy`. If you [installed the emulator](cross-platform.md), omit the filename to open a file dialog.

## Return to a saved version

**Restoring a ZIP replaces your current setup and song collections.** Back up newer work under another name first.

```sh
cntrl backup --restore rehearsal.zip
```

The firmware, boot choice and hardware calibration stay as they are. The startup count also stays unchanged unless you add `--set-starts` during restore. Update older firmware first if it cannot set the count.

To restore individual setups while keeping others, use a [directory backup](recovery.md). To uninstall CNTRL, see [factory commands](factory.md).
