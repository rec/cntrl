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

Keep this original two-sound setup handy. Start each of the following lessons from a separate copy so their switch assignments don’t overlap.

Next, [assign a switch to sustain](momentary-latched.md) or [play a song in order](control-bindings.md). For a larger rig, see [instrument files](instrument-definitions.md), [shared settings](global-config.md) and [display styles](formatting.md).
