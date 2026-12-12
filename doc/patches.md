# Write a setup for two sounds

In the [first lesson](cross-platform.md), you chose sounds from a list called Live. Now make your own version so you can change the names and playing order.

## Make the file

Open a plain text editor. Save the following as `show.toml` in the `cntrl` directory. TOML groups settings under headings in square brackets. Each heading starts a new group. Put settings for the whole setup, such as the display font, before the first heading.

```toml
style = {font_name = 'Arimo'}

[instruments.keys]
output = 'din'
channel = 1
programs = ['Piano', 'Flute']

[patch_lists]
Live = { instrument = 'keys' }
```

- **keys** is your nickname for the instrument. Messages go to the round DIN MIDI output on channel 1.
- **programs** names the sounds already stored on that instrument. Piano means program 1 in the current bank, Flute means program 2. Renaming Piano changes the label. The instrument still receives program 1.
- A **patch** is what the pedal does when you press Send. Here each patch sends one Program Change. The **patch list** called Live gives you one patch for each named program on keys.

## Play it

Close the previous preview. In your terminal, run the following command.

```sh
cntrl emulate show.toml
```

Press **B** to browse. This time the list wraps after Flute. Press **A** to send the highlighted sound. If your instrument numbers programs from zero, its program 0 corresponds to the first name in the list.

## Put Flute first

Suppose you want Flute first on stage but it’s still program 2. Leave `programs` alone and replace just the `Live` line.

```toml
Live = [{program = 'Flute'}, {program = 'Piano'}]
```

Save and reopen the preview. The order changes and Flute still sends the same Program Change.

## Set an instrument for a list

With several instruments, you can give a hand-picked list a default instrument.
Replace the entire `[patch_lists]` section above with this table.

```toml
[patch_lists.Live]
instrument = 'keys'
patches = [2, 1]
seed = 42
```

The numbers select programs on keys. An inline program can specify a different
instrument. The optional `seed` controls the list's automatically chosen font
and color. It also works on an automatic list such as
`Live = {instrument = 'keys', seed = 42}`.

Use `{program = 'Piano'}` to search the instrument's program names. The search
uses a regular expression, so use `{program = '^Piano$'}` for an exact match.
The string `'Piano'` always means `{patch = 'Piano'}`, a reference to a named
patch. The `name` field labels a patch.

## Give each instrument its own patches

Two instruments can both have a patch called `lead`. This example also gives
the guitar a solo patch that selects its lead sound and raises the volume.

```toml
[instruments.guitar]
output = 'din'
channel = 1

[instruments.guitar.patches]
lead = {program = 3}
boost = {controller = 7, value = 127}
solo = {patches = ['lead', 'boost']}

[instruments.keys]
output = 'din'
channel = 2

[instruments.keys.patches]
lead = {program = 7}

[patches]
duet = {patches = ['guitar.solo', 'keys.lead']}

[patch_lists.Guitar]
instrument = 'guitar'
patches = ['lead', 'solo', 'duet']

[patch_lists.Mixed]
patches = ['guitar.lead', 'keys.lead', 'duet']
```

In the Guitar list and inside the guitar's patches, CNTRL looks up a name
on the guitar first, then in the setup's `[patches]`, which inherits
[global patches](global-config.md#share-patches-across-setups).
The guitar supplies missing MIDI output and channel values. A reference to
another instrument's patch keeps that instrument's routing.

The same rule applies when you specify an instrument on a program change.
Add this setup patch to the example above and put `'verse'` in the Mixed list.

```toml
[patches.verse]
instrument = 'guitar'
program = 2

[patches.verse.bindings]
A = 'boost'
B = {instrument = 'keys', program = 4, bindings = {A = 'lead'}}
```

Select verse and press A to run `guitar.boost`. Press B to select program 4
on the keys. In that binding, A now runs `keys.lead`. The nearest
`instrument` supplies both the patch names and the default MIDI routing.
If you omit `instrument` and CNTRL infers the route from the only instrument
in a setup, that alone doesn't put its patch names in scope.

Without an instrument context, use the full name, such as `'keys.lead'`.
A bare name like `'duet'` looks only in the setup and its global defaults.
Each full name must be unique and fit in 63 UTF-8 bytes.

Keep the original two-sound setup handy. Start each of the following lessons from a separate copy so their switch assignments don’t overlap.

Next, [assign a switch to sustain](momentary-latched.md) or [play a song in order](control-bindings.md). For a larger rig, see [instrument files](instrument-definitions.md), [shared settings](global-config.md) and [display styles](formatting.md).
