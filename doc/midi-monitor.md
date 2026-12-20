# Check MIDI traffic

If the keyboard is silent, find out where the note stops. **MIDI Monitor** shows messages passing through the pedal.

Connect a keyboard and sound module as in [Route MIDI](midi-processing.md). Press **F** to reach **MIDI Monitor** on the default [pedal layout](pages.md). Play and release one note. Each message takes one row with a port icon, a message-type icon, and its values. Note rows show note number and velocity, then the channel. CC rows show controller number and value, then the channel.

The circular icon identifies the port. DIN shows five pins, TRS shows two concentric circles, **H** is USB Host, and **D** is USB Device. In the combined view, `>` marks an outgoing message.

Press **C** to freeze the display. Use **A** and **B** to browse recent messages. Press **C** again to resume. Music continues while the display is frozen.

If you use a custom [page cycle](pages.md), add this page and include `'traffic'` in the region’s list.

```toml
[pages.traffic]
type = 'midi-monitor'
```

If there’s no incoming note, check the keyboard’s MIDI output and its cable. If only the incoming note appears, check [routing](midi-processing.md). If the output appears but you hear nothing, check the instrument’s receive channel and [cable](midi-cable-test.md).
