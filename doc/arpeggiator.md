# Arpeggiate a chord

Connect a keyboard to DIN In and a sound module to DIN Out. Add this to your setup to use only channel 1 from the keyboard.

```toml
[page_settings.arpeggiator]
inputs = ['din']
channels = [1]
outputs = ['din']
```

Open **Arpeggiator**, press Next to switch it on and hold a chord. Next turns it off and restores any notes still held. If you selected an external [clock](midi-clock.md), start that clock first.

## Play a recorded line

Add `mode = 'mono'` to the same table. Start the clock and press Previous to record on the next beat. Play a line, then press Previous again to finish. Playback starts on the grid.

Press Next to stop or restart the saved phrase. Canceling a new recording keeps the previous phrase.
