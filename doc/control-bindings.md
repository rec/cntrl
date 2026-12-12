# Play songs and scenes

A scene assigns actions to switches. A song steps through scenes in order. A setlist orders the songs.

```sh
cntrl songs new song.toml --scenes Verse Chorus Verse
```

Edit the two scene definitions in `song.toml`. Both visits to Verse use the same definition. For example, with one instrument on channel 1, use this pattern to select program 1 on entry and raise the volume when you press A.

```toml
[patches.verse]
patches = [{program = 1}]
scene = {A = 'boost'}

[patches.boost]
controller = 7
value = 110
```

For a complete song and setlist, see [the First Light example](https://github.com/rec/cntrl/blob/main/examples/browser/scenes.toml).

## Perform

Open **Songs and setlists** and choose a song or set. With the default six-switch layout, click F to advance or double-click F to go back. Hold F to browse tools. **Inspect Scene** in **Settings** shows the current assignments without playing them.

To save the pedal’s library before copying a new one, use a fresh directory. Replace `COM4` with your port and `target.toml` with the [controller target path](setup-sync.md).

```sh
cntrl songs download saved-songs --port COM4
cntrl songs copy song.toml --port COM4 --target target.toml
```

Use `--overwrite` only if you intend to replace an existing library. See [recording a take](midi-files.md).
