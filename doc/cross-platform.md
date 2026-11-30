# Host development and qualification

Use Python 3.13, Git, CMake and a native C++ compiler. Install Xcode command-line
tools on macOS, GCC/G++ on Linux, or Visual Studio C++ build tools on Windows.
Run Windows commands from the developer environment.

```sh
uv sync --frozen --group dev --extra emulator --no-editable
uv run --no-sync python -m cntrl.fonts.provision
uv run --no-sync python -m scripts.ci --profile core
```

The emulator extra supplies desktop and host MIDI dependencies. On Linux,
install `libasound2-dev`, `libudev-dev` and `pkg-config`, plus `libegl1` and
`libopengl0` for offscreen GUI tests. Provision FreeType after replacing
the environment to reproduce the committed font pixels.

Use `--profile full --target-dir PATH` for installed-wheel, target build,
and relocated export checks. Reports go in `reports/`. The
[manual CI workflow](../.github/workflows/cross-platform.yml) runs both
profiles on macOS, Linux and Windows. Enable `native_backtrace` to collect
GDB backtraces on Linux failures. See [native test commands](native-test-profiling.md)
and the [Morningstar build guide](../cntrl/maker/morningstar/mc/cross-platform.md).

For USB serial, use the appropriate `/dev/…` or `COM…` port. On Linux,
grant your account access through the serial device group or a device-specific
udev rule. Windows requires the USB serial driver and an available port.
Physical USB, reboot and MIDI timing need a connected pedal.
