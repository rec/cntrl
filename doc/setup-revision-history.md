# Restore an earlier State

A **State revision** saves the pedal’s setups, selected setup, songs,
setlists, preferences and playback assets together. Save one before a
rehearsal if you want to return to the same State later.

Connect the pedal over USB and save any pending changes on it. Use
[current firmware](firmware.md) for whole-State history.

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

Restore replaces the whole active State after you confirm. Try the restored
sound in Browser. To keep a revision away from the pedal, use
`cntrl history download --revision 3 --output rehearsal.zip`.

State revisions are stored on the pedal separately from the setup snapshots
created by the pedal’s own editor. Use `cntrl project.history` to see the
local revisions of your project files.
