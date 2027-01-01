# Restore a directory backup

Suppose you’re about to update the pedal and want a copy of the setups, history and song library that you can check against the pedal afterward. A directory backup saves these in a folder on your computer. An update may also leave you a backup under `.cntrl-install/`. If you already have one, skip the first command and use that folder in place of `before-show`.

Connect the pedal by USB. Replace `target.toml` with your [controller target](setup-sync.md).

```sh
cntrl backup --directory before-show
```

Keep the entire directory together. Restoring keeps unrelated setups but can replace versions with matching names. [Save newer work](backup.md) first. Restore writes the data, then verify compares the result with your backup.

Backups include saved [State revisions](setup-revision-history.md), which can
contain source files. Restore keeps existing revisions and adds the saved
ones. A revision number shared by two different revisions stops the restore.

```sh
cntrl backup restore before-show --target target.toml
cntrl backup verify before-show --target target.toml
```

Wait for verification to succeed before relying on the restored pedal. If CNTRL reports that the backup needs conversion, keep the original and choose a new directory.

```sh
cntrl backup convert before-show --destination converted --target target.toml
```

Use `converted` in the restore and verify commands. For a ZIP file, use [backup --restore](backup.md) instead.
