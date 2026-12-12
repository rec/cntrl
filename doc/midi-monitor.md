# Check MIDI traffic

Open **MIDI Monitor** and play one note. Look for an incoming row marked **I** on the keyboard port and an outgoing row marked **O** on the destination. Check the channel, message and time. An outgoing row does not confirm that the instrument received the message.

Press Confirm to freeze the display. Use Previous and Next to browse recent messages. Press Confirm again to resume. Music continues while the display is frozen.

If you use a custom [page cycle](pages.md), add this page and include `'traffic'` in the region’s list.

```toml
[pages.traffic]
type = 'midi-monitor'
```

If only the incoming note appears, check [routing](midi-processing.md). If the output appears but you hear nothing, check the instrument’s receive channel and [cable](midi-cable-test.md).
