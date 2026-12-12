# Set the tempo

The arpeggiator and looper need a beat to follow. You can set it with your foot or let a drum machine lead.

## Tap the beat

On the [default layout](pages.md), press **F** until you see **Time**. Tap **C** twice. A half-second between taps gives about 120 beats per minute. Tap again to refine the tempo or hold **C** to clear it.

## Follow a drum machine

Connect its MIDI Out to the pedal’s MIDI In and enable MIDI Clock on the drum machine. Start it and use **E** on Time to select the matching input, DIN or TRS. The selected source has a green outline.

## Send clock to an instrument

To make a synth follow the same beat, connect it to DIN Out and set it to receive MIDI Clock. Add this to [show.toml](patches.md) and [copy the setup](setup-sync.md).

```toml
[page_settings]
clock_outputs = ['din']
```

On **Time**, press **B** to turn **Send** on. Tap generates clock at your tempo. DIN and TRS forward the selected input clock. If a reading goes blank, check that the source is sending MIDI Clock.

See [arpeggiation](arpeggiator.md) and [loop recording](midi-looper.md).
