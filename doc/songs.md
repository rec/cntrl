# Step through a song with one switch

Once you know the order of your [scenes](control-bindings.md), you can play a whole show without looking for the next sound. A **song** puts scenes in order. A **setlist** puts songs in order.

## Read the example

Open `examples/browser/scenes.toml` in the project directory. It uses the same verse and chorus as the scene lesson. This file is a song library, which the pedal stores separately from your setup. Look near the end.

```toml
[[songs]]
name = 'First Light'
patches = ['verse', 'chorus', 'verse']

[[setlists]]
name = 'Evening'
songs = ['First Light']
```

The two verses share one definition. Change the volume in `[patches.soft]` once and both verses will use it. To write your own library from scratch, `cntrl songs new song.toml --scenes Verse Chorus Verse` creates the steps for you to fill in.

## Load the library

You need a [pedal running CNTRL](firmware.md). Use your [USB serial port and controller target](setup-sync.md) in place of `COM4` and `target.toml`. Save the existing library in a fresh directory first.

```sh
cntrl songs download saved-songs --port COM4
cntrl songs copy examples/browser/scenes.toml --port COM4 --target target.toml
```

If a library already exists, check the download before adding `--overwrite` to the copy command. That replaces the library, including your other songs.

## Perform Evening

Press **F** to reach **Songs and setlists** and **C** to open it. Use **A/B** to browse and **C** to confirm. Choose **Perform setlist** and **Evening**.

Look for **First Light**. In the first verse, **A** sets volume to 80. Click **F** to advance to the chorus. Now **A** sets it to 110. Click **F** for the last verse or double-click it to go back a step. Hold **F** to browse tools without advancing the song.
