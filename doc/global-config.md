# Share settings across setups

If three setups use the same keyboard, you can name its file once. CNTRL reads `global.toml` on your computer when preparing each setup. A pedal preference, by contrast, travels with the pedal.

## Share an instrument on this computer

Create a plain text file called `global.toml` in the location for your system.

| System | Location |
| --- | --- |
| macOS | `~/Library/Application Support/cntrl/global.toml` |
| Linux | `~/.config/cntrl/global.toml` or `$XDG_CONFIG_HOME/cntrl/global.toml` |
| Windows | `%APPDATA%\cntrl\global.toml` |

Create an `instruments` folder beside `global.toml` and put [keys.toml](instrument-definitions.md) inside it. In `global.toml`, add the following line.

```toml
instrument_files = ['instruments/keys.toml']
```

In a copy of [show.toml](patches.md), remove the entire `[instruments.keys]` section. Leave the Live list in place. Reopen the preview. It should now pick up the names from the shared file. [Copy the setup](setup-sync.md) to apply the change on the pedal.

If a setup supplies its own `instrument_files`, that list replaces the shared one. Use `instrument_files = []` to ignore the shared list.

## Adjust the pedal directly

Connect the pedal over USB. Try the first command to set display brightness for setups without their own brightness setting. Use the second to return to the values saved with the setups.

```sh
cntrl global set brightness 160
cntrl global clear brightness
```

An explicit value in a setup wins. Otherwise the pedal preference wins until you clear it, then each setup returns to its compiled default. Use `cntrl global list` to check current preferences.
