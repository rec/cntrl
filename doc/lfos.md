# Add vibrato to a patch

Vibrato is a steady rise and fall in pitch. You can have the pedal send that movement while you hold a note. The repeating signal is called a low-frequency oscillator, or LFO.

In [show.toml](patches.md), add `Effects = ['vibrato']` directly below the Live line in `[patch_lists]`. Add this patch at the end of the file.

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

[Copy the setup](setup-sync.md) and connect a synth that receives pitch bend on DIN channel 1. Hold a note. Press **E** to reach Effects and **A** to start vibrato. Each cycle takes 200 milliseconds, so you should hear five pulses per second.

Decrease the range for a gentler effect. Increase the period to slow it down. Check your instrument’s pitch-bend range if it sounds too wide.

Selecting another patch stops the modulation and returns pitch bend to center.
