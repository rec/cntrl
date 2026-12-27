# Restore an earlier setup

A **revision** is a saved version of one setup on the pedal. Keep one before rehearsal so you can undo a whole evening’s edits without rolling back other setups.

Connect the pedal over USB. Save any pending changes in [show](setup-sync.md). The first command names the current version Rehearsal. The second lists the available versions.

```sh
cntrl setup history show save --label Rehearsal
cntrl device.history.show
```

Find Rehearsal in the list. Replace `3` below with its number. Run the first command and check the differences. Only run the second if you want to replace the current version.

```sh
cntrl setup history show compare --revision 3
cntrl setup history show restore --revision 3
```

Try the restored sound in Browser. Revisions live on the same pedal as the setup. For a copy you can keep away from the pedal, [make a ZIP backup](backup.md).
