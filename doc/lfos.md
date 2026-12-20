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

To follow the [MIDI clock](midi-clock.md), use `period = {beats = 4}` for one cycle every four beats or `period = {beats = '1/2'}` for two cycles per beat.

Selecting another patch stops the modulation and returns pitch bend to center.

## Random shapes

The `random` and `smooth-random` shapes divide each cycle into four equal steps by default. With `period = {beats = 4}`, each step lasts one beat. The random shape holds a value for each step. Smooth random glides from one target to the next over each step.

Set `steps_per_cycle` to a whole number from 1 to 255. Use `steps_per_cycle = 1` for one target per cycle. In one-shot mode, the LFO still runs for the full period.
