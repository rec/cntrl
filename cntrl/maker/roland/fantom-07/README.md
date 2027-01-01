# Use a Roland FANTOM-07 with CNTRL

If you select songs on the keyboard and play the parts from the pedal, start
with the [two-song rehearsal setup](rehearsal/README.md).

## Browse Scenes and Tones by name

Scene and Tone names and tags are in [instruments.toml](instruments.toml).
Each bank is an array in MIDI program order, starting at program 1. Leave
an empty slot as `{}` to keep the following program numbers in place.
The `tags` tables group programs by name. When a name is used for several
programs and only some belong to a tag, the `slots` list gives their bank
and program numbers.
The Scene `bank_map` lists the four Scene bank addresses. Tone bank keys
pack both Bank Select bytes using `bank_encoding = 'msb-lsb'`.
When importing the catalogue into your own setup, give each instrument alias
an `output` and `channel` that match your rig.

Download Roland's [FANTOM-06/07/08 Sound List](https://static.roland.com/assets/media/pdf/FANTOM-06_07_08_SoundList_multi01_W.pdf)
and install `pdftotext` from Poppler or Xpdf. From the CNTRL checkout, run:

```sh
cntrl import --target-dir cntrl/maker/roland/fantom-07 -- SoundList.pdf --output fantom --scene-lists Pulsating --tone-lists 'Synth PolyKey'
```

Use catalogue tags with `--scene-lists` and `--tone-lists`. The `E.Piano` Tone
tag includes both factory electric-piano categories. To make a list in your
own project, set the instrument alias and tag. For example, with a setup
named `Live` and a Tone instrument named `fantom07-tones`, use
`cntrl --offline setup.Live.patch_lists.Pianos = '{instrument = "fantom07-tones", tag = "E.Piano"}'`.

Preview the generated example with `cntrl emulate fantom/setup.toml`. It
includes just the programs in the lists you selected, so you can fit the
sounds you need on the pedal. Run the import into a new folder to try
different lists.

The generated example uses the controller's DIN MIDI output, with Scenes
on channel 16 and Tones on channel 1. Set `--midi-output`, `--scene-channel`,
and `--tone-channel` to match your rig.
Unlisted Scene slots appear by address in the catalogue. You can rename
them for your own Scenes.

## Recall Scenes in song order

Use the footswitch to recall a FANTOM Scene for each part of a song. The
[example library](songs.toml) has one setlist with two songs. Each visits
both Scene banks A and B.

| Song | First part | Second part | Last part |
| --- | --- | --- | --- |
| First Light | A001 | B002 | A001 |
| River Road | B001 | A002 | B001 |

## Connect and copy

Connect the controller’s **MIDI Out** to the FANTOM’s **MIDI In** with a
5-pin DIN cable. On the FANTOM, open **Menu → System → MIDI** and check
**Scene Control Channel**. The example uses channel 16. If you use another
channel, change `channel` under `[instruments.fantom07-scenes]` in `songs.toml` to match.

Use a project for your controller with **Songs and setlists** in its active
setup. Add the example from the CNTRL checkout, using the path to `songs.toml`
from your project folder. Before copying, review any edits you want to keep
with [project sync](../../../../doc/sync.md).

```sh
cntrl --offline project.configs.song += PATH_TO_SONGS_TOML
cntrl project copy
```

Check the proposed changes before confirming. CNTRL backs up the pedal and
replaces its whole State, including its setups and song library.

## Play the set

On the MC6 Pro’s default layout, press **F** until you reach **Songs and
setlists** and press **C** to open it. Choose **Setlists**, then
**FANTOM Rehearsal**. Click **F** to step through the parts and double-click
**F** to go back. Check the FANTOM’s Scene screen as you go. The first three
steps should recall **A001**, **B002**, and **A001**. The next click ends
**First Light**. Click again to start **River Road** and recall **B001**.

To use your own sounds, edit the four patches or change the patch names listed
in each song. The number in the FANTOM slot is the `program` value as written.
For example, `B002` uses `bank = 1` and `program = 2`. The shared profile sends
Bank Select MSB 85 and LSB 0 for A or 1 for B before the Program Change. See
[Roland’s FANTOM-06/07/08 Sound List](https://www.fullcompass.com/common/files/73254-FANTOM0SeriesSoundList.pdf)
for the Scene addresses.

## Learn a patch on the pedal

Add a second DIN cable from **FANTOM MIDI Out** to the pedal’s **MIDI In**.
On the FANTOM, enable **Transmit Bank Select** and **Transmit Program Change**
under **System → MIDI**.

To start a song or save a Browser patch from the FANTOM's bank map, use
[Learn Patch from the Songs and setlists menu](../../../../doc/songs.md#learn-a-patch-on-the-pedal).
To add a step to the example song, follow these steps.

1. Open **Songs and setlists → Songs**, choose **First Light**, and open
   **Edit patches**.
2. Highlight the step after which you want to add the new patch. Press
   **D** for **Learn Patch**.
3. Select a Scene on the FANTOM. For example, select **B037** and check for
   **Bank 1 / PC 37** on the pedal. Press **C** to add it or **F** to cancel.

The saved patch recalls the FANTOM Scene when you play the song. **Learn
Patch** uses the bank mappings in the selected step’s embedded setup, or the
active setup if the step provides none. This example maps banks A and B on
channel 16.
