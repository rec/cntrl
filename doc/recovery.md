# Restore a directory backup

Suppose you’re about to update the pedal and want a copy of the setups, history and song library that you can check against the pedal afterward. A directory backup saves these in a folder on your computer. An update may also leave you a backup under `.cntrl-install/`. If you already have one, skip the first command and use that folder in place of `before-show`.

Connect the pedal by USB. Replace `COM4` and `target.toml` with your [port and controller target](setup-sync.md).

```sh
cntrl setup backup before-show --port COM4
```

Keep the entire directory together. Restoring keeps unrelated setups but can replace versions with matching names. [Save newer work](backup.md) first. Restore writes the data, then verify compares the result with your backup.

```sh
cntrl setup restore before-show --port COM4 --target target.toml
cntrl setup verify before-show --port COM4 --target target.toml
```

Wait for verification to succeed before relying on the restored pedal. If CNTRL reports that the backup needs conversion, keep the original and choose a new directory.

```sh
cntrl setup convert before-show --destination converted --target target.toml
```

Use `converted` in the restore and verify commands. For a ZIP file, use [backup --restore](backup.md) instead.
