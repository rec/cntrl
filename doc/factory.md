# Return to the original firmware

You can lend the pedal to someone who uses Morningstar’s controls and keep all your CNTRL work. The **default firmware** is the software that starts when you turn the pedal on.

Connect the pedal over USB. Check whether CNTRL is installed and which firmware starts by default.

```sh
cntrl factory info
```

## Change what starts

The word `factory` means the original Morningstar software.

- To use Morningstar at startup, run `cntrl device.default_firmware=stock`.
- To return to CNTRL at startup, run `cntrl device.default_firmware=cntrl`.

Both require CNTRL to be installed. If the requested choice is already active, leave it alone. Allow the pedal to restart and USB to reconnect, then check `cntrl factory info` again.

## Remove CNTRL

**Removing CNTRL erases its saved data.** Finish saves and stop recording first. To keep a verified backup, including original files uploaded with your setups, choose a new ZIP name.

```sh
cntrl factory archive --copy last-show.zip
```

The command checks the ZIP before removing CNTRL. Omit the filename to choose it in a dialog. Canceling the file dialog or failing verification stops removal. If the pedal changes during capture, start again with a new filename.

Use `cntrl factory reset` only if you already have the backup you need. It skips backup and reinstalls stock firmware. Both commands require [current firmware](firmware.md).

If upload fails after cleanup, keep your ZIP. Retry `cntrl factory reset` if CNTRL still responds. If the pedal stays in its bootloader, follow [Morningstar’s recovery steps](https://help.morningstar.io/en/article/firmware-upload-failure-controller-does-not-boot-up-1b7h2fe/).
