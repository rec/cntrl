# Set the tempo

Open **Time** and tap Confirm twice. Tap again to refine the tempo or hold Confirm to clear it. To follow an external clock, start the source and use Next Section to select DIN or TRS. The selected source has a green outline.

## Send clock to an instrument

Add the destination to your setup.

```toml
[page_settings]
clock_outputs = ['din']
```

On **Time**, press Next to turn **Send** on. Tap generates clock at your tempo. DIN and TRS forward the selected input clock. If a reading goes blank, check that the source is sending MIDI Clock.

See [arpeggiation](arpeggiator.md) and [loop recording](midi-looper.md).
