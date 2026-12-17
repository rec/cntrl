# Play two songs with a Roland FANTOM-07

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
channel, change `channel` under `[instruments.fantom]` in `songs.toml` to match.

Use a pedal running CNTRL with **Songs and setlists** in its setup. From
the CNTRL project directory, back up its current song library and copy the
example. These commands use the MC6 Pro target and a Windows port as an
example. Substitute [your serial port and target](../../../../doc/setup-sync.md).

```sh
cntrl songs download saved-songs --port COM4
cntrl songs copy cntrl/maker/roland/fantom-07/songs.toml --port COM4 --target cntrl/maker/morningstar/mc/distribution/target.toml
```

If the copy reports an existing library, check your backup before repeating
the copy with `--overwrite`. That replaces the song library on the pedal.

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
