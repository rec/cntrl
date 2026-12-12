# Share settings across setups

Put preferences you want in every new build in `global.toml`.

| System | Location |
| --- | --- |
| macOS | `~/Library/Application Support/cntrl/global.toml` |
| Linux | `~/.config/cntrl/global.toml` or `$XDG_CONFIG_HOME/cntrl/global.toml` |
| Windows | `%APPDATA%\cntrl\global.toml` |

For example, share an instrument file relative to that directory.

```toml
instrument_files = ['instruments/keys.toml']
```

Setup fields override shared fields. Lists replace the inherited list. Use `[]` to clear one. Recompile and copy the setup to apply file changes.

## Adjust the pedal directly

```sh
cntrl global set brightness 160
cntrl global clear brightness
```

An explicit value in a setup wins. Otherwise the pedal preference wins until you clear it, then each setup returns to its compiled default. Use `cntrl global list` to check current preferences.
