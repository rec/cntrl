# Open CNTRL issues

- **Replay recording growth.** Recording is off by default. Long live captures
  can still grow with input traffic. Measure sustained input and define a
  retention or streaming policy. [Replay recording](../doc/emulator.md#deterministic-replay)
- **Keyboard overflow.** Verify the on-pedal warning with a USB keyboard under
  concurrent SD and display load. A native regression covers the warning.
- **Release licensing and vendor image retention.** Establish a first-party
  license and resolve the stock cache retention policy before publishing.
  [Package metadata](../pyproject.toml) · [Firmware release](firmware-distribution.md)
- **Setup snapshot growth.** Measure project disk use during show operation
  before setting retention rules that protect baselines, pending recovery and
  intentional backups. [Sync snapshots](../cntrl/patch_chooser/setup_sync.py)
- **Scrolling fringe.** Reproduce the leftward artifact on current firmware.
  [Investigation](scrolling-bug.md)
- **Language-pack lifetime.** Verify that pending draws cannot borrow a released
  pack across language changes. Use a sanitizer check on the host and verify
  display DMA on the pedal. [Language activation](../firmware/include/cntrl/ui/languages.h)
