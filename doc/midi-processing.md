# Route MIDI between ports

A patch sends a message when you select it. A **route** handles messages arriving while you play. For example, you can have every note from a keyboard play a second instrument.

Connect the keyboard’s MIDI Out to the pedal’s DIN In. Connect the pedal’s TRS Out to the module’s MIDI In. Set the module to receive on the channel the keyboard sends. Add this to the end of [show.toml](patches.md).

```toml
[midi]
keys = {from = 'din', to = 'trs'}
```

Here `keys` names the route. `from` and `to` name ports on the pedal. [Copy the setup](setup-sync.md) and play one note. You should hear the module play it at the same pitch. Check [MIDI Monitor](midi-monitor.md) for both the incoming and outgoing note.

To hear the module answer a fifth higher a quarter of a second later, replace the `keys` line with this route.

```toml
keys = {
    from = 'din',
    via = [{transpose = 7}, {delay = '250 ms'}],
    to = 'trs',
}
```

Read `via` from left to right. CNTRL transposes the note seven semitones and then delays it. Keep the keyboard’s own sound on to hear both parts.

An explicit `[midi]` table replaces normal system forwarding. An empty table disables it. Patch routes run in addition to the system routes. Check for duplicate paths if notes sound twice.

See [controller pickup](pickup.md), [automatic modulation](lfos.md) and [USB forwarding](midi-interface.md).
