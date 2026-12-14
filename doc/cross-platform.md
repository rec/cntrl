# Send your first Program Change

You’ll use a picture of an MC6 Pro with clickable footswitches. The goal is to switch between two programs and see the messages a real keyboard would receive. You only need a computer.

## Install once

Install [Git](https://git-scm.com/downloads) and [uv](https://docs.astral.sh/uv/getting-started/installation/). Git downloads CNTRL and uv installs its Python dependencies, including the emulator. The emulator also needs Rust, CMake 3.21 or newer, Ninja, and a C++17 compiler.

- On macOS, install the Xcode Command Line Tools with `xcode-select --install`.
- On Linux, install G++, pkg-config and the development packages for ALSA and udev.
- On Windows, install Visual Studio Build Tools with Desktop development with C++ and use its developer shell.

Open a terminal in the folder where you want to keep CNTRL. The clone command uses [GitHub SSH access](https://docs.github.com/en/authentication/connecting-to-github-with-ssh).

```sh
git clone git@github.com:rec/cntrl.git
cd cntrl
uv sync
```

Run `uv sync` again after pulling updates that change dependencies. When
installing CNTRL as a standalone tool, select the `emulator` extra if you
want the desktop emulator.

## Open the example

```sh
uv run --no-sync cntrl emulate examples/browser/program-changes.toml
```

The first launch may take a little time. Look for **Live**, a list of three sounds. **Browser** is the part of the pedal that lets you choose from that list.

1. Click **B** until **Piano** is the next sound. Browsing lets you line up a change without interrupting the music.
2. Click **A** to send Piano. Open **MIDI and errors** and look for `c0 00`. The log shows MIDI bytes in hexadecimal. Here `c0` means Program Change on channel 1 and `00` selects the first program.
3. Click **B** to highlight Flute. Piano is still the last sound sent. Click **A** to send Flute. Look for `c0 01`, the second program.
4. Click **D** to undo that change. You should see `c0 00` again.

Silence is expected. The emulator shows MIDI messages. A connected instrument supplies the sound. [Learn how to connect one](emulator.md).

## Run the next examples

Stay in the `cntrl` directory. The guides shorten `uv run --no-sync cntrl` to `cntrl`. Either keep adding `uv run --no-sync` before `cntrl` or activate the environment once per terminal with `source .venv/bin/activate` in Bash or Zsh, or `.venv\Scripts\Activate.ps1` in PowerShell.

Next, [make your own list of sounds](patches.md).
