# Back up or restore your pedal

Make a snapshot before changing a live set. If rehearsal goes badly, you can get the whole collection back in one operation.

Connect a pedal running CNTRL by USB. Save pending edits on the pedal first. In a terminal on your computer, choose a new ZIP filename.

```sh
cntrl backup rehearsal.zip
```

Look for `rehearsal.zip` in the directory where you ran the command.
It contains the setups and their history, songs, playback assets, selected
setup, preferences and any saved [State revisions](setup-revision-history.md).
Add `--copy` to include the active State’s original files kept on the pedal by
[project copy](state.md#copy-the-whole-state-to-the-pedal). Saved State revisions
can contain source files even if you leave out `--copy`. Check the contents
before sharing the ZIP. If you [installed the emulator](cross-platform.md),
omit the filename to open a file dialog.

## Return to a saved version

**Restoring a ZIP replaces your current setup and song collections.** Back up newer work under another name first.

```sh
cntrl backup --restore rehearsal.zip
```

After restoring, check that the expected setup is selected and open a familiar patch list. The firmware, boot choice and hardware calibration stay as they are. The startup count also stays unchanged unless you add `--set-starts` during restore. Update older firmware first if it cannot set the count.

Restore keeps existing State revisions and adds the ones in the backup.
If the backup uses an existing revision number for a different State,
CNTRL refuses the restore.

To restore individual setups while keeping others, use a [directory backup](recovery.md). To uninstall CNTRL, see [factory commands](factory.md).
