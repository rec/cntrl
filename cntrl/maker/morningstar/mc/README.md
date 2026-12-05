# Morningstar MC

All Morningstar-specific code, tests, data, firmware and analysis live here.
The hardware catalogue is [mc.toml](mc.toml):

```python
from importlib.resources import files

from cntrl.catalogue import load_catalogue

catalogue = load_catalogue(files('cntrl.maker.morningstar.mc').joinpath('mc.toml'))
controller = catalogue['mc6_pro']
```

| Model key | Buttons | Displays | Wired ports |
| --- | ---: | --- | ---: |
| `mc3` | 3 | 1 character LCD, 20 x 2 | 7 |
| `mc6_mkii` | 6 | 1 character LCD, 24 x 2 | 5 |
| `mc8` | 8 | 1 character LCD, 40 x 4 | 7 |
| `mc4_pro` | 4 | 1 colour LCD | 9 |
| `mc6_pro` | 6 | 3 colour LCDs | 12 |
| `mc8_pro` | 8 | 4 colour LCDs | 12 |

Sources are the manufacturer's specifications for
[MC3](https://www.morningstar.io/mc3),
[MC6 MkII](https://www.morningstar.io/mc6-mkii),
[MC8](https://www.morningstar.io/mc8-midi-controller),
[MC4 Pro](https://www.morningstar.io/mc4-pro),
[MC6 Pro](https://www.morningstar.io/mc6-pro), and
[MC8 Pro](https://www.morningstar.io/mc8-pro).
Further detail comes from the manuals for
[MC3](https://help.morningstar.io/en/article/mc3-user-manual-19hvw2w/),
[MC4 Pro](https://help.morningstar.io/en/article/mc4-pro-user-manual-1p5o2cp/),
[MC6 Pro](https://help.morningstar.io/en/article/mc6-pro-user-manual-psevjy/), and
[MC8 Pro](https://help.morningstar.io/en/article/mc8-pro-user-manual-1yqqr1r/).
The MC3's third and fourth TRS MIDI outputs have DIP-selectable wiring.
MC4 Pro has separate rear and side TRS MIDI inputs and two different
configurable-port jack sizes.

Independent MC6 Pro bring-up established three 160 x 128 RGB565 drawing areas.
The catalogue still carries the earlier user-supplied 200 x 200 declarations;
that is a known data discrepancy, not the verified display geometry. The firmware
target uses 160 x 128. This documentation update does not change catalogue data.
MC4 Pro and MC8 Pro dimensions, palette counts and DIN contact counts remain
unspecified in the catalogue; missing fields are not verified specifications.
External expression pedals and switches are not built-in controls. No firmware
restrictions, presets, calibration, or live device state are represented.

## Current application and qualification, 2026-10-25

The independent patch-chooser is running on the photographed MC6 Pro, not just
on host test hardware. Latest deployed source: `48b2693`, with version 9 data.
The selected `pman` setup contains 256 patches in 15 categories, routed on
channel 1 to DIN. It was backed up, recompiled and restored after the firmware
update; read-back matched the prepared setup exactly. No empty setup was
substituted. The USB MIDI bridge remains off in this setup.

Boot, USB serial, software bootloader entry/upload/reboot, all six buttons,
display text and fast redraws have been exercised. USB MIDI discovery shows
two inputs and six outputs with useful names; USB-to-DIN output passed exact
short-message and large-SysEx capture through a CME U6MIDI Pro. The two physical
inputs and the other five outputs still need individual loopback qualification.
Physical SD power-loss recovery and complete release qualification are not proven.

See [deployment details](firmware/patch-chooser.md),
[USB MIDI qualification](usb-midi-interface-plan.md), and
[splash behavior](splash/README.md).

## Build and historical analysis

See the [firmware build and inspection instructions](firmware/README.md),
[patch-chooser build](firmware/patch-chooser.md),
[firmware installation](firmware-distribution.md),
[firmware analysis](firmware-analysis.md) and
[pin/peripheral map](mc6-pro-pin-map.md).

Run from the repository root:

```bash
uv run --frozen python -m cntrl.maker.morningstar.mc.native_tests
uv run --frozen cntrl build --target-dir cntrl/maker/morningstar/mc --output build/device
uv run --frozen pytest
```

See [cross-platform build and uploader setup](cross-platform.md).
The firmware build reuses rasterized fonts and metrics from the adapter's
`firmware/build/font-export` directory. Release exports still get their own
font files and notices. Generated headers keep their timestamps when their
contents match. The build revision lives in a separate compilation unit, so
changing the Git ref alone recompiles that file and relinks the firmware.

Display DMA can read due footswitches after releasing the SPI bus. The
firmware build enables this by default and runs the display DMA callback below
the MIDI UART and USB interrupts. Set `CNTRL_DMA_SWITCH_SCAN=0` in the build
environment to keep all switch reads in the foreground loop.

Builds do not flash anything. See [packaged firmware installation](firmware-distribution.md)
for flashing from an installed package without a compiler or checkout.

`cntrl flash --controller mc6-pro` retains the original pedal backup in the installation's `before/`
directory and prepares a separate `restore/` copy before entering the bootloader.
Setups, history snapshots and song sources from versions 36, 38, 39 and 40 are
upgraded without recompiling their patches. Old page display
counts become minimums under the current page allocator, and newly introduced
gesture actions remain inactive. Original binaries, history metadata, assets
and songs remain in `before/`; restoration and read-back verification use `restore/`.
An unsupported or corrupt setup stops the operation before uploading firmware.
The restore copy receives current RAM estimates from the target description and
saved font assets. Standalone `cntrl setup restore` and `cntrl setup verify`
require `--target PATH`, pointing to the current build's `target.toml`.

List the connected MIDI endpoints with the selected target's qualification tool:

```bash
uv run --frozen cntrl qualify --target-dir cntrl/maker/morningstar/mc
uv run --frozen cntrl qualify --target-dir cntrl/maker/morningstar/mc -- --help
```

Arguments after `--` belong to the target. Running with `--run` explicitly sends
MIDI traffic; `--report PATH` saves before/after diagnostics and byte checks as
TOML. Receiver bytes and firmware counters do not measure wire timing or jitter.
