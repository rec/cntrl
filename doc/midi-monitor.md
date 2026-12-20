# Check MIDI traffic

If the keyboard is silent, find out where the note stops. **MIDI Monitor** shows messages passing through the pedal.

Connect a keyboard and sound module as in [Route MIDI](midi-processing.md). Press **F** to reach **MIDI Monitor** on the default [pedal layout](pages.md). Play and release one note. Look for an incoming row marked **I** on the keyboard port and an outgoing row marked **O** on the destination. Check the channel, message and time. An outgoing row does not confirm that the instrument received the message.

The circular icon beside an incoming row identifies the port. DIN shows the five pins, and TRS shows two concentric circles. **H** marks a device connected to the pedal’s USB Host port, and **D** marks a host connected to the pedal’s USB Device port.

Press **C** to freeze the display. Use **A** and **B** to browse recent messages. Press **C** again to resume. Music continues while the display is frozen.

If you use a custom [page cycle](pages.md), add this page and include `'traffic'` in the region’s list.

```toml
[pages.traffic]
type = 'midi-monitor'
```

If there’s no incoming note, check the keyboard’s MIDI output and its cable. If only the incoming note appears, check [routing](midi-processing.md). If the output appears but you hear nothing, check the instrument’s receive channel and [cable](midi-cable-test.md).
