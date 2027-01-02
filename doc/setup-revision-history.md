# Restore an earlier State

A **State revision** saves the pedal’s setups, selected setup, songs,
setlists, device preferences and language packs together. Save one before
a rehearsal if you want to return to the same State later. The pedal stores
one history that you can use from its switches or from a connected computer.
Install [current firmware](firmware.md) to use it.

## On the pedal

Save any pending edits. On the MC6 Pro, open **Settings** by pressing
**C** on its page or by pressing **C** and **F** together. Browse with
**A** or **B** until you see **State history**, then press **C**.

- At **Current**, press **C** to save. The screen displays the new revision number.
- Press **B** to browse older revisions. **A** returns to **Current**.
- At a revision, press **C** to open its actions. Choose **Compare to current**
  to see which parts of the State changed. Use **A** and **B** to see each part.
- Choose **Restore** to replace the active State, or **Delete revision** to
  remove that revision. Review the confirmation screen before pressing **C**.
  Press **F** to cancel.
- To clear history, go to **Current**, press **D**, then confirm.

The Settings shortcut also works when the pedal has no setups.

## From a computer

Connect the pedal over USB and save any pending changes on it.

```sh
cntrl history save --label Rehearsal
cntrl device.history
```

Find Rehearsal in the list and replace `3` below with its revision number.
Compare the revision with the active State before you restore it.

```sh
cntrl history compare --revision 3
cntrl history restore --revision 3
```

Restoring saves the active State as **Before restore**, then activates
the chosen revision. Try the restored sound in Browser. To keep a revision
away from the pedal, use
`cntrl history download --revision 3 --output rehearsal.zip`.

The history shares the pedal’s MIDI files, fonts, movies and source archives.
Restoring a revision leaves those files, the startup count and hardware
calibration as they are. [Back up the pedal](backup.md) to keep a copy of
the history and its assets off the pedal.

Older individual setup snapshots do not appear in State history. Use
`cntrl project.history` to see the local revisions of your project files.
