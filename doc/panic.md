# Stop stuck notes

A synthesizer can keep playing after you let go of a key if it missed the note release. Turn down the volume first. Panic affects every connected instrument, so use it when you want everything to stop.

On the [default layout](pages.md), press **F** until you see **Panic**. Tap **C**. This stops file and loop playback, silences notes and resets controllers on every available MIDI output and channel. Opening the page alone sends nothing.

If a note still sounds, hold **C** through **All off** until **Notes off** appears. This sends individual note releases. Let go when the instrument is quiet. Restart playback manually when ready.

For a custom [page cycle](pages.md), include `'silence'` in a region and add this page.

```toml
[pages.silence]
type = 'panic'
```
