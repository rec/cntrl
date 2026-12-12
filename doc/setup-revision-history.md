# Restore an earlier setup

To keep a named copy of the saved setup before rehearsal, replace `show` and `COM4` with your setup name and serial port.

```sh
cntrl setup history show save --label Rehearsal --port COM4
cntrl setup history show --port COM4
```

Choose a revision number from the list. Compare it with the current version before restoring it.

```sh
cntrl setup history show compare --revision 3 --port COM4
cntrl setup history show restore --revision 3 --port COM4
```

Save any pending edits first. For a copy you can keep away from the pedal, [make a ZIP backup](backup.md).
