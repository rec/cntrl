# Arpeggiate a chord

An arpeggiator takes a chord you hold and plays its notes one after another in time. Try C, E and G together to hear the difference.

Connect a keyboard to DIN In and a sound module to DIN Out. Set both instruments to channel 1. Add this to [show.toml](patches.md) and [copy it to the pedal](setup-sync.md).

```toml
[page_settings.arpeggiator]
inputs = ['din']
channels = [1]
outputs = ['din']
```

Set a steady beat on the [Time page](midi-clock.md). Press **F** until you see **Arpeggiator**, press **B** to switch it on and hold the chord. The notes should repeat in time. Press **B** again to hear the held notes together.

In the same table, set `rhythm = {step = 1}` to play one step per beat. For a fraction of a beat, use a string such as `rhythm = {step = '1/4 beat'}`. Use `gate = 1` for notes that last the full step, or a fraction such as `gate = '1/2'` for shorter notes.

For walk selection, `prob_up` and `prob_down` accept integers and fraction strings. Use `selection = {kind = 'walk', prob_up = 1, prob_down = 0}` to always choose the upward direction. The two probabilities must be nonnegative and total at most one.

## Play a recorded line

Add `mode = 'mono'` to the same table. Copy the change, start the clock and press **A** to record on the next beat. Play a line, then press **A** again to finish. Playback follows the beat.

Press **B** to stop or restart the saved phrase. Canceling a new recording keeps the previous phrase.
