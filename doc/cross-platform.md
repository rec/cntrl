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
uv sync --no-editable
```

If you already have a checkout, run `uv sync --no-editable` once to install
the current launcher. Use [uv 0.11.20 or later](https://github.com/astral-sh/uv/releases/tag/0.11.20)
for linked Git worktrees so uv notices changes of commit.

Activate this checkout in each terminal where you want to use it.

| Shell | Command |
| --- | --- |
| Bash or Zsh | `source .venv/bin/activate` |
| PowerShell on Windows | `.venv\Scripts\Activate.ps1` |

## Open the example

```sh
cntrl emulate examples/browser/program-changes.toml
```

The first launch may take a little time. Look for **Live**, a list of three sounds. **Browser** is the part of the pedal that lets you choose from that list.

1. Click **B** until **Piano** is the next sound. Browsing lets you line up a change without interrupting the music.
2. Click **A** to send Piano. Open **MIDI and errors** and look for `c0 00`. The log shows MIDI bytes in hexadecimal. Here `c0` means Program Change on channel 1 and `00` selects the first program.
3. Click **B** to highlight Flute. Piano is still the last sound sent. Click **A** to send Flute. Look for `c0 01`, the second program.
4. Click **D** to undo that change. You should see `c0 00` again.

Silence is expected. The emulator shows MIDI messages. A connected instrument supplies the sound. [Learn how to connect one](emulator.md).

## Run the next examples

Stay in the `cntrl` directory for the examples. Next, [make your own list of sounds](patches.md).

## Which version am I running?

Both `cntrl` and `cntrl-desktop` use uv to pick up changes in the checkout
you activated. If you have several worktrees, activate the one you want
in each terminal. You can change to a project folder and run `cntrl` there.
Run `cntrl-desktop` to reopen your previous desktop session.

Run `cntrl version` or choose **Pedal → Check Compatibility…** in the
desktop app. Both show the installed version, the checkout path and
revision, and the firmware revision and State transfer compatibility of
each connected pedal. Use `cntrl version --local` to skip USB entirely.
The report also shows the [last verified native emulator](emulator.md#which-firmware-am-i-previewing)
for the activated checkout.

The version command skips the automatic refresh so you can see a mismatch.
Run `cntrl --help` to refresh, then check again. Matching Git revisions
don’t tell you whether there are uncommitted edits.

Standalone installations work independently of a checkout. When installing
CNTRL as a standalone tool, select the `emulator` extra for the desktop app.

## Can I copy this State?

Different Git revisions can work together. The check compares the setup
schema and storage format and checks support for setups, bundles, songs
and device preferences. A compatible result still leaves project-specific
checks such as controller model and available space to the copy operation.

If a pedal reports an older setup schema, back it up before updating its
firmware. If the pedal is newer, update your checkout and refresh the
installation. An unavailable result means the app couldn't verify
compatibility. Check the USB connection and close other programs using
the pedal, then check again.

Copy to Pedal checks again before sending files. A narrower transfer
can still work if the missing feature isn't needed. You can still
[back up the pedal](backup.md) or read its data with the usual file checks.
