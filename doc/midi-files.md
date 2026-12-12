# Record and play MIDI files

In the [Verse scene](control-bindings.md), replace the `scene` line with `scene = {A = 'boost', B = 'take'}`. Add this patch to put the recorder on B.

```toml
[patches.take]
operation = 'midi-recorder'
```

With one switch, hold to open **Commands**, tap to move, double-tap to select and hold to close. Choose **Record file**. Tap once to start recording and again to finish. Choose **Play file** and **Latest** to hear the result.

## Play a named file

Place `intro.mid` beside the setup file. Add this patch to the setup and put `'intro'` in a patch list.

```toml
[patches.intro]
operation = 'play-midi-file'
filename = 'intro.mid'
```

Stop recording and playback before [copying the setup](setup-sync.md). The copy includes the referenced file. Use a unique filename for each different recording.

For beat-aligned overdubs, use [Loop](midi-looper.md).
