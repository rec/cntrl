# Route MIDI between ports

Connect a keyboard to DIN In and a sound module to TRS Out. Add this to the setup to send the keyboard to the module.

```toml
[midi]
keys = {from = 'din', to = 'trs'}
```

Use the endpoint names in your controller target. For a delayed harmony, replace the `keys` line with this route.

```toml
keys = {
    from = 'din',
    via = [{transpose = 7}, {delay = '250 ms'}],
    to = 'trs',
}
```

The order of operations matters. Here each note moves up seven semitones before the delay.

An explicit `[midi]` table replaces normal system forwarding. An empty table disables it. Patch routes run in addition to the system routes. Check for duplicate paths if notes sound twice.

See [controller pickup](pickup.md), [automatic modulation](lfos.md) and [USB forwarding](midi-interface.md).
