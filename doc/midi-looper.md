# Loop a phrase

A loop is a phrase that repeats while you play over it. Start with a simple four-beat bass line. You’ll use the recorder switch for every step.

1. Set the [tempo](midi-clock.md) and open the verse with the [recorder on B](midi-files.md).
2. Hold **B** to open **Commands**. Tap to reach **Loop** and double-tap to select it.
3. Tap **B** to get ready. Recording starts on the next beat. Play four beats and tap again to finish. The first take sets the length of every repeat.

Double-tap to play or stop. An overdub adds a layer on top of the original. To record one, tap during forward playback and again to finish. Overdubs start and end at loop boundaries. **Undo overdub** removes the most recent completed layer.

## Keep the loop

Hold to open **Commands** and select **Save loop** before changing setups. Stop cancels unfinished work but keeps the last completed loop. After losing an external clock, restore it and select Play again.

To record only channel 1 from DIN In, add this to your setup.

```toml
[page_settings.looper]
inputs = ['din']
channels = [1]
```

## Let one switch follow the loop

Suppose you want **A** to record, finish the take, stop playback and start
playback again. You also want it to work if you stopped the loop somewhere
else. A multistate with a `source` checks what the looper is doing each time
you press the switch.

Keep the `[page_settings.looper]` table above and add these tables to your
setup. Use a free switch on the [Switches page](momentary-latched.md).

```toml
[multistates.phrase]
source = 'looper'

[multistates.phrase.transitions]
empty = {operation = 'midi-looper', action = 'record'}
recording = {operation = 'midi-looper', action = 'finish-take'}
playing = {operation = 'midi-looper', action = 'play-stop'}
stopped = {operation = 'midi-looper', action = 'play-stop'}

[switches.phrase]
button = 'A'
mode = 'cycle'
steps = 'phrase'
```

Set the tempo and open Switches. Press **A** and wait for **Recording**.
Play a few beats, then press **A** to finish the take. Once you see
**Playing**, press **A** to stop. If another control starts the loop again,
**A** will stop it.

Each entry in `transitions` can also name a patch. An omitted state runs
no action. For example, another tap while waiting for the first beat
(`armed`) does nothing. A MIDI trigger on the switch uses the same table.
Other switches and scenes can use `steps = 'phrase'` or define their own
transitions for the same looper. Inspect shows the live state.

The looper states are `empty`, `armed`, `recording`, `closing`, `playing`,
`overdub_armed`, `overdubbing`, `preparing`, `stopped`, `launching`,
`undo_pending`, `loading` and `saving`.

For the [MIDI file recorder](midi-files.md), use `source = 'recorder'`.
Its states are `ready`, `recording` and `failed`. For example, use
`ready = {operation = 'record-midi-file'}` and
`recording = {operation = 'finish-midi-file'}` to start and finish a file.
