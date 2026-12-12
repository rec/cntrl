# Add vibrato to a patch

This patch bends pitch up and down five times per second on DIN channel 1. Add it to a [patch list](patches.md) and select it while playing a sustained note.

```toml
[patches.vibrato.midi.bend]
to = 'din'
generate = {lfo = {
    target = {type = 'pitch-bend', channel = 1},
    shape = 'sine',
    range = [-512, 512],
    period = '200 ms',
    off = {action = 'value', value = 0},
}}
```

Decrease the range for a gentler effect. Increase the period to slow it down. Check your instrument’s pitch-bend range if it sounds too wide.

Selecting another patch stops the modulation and returns pitch bend to center.
