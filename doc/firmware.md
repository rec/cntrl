# Install or update pedal firmware

Check the controller model and back up the manufacturer’s settings first. Close the editor and other applications using the USB serial port. Keep the pedal powered and connected until the installer finishes.

## First installation

Follow the [MC6 Pro first-install checklist](https://github.com/rec/cntrl/blob/main/cntrl/maker/morningstar/mc/firmware-distribution.md#first-installation-from-morningstar-firmware). Check the required stock version, export **All Banks** including controller settings, and use your unit’s serial number. On Linux, set `CNTRL_TYCMD` to your TyTools executable.

## Update an existing installation

For an MC6 Pro already running CNTRL, replace `COM4` with its serial port.

```sh
cntrl flash --controller mc6-pro --port COM4
```

The installer backs up and restores your data. Keep the new directory under `.cntrl-install/` until you have checked your setups. If the update fails, retain that directory for [recovery](https://github.com/rec/cntrl/blob/main/cntrl/maker/morningstar/mc/firmware-distribution.md#updating-cntrl).

After installation, [copy a setup](setup-sync.md). To switch back, see [boot selection and removal](factory.md).
