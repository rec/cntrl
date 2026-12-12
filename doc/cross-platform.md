# Try your first setup

Install [uv](https://docs.astral.sh/uv/), Git and a C++17 compiler. Use Xcode Command Line Tools on macOS, G++ on Linux or a Visual Studio developer shell on Windows. On Linux, install the ALSA and udev development packages and pkg-config.

```sh
git clone git@github.com:rec/cntrl.git
cd cntrl
uv sync --frozen --extra emulator --no-editable
uv run --no-sync cntrl emulate examples/browser/program-changes.toml
```

In Browser, select Piano, then Flute. Watch the MIDI log for a Program Change on channel 1. No pedal or synthesizer is required.

The guides use `cntrl` for brevity. Run commands from the checkout with `uv run --no-sync` before `cntrl`, or activate the environment first. Use `source .venv/bin/activate` in Bash or Zsh, or `.venv\Scripts\Activate.ps1` in PowerShell.

Next, [try the controls](emulator.md), [write your own setup](patches.md) or [install the firmware](firmware.md).
