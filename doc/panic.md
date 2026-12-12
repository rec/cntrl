# Stop stuck notes

Open **Panic** and tap Confirm. This stops file and loop playback, silences notes and resets controllers on every available MIDI output and channel. Opening the page alone sends nothing.

If a note still sounds, hold Confirm through **All off** until **Notes off** appears. This sends individual note releases. Let go when the instrument is quiet. Restart playback manually when ready.

For a custom [page cycle](pages.md), include `'silence'` in a region and add this page.

```toml
[pages.silence]
type = 'panic'
```
