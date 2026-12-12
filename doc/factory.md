# Return to the original firmware

To check which firmware starts by default, connect the pedal and run this command.

```sh
cntrl factory info
```

Use `cntrl factory enable` to start in Morningstar firmware and `cntrl factory disable` to start in CNTRL. Both keep your setups. Expect a restart and USB interruption when switching firmware.

## Remove CNTRL

**Removing CNTRL erases its saved data.** Finish saves and stop recording first. To keep a verified backup, including original files uploaded with your setups, choose a new ZIP name.

```sh
cntrl factory archive --copy last-show.zip
```

Canceling the file dialog or failing verification stops removal. If the pedal changes during capture, start again with a new filename.

Use `cntrl factory reset` only if you already have the backup you need. It skips backup and reinstalls stock firmware. Both commands require [current firmware](firmware.md).

If upload fails after cleanup, keep your ZIP. Retry `cntrl factory reset` if CNTRL still responds. If the pedal stays in its bootloader, follow [Morningstar’s recovery steps](https://help.morningstar.io/en/article/firmware-upload-failure-controller-does-not-boot-up-1b7h2fe/).
