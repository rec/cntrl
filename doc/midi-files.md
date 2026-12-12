# Record and play MIDI files

A MIDI recording saves the notes and controls you play. To hear it again, you need an instrument to play those notes. Connect a keyboard to DIN In and a sound module to DIN Out.

In the [verse scene](control-bindings.md), replace the `scene` line with `scene = {A = 'soft', B = 'take'}`. Add this patch to put the recorder on B.

```toml
[patches.take]
operation = 'midi-recorder'
```

[Copy the edited setup](setup-sync.md) to the pedal. In Browser, choose Parts, highlight verse and press A. A still changes the volume. Use B for the recorder. Hold B to open **Commands**, tap to move, double-tap to select and hold to close. Choose **Record file**. Tap once to start recording, play three notes and tap again to finish. Choose **Play file** and **Latest** to hear those notes again.

## Play a named file

Place `intro.mid` beside the setup file. Add `Tracks = ['intro']` just below the Live line under `[patch_lists]`. Put this patch at the end of the file.

```toml
[patches.intro]
operation = 'play-midi-file'
filename = 'intro.mid'
```

Stop recording and playback before [copying the setup](setup-sync.md). The copy includes the referenced file. Use a unique filename for each different recording. Choose Tracks with E and press A to start the file.

For beat-aligned overdubs, use [Loop](midi-looper.md).
