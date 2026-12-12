# Back up or restore your pedal

Make a snapshot before changing a live set. If rehearsal goes badly, you can get the whole collection back in one operation. For just one setup, use [revision history](setup-revision-history.md).

Connect a pedal running CNTRL by USB. Save pending edits on the pedal first. In a terminal on your computer, choose a new ZIP filename.

```sh
cntrl backup rehearsal.zip
```

Look for `rehearsal.zip` in the directory where you ran the command. It contains the setups and their history, songs, playback assets, selected setup and preferences. If you also want the original files you edited on the computer, use `cntrl backup --copy rehearsal.zip` when creating the archive. This includes originals kept on the pedal by [setup copy](setup-sync.md). If you [installed the emulator](cross-platform.md), omit the filename to open a file dialog.

## Return to a saved version

**Restoring a ZIP replaces your current setup and song collections.** Back up newer work under another name first.

```sh
cntrl backup --restore rehearsal.zip
```

After restoring, check that the expected setup is selected and open a familiar patch list. The firmware, boot choice and hardware calibration stay as they are. The startup count also stays unchanged unless you add `--set-starts` during restore. Update older firmware first if it cannot set the count.

To restore individual setups while keeping others, use a [directory backup](recovery.md). To uninstall CNTRL, see [factory commands](factory.md).
