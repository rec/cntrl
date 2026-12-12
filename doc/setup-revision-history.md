# Restore an earlier setup

A **revision** is a saved version of one setup on the pedal. Keep one before rehearsal so you can undo a whole evening’s edits without rolling back other setups.

Connect the pedal over USB. Save any pending changes in [show](setup-sync.md). Replace `COM4` with your serial port. The first command names the current version Rehearsal. The second lists the available versions.

```sh
cntrl setup history show save --label Rehearsal --port COM4
cntrl setup history show --port COM4
```

Find Rehearsal in the list. Replace `3` below with its number. Run the first command and check the differences. Only run the second if you want to replace the current version.

```sh
cntrl setup history show compare --revision 3 --port COM4
cntrl setup history show restore --revision 3 --port COM4
```

Try the restored sound in Browser. Revisions live on the same pedal as the setup. For a copy you can keep away from the pedal, [make a ZIP backup](backup.md).
