# Change a switch between verse and chorus

Imagine starting a verse on Piano and pressing A for a softer accompaniment. In the chorus you want Flute, and the same switch should make it louder. A **scene** combines the sound you hear on entry with the actions available while you play that part.

## Try a scene in Browser

Make a copy of [show.toml](patches.md) called `scenes.toml`. Start with the original version containing just the font, instrument and Live list. Add the following at the end of the file, immediately after the `Live` line. This puts a second list called Parts under `[patch_lists]`.

```toml
Parts = ['verse', 'chorus']

[patches.verse]
patches = [{program = 1}]
scene = {A = 'soft'}

[patches.chorus]
patches = [{program = 2}]
scene = {A = 'loud'}

[patches.soft]
controller = 7
value = 80

[patches.loud]
controller = 7
value = 110
```

```sh
cntrl emulate scenes.toml
```

1. Press **E** to reach Parts. Use **B** to highlight verse and **A** to enter it. The scene takes over the displays and sends program 1.
2. Press **A** again. Now it runs `soft`. Look for `b0 07 50` in **MIDI and errors**. That’s controller 7 with value 80.
3. Press **F** to return to the list. Choose chorus with **B**, enter with **A** and press **A** again. You should see `c0 01` followed by `b0 07 6e`, program 2 followed by volume 110.

## Read the two actions

The `patches` line runs when you enter the scene. The `scene` line assigns a switch to another named patch. If you skip the second press of A, the scene leaves the volume alone.

For a fixed running order, [make a song and setlist](songs.md). You can also [put a recorder on B](midi-files.md).
