# Build a patch list

Save this as `show.toml`. It selects the first two programs in the instrument’s current bank.

```toml
style = {font_name = 'Arimo'}

[instruments.keys]
output = 'din'
channel = 1
programs = ['Piano', 'Flute']

[patch_lists]
Live = { instrument = 'keys' }
```

```sh
cntrl emulate show.toml
```

Arimo keeps switch labels small enough for the pedal display. Select **Live** in Browser. Choose Piano or Flute to send a Program Change. Change the names to match your instrument. CNTRL counts programs from 1.

## Choose a playing order

For a fixed order, replace the `Live` line with this one.

```toml
Live = [{name = 'Flute'}, {name = 'Piano'}]
```

To add another list interactively, run `cntrl setup add-patch-list show.toml`. Choose an instrument and optionally a tag. Recompile after changing program names or tags.

## Send several actions at once

Add this patch to the setup and put `'intro'` in a hand-picked list. One press selects the first program and sets its volume.

```toml
[patches.intro]
patches = [{program = 1}, {controller = 7, value = 90}]
```

See [instrument files](instrument-definitions.md), [switch assignments](momentary-latched.md), [display styles](formatting.md) and [shared defaults](global-config.md).
