# Assign a footswitch

Add this to a setup with a DIN output. On **Switches**, hold A to send sustain on channel 1. Release A to turn it off.

```toml
[switches.sustain]
button = 'A'
mode = 'momentary'
on = {controller = 64, value = 127, output = 'din', channel = 1}
off = {controller = 64, value = 0, output = 'din', channel = 1}
```

For a single action, omit `mode` and `off`. For a toggle, use a two-step cycle. Each press of B alternates between two volume levels.

```toml
[switches.level]
button = 'B'
mode = 'cycle'
steps = [{controller = 7, value = 60}, {controller = 7, value = 100}]
```

A cycle that follows a known MIDI value can reflect changes made from another scene. Release any switches you held while opening the page before using them.

See [auxiliary switches](auxiliary-switches.md), [counters](counters.md), [keyboard shortcuts](keyboard.md) and [relay outputs](relay-outputs.md).
