# Step through a song with one switch

Once you know the order of your [scenes](control-bindings.md), you can play a whole show without looking for the next sound. A **song** puts scenes in order. A **setlist** puts songs in order.

## Learn a patch on the pedal

Start with a setup that has the synth's MIDI channel and
[bank mappings](how-to-model-a-synth.md#write-the-instrument-file). Connect the
synth's MIDI Out to the pedal's MIDI In and the pedal's MIDI Out to the synth's
MIDI In. Enable transmission of Bank Select and Program Change on the synth.

1. Open **Songs and setlists** and choose **Learn Patch**. Select a sound on
   the synth. The pedal shows the bank and program it heard.
2. Press **C** for **Save to...**. Choose **New song**, **New patch list**, or
   the name of an existing Browser patch list. Confirm the name for a new
   song or list. Press **F** to cancel before saving.
3. A new song opens at its first scene. To learn another scene after the
   current one, press **D** in **Edit steps**. Use **Setlists → New setlist**
   to put the songs in playing order.

Browser saves append the learned patch to the selected list and save a
revision of the active setup. Appending to an automatically populated list
keeps its current entries and makes the list explicit when exported.

## Read the example

Open `examples/browser/scenes.toml` in the CNTRL repository. It uses the same
verse and chorus as the scene lesson. Look near the end of the song library.

```toml
[[songs]]
name = 'First Light'
patches = ['verse', 'chorus', 'verse']

[[setlists]]
name = 'Evening'
songs = ['First Light']
```

The two verses share one definition. Change the volume in `[patches.soft]`
once and both verses will use it. To add a song to your State, assign its
steps using patches you have already defined. For example, after loading
the library below, try `cntrl --offline song.Reprise = '{patches = ["chorus", "verse"]}'`.

## Load the library

Copy `scenes.toml` into your project folder. Use a project with an active
setup, such as the one from [the two-sound lesson](setup-sync.md).

```sh
cntrl --offline project.configs.song += scenes.toml
```

Connect a [pedal running CNTRL](firmware.md) by USB. If it has work you want
to keep, [bring its changes into the project](sync.md) before copying.

```sh
cntrl project copy
```

Review the changes before confirming. The copy replaces the whole State,
including the setups, song library and preferences.

## Perform Evening

Press **F** to reach **Songs and setlists** and **C** to open it. Use **A/B** to browse and **C** to confirm. Choose **Perform setlist** and **Evening**.

Look for **First Light**. In the first verse, **A** sets volume to 80. Click **F** to advance to the chorus. Now **A** sets it to 110. Click **F** for the last verse or double-click it to go back a step. Hold **F** to browse tools without advancing the song.
