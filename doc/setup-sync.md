# Copy a setup to the pedal

Start with [show.toml](patches.md). Connect the pedal over USB and close other serial applications. Replace `COM4` with your serial port, such as `/dev/ttyACM0` on Linux or a `/dev/cu.usbmodem…` path on macOS.

The target describes your controller. For the MC6 Pro, run this from the checkout. Wherever a guide uses `target.toml`, substitute the full path shown here. Keep the target beside its fonts.

```sh
cntrl setup copy show.toml --target cntrl/maker/morningstar/mc/distribution/target.toml --port COM4
cntrl setup set show --port COM4
```

Use `cntrl setup list --port COM4` to check the saved names. To replace a setup, [review pedal edits](sync.md) first, then add `--overwrite` to the copy command. Other setups stay on the pedal.

## Get editable copies

```sh
cntrl setup download -o recovered --port COM4
```

Choose a fresh directory. Keep the TOML files and their assets together. For earlier versions, see [revision history](setup-revision-history.md). For a complete snapshot, [make a backup](backup.md).
