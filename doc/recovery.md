# Restore a directory backup

Use a directory backup when you want to restore the saved setups, history and song library while keeping unrelated setups. Replace `COM4` and `target.toml` with your [port and controller target](setup-sync.md).

```sh
cntrl setup backup before-show --port COM4
```

Keep the entire directory. To restore and check it later, run both commands.

```sh
cntrl setup restore before-show --port COM4 --target target.toml
cntrl setup verify before-show --port COM4 --target target.toml
```

If the backup needs conversion, keep the original and choose a new directory.

```sh
cntrl setup convert before-show --destination converted --target target.toml
```

Use `converted` in the restore and verify commands. For a ZIP file, use [backup --restore](backup.md) instead.
