# Install or update pedal firmware

Firmware is the software that runs inside the pedal. Install CNTRL once to use the setups you tried in the [emulator](cross-platform.md). Later, [copy your project’s State](setup-sync.md) to change sounds or controls without reinstalling.

Check the controller model and back up the manufacturer’s settings first. Close the editor and other applications using the USB serial port. Keep the pedal powered and connected until the installer finishes.

## First installation

If the pedal still runs only Morningstar software, start here. The update command below assumes CNTRL is already installed.

Follow the [MC6 Pro first-install checklist](https://github.com/rec/cntrl/blob/main/cntrl/maker/morningstar/mc/firmware-distribution.md#first-installation-from-morningstar-firmware). Check the required stock version, export **All Banks** including controller settings, and use your unit’s serial number. On Linux, set `CNTRL_TYCMD` to your TyTools executable.

## Update an existing installation

Connect the MC6 Pro running CNTRL by USB. Run this from the `cntrl` project directory.

```sh
cntrl flash --controller mc6-pro
```

The installer backs up and restores your data. Keep the new directory under `.cntrl-install/` until you have checked your setups. If the update fails, retain that directory for [recovery](https://github.com/rec/cntrl/blob/main/cntrl/maker/morningstar/mc/firmware-distribution.md#updating-cntrl).

Once the pedal restarts, look for CNTRL’s Browser. If the pedal starts in Morningstar, check [which firmware is selected](factory.md). Then [copy a setup](setup-sync.md). To switch back, see [boot selection and removal](factory.md).
