# Find a pedal page

Start in Browser to choose a patch. On the default six-switch layout, press F to cycle through tools. In a song or set, hold F to move forward through tools or click F and hold the second press to go back. Choose **Empty** to give the performance view the whole display.

Press Confirm to open **Setups**, **Songs and setlists**, **Switches** or **Settings**. Use **Settings** to adjust an instrument’s channel. Raw MIDI actions keep their own channel.

## Choose your own pages

The defaults work without a page list. To make a small custom cycle, add these tables to your setup.

```toml
[pages.sounds]
type = 'browser'

[pages.traffic]
type = 'midi-monitor'

[regions.main]
pages = ['sounds', 'traffic']
```

Include every page you want to reach in a custom cycle.

## Choose a tool

- [Read MIDI traffic](midi-monitor.md), [check a cable](midi-cable-test.md) or [stop stuck notes](panic.md)
- [Route MIDI](midi-processing.md) or [connect a computer](midi-interface.md)
- [Set the tempo](midi-clock.md), [arpeggiate notes](arpeggiator.md) or [loop a phrase](midi-looper.md)
- [Record or play a MIDI file](midi-files.md)
- [Choose a language](languages.md), [display a cue](text-messages.md) or [style labels](formatting.md)
