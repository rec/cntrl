# Open CNTRL issues

- **Replay recording growth.** Recording is off by default. Long live captures
  can still grow with input traffic. Measure sustained input and define a
  retention or streaming policy. [Replay recording](../doc/emulator.md#deterministic-replay)
- **Keyboard overflow.** Verify the on-pedal warning with a USB keyboard under
  concurrent SD and display load. A native regression covers the warning.
- **Vendor firmware composition.** Confirm permissions for local composition
  before publishing. [Firmware release](firmware-distribution.md)
- **Setup snapshot growth.** Measure project disk use during show operation
  before setting retention rules that protect baselines, pending recovery and
  intentional backups. [Sync snapshots](../cntrl/patch_chooser/setup_sync.py)
- **Scrolling fringe.** Reproduce the leftward artifact on current firmware.
  [Investigation](scrolling-bug.md)
- **Language switch during a physical display transfer.** Verify the on-pedal
  redraw and DMA timing. The host sanitizer test covers switching during an
  unfinished redraw and with rendered pixels still queued.
  [Native language test](../test/test_languages.py)
