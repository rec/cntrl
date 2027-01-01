# Choose songs on the FANTOM-07 and play them from the MC6 Pro

Use the FANTOM's Scene Chain to select **First Light** or **River Road**. The
MC6 Pro should bring up that song's footswitches. Use those switches to change
Keyboard Switch Groups, play a short MIDI phrase, fade the zones, or change
the reverb. The two example songs are names for rehearsal copies you make on
the FANTOM.

## Set up the rehearsal rig

1. Back up your Morningstar banks with the Morningstar Editor. If the pedal is
   already running CNTRL, [back up CNTRL](../../../../../doc/backup.md) too.
   Use the [MC6 Pro installation guide](../../../morningstar/mc/firmware-distribution.md)
   to install CNTRL and to return to Morningstar firmware after rehearsal.
2. Connect FANTOM **MIDI Out** to MC6 Pro **MIDI In**, and MC6 Pro **MIDI Out**
   to FANTOM **MIDI In**. If your working rig uses USB, use its input and output
   names throughout the setup. The supplied setup uses DIN in both directions
   and disables MIDI Thru.
3. On the FANTOM, put two rehearsal copies in a Scene Chain. Use different
   Program Changes on channel 16 when the two Scenes load. The example expects
   PC 1 for First Light and PC 2 for River Road. With an existing chain, use the
   PCs you already send to your Morningstar banks. If you use the FANTOM's own
   Scene Programs, enable **Transmit Program Change** and use two different
   program numbers on the Scene Control Channel. Check what actually arrives
   using [MIDI Monitor](features.md#trace-a-midi-message).
4. Open [rehearsal.toml](rehearsal.toml) and edit the two `program_scenes`
   rows to match your port, channel and programs. A raw PC byte of `00` is
   `program = 1` in the setup. A PC byte of `01` is `program = 2`.
   If you also send Bank Select, choose PCs that are distinct on that channel.
   Keep [rehearsal-phrase.mid](rehearsal-phrase.mid) beside the TOML file.

From the CNTRL checkout, preview the setup or copy it to a pedal running
the matching CNTRL firmware.

~~~sh
cntrl emulate cntrl/maker/roland/fantom-07/rehearsal/rehearsal.toml
~~~

To copy to the pedal, open your MC6 Pro project folder. Use the path to
`rehearsal.toml` from that folder. If you have setups or songs on the pedal
that you want to keep, [import them into the project](../../../../../doc/sync.md)
before copying the whole State.

~~~sh
cntrl --offline project.configs.setup.rehearsal += PATH_TO_REHEARSAL_TOML
cntrl project copy
~~~

## Try the downloaded pack

If you received the rehearsal archive, open a terminal in its top-level
folder and install the included wheel.

~~~sh
uv tool install --reinstall ./cntrl-0.1.0-py3-none-any.whl
~~~

For a preview without a pedal or FANTOM, extract the included source archive
in the same folder. Run this replay. It sends the two example Program Changes
to the virtual pedal and presses the song switches. Look in `preview` for the
pedal display images and MIDI log. The replay uses the original DIN and
channel 16 mappings. A C++ compiler, CMake and Ninja are needed to build the
virtual pedal from source.

~~~sh
cntrl emulate cntrl/maker/roland/fantom-07/rehearsal/rehearsal.toml --source-root cntrl-0.1.0 --scenario cntrl/maker/roland/fantom-07/rehearsal/rehearsal-replay.toml --storage replay-session --output preview
~~~

Expect a group-selection SysEx for **Chorus**, four notes from **Phrase**,
another group-selection SysEx for **Bridge**, then a reverb send on channel
1. The final pedal display should show the **River Road** switches. The two
Program Changes select scenes locally and do not appear in the outgoing log.

For pedal installation, use the matching `distribution` folder. Add
`--resources distribution` to the flash command in the
[MC6 Pro installation guide](../../../morningstar/mc/firmware-distribution.md),
including when following the first-install procedure. With matching firmware
and CLI installed, add the rehearsal setup to a project and copy the State
using the same commands above.

In the emulator, you can select the scenes manually from the **Rehearsal**
list in Browser. The Browser selection procedure also works on the pedal.
Select the corresponding Scene on the FANTOM first when using this procedure
with the rig. [Browser controls](../../../../../doc/control-bindings.md) ·
[State transfer](../../../../../doc/setup-sync.md)

## Choose the song from the chain

On the pedal, start in **Browser**. Load **First Light** on the FANTOM. The
pedal should show **Verse**, **Chorus**, **Phrase**, **Fade** and **Level**.
Load **River Road** and look for **Bridge**, **Reverb** and **Dry** in place of
**Chorus**, **Fade** and **Level**. Then go back to **First Light**. Each load
should give you the matching pedal switches without sending a Scene recall
back to the FANTOM. If the switches stay the same, check that the Program
Change comes in on the port and channel named in the setup.

## Select Keyboard Switch Groups with your feet

On both rehearsal Scenes, select **Kbd Sw Group** as the pad mode and enable
**Receive Exclusive** in the FANTOM's MIDI settings. For the demo, put a
different tone in zones 1, 2 and 12, set those zones to receive on their own
channels, and save these Keyboard Switch Groups in the rehearsal Scenes.

| FANTOM Scene | A | B |
| --- | --- | --- |
| First Light | **Verse**, group 1, zone 1 | **Chorus**, group 2, zones 1 and 2 |
| River Road | **Verse**, group 1, zones 1 and 2 | **Bridge**, group 3, zones 2 and 12 |

Load one of the Scenes, press **A**, play a few notes, then repeat with **B**.
Check the group and zone indicators and listen for the additional tone. The
FANTOM's Scene name should stay the same. Press **A** to return to Verse.

The three SysEx examples use device ID `10` in hex and a group-selection
message reported for the FANTOM-0. Try them on the rehearsal copies. If a
group fails to change, use the messages from your working Morningstar
presets. In the corresponding CNTRL patch, put the message bytes in `data`
without the opening `F0` or closing `F7`. Keep the Roland checksum byte.
When capturing from the FANTOM, enable **Transmit Edit Data** and compare
against the working preset. Pressing a pad can produce several messages.
[Roland pad-mode guide](https://static.roland.com/assets/media/pdf/FANTOM-06_07_08_Reference_eng01_W.pdf#page=106) ·
[Roland DT1 format](https://static.roland.com/assets/media/pdf/FANTOM-06_07_08_MIDI_Imple_eng01_W.pdf) ·
[FANTOM-0 group-selection example](https://www.youtube.com/watch?v=ab2osYdj79g)

## Try the rest

In the web demo, choose **Connect MIDI Input**, grant MIDI access, and select
the FANTOM-07 or the interface connected to its MIDI Out. On the FANTOM,
enable **Transmit Program Change** and set the **Scene Control Channel** to
16. The demo maps Program Changes 1 and 2 to **Keyboard Layers** and **MIDI
Modulation**. It matches the channel and program number, so use two distinct
program numbers even when your Scenes are in different banks. The simulated
picker stays available and MIDI output can be connected separately.

Open [the rehearsal exercises](features.md) to try the fade, reverb, MIDI
phrase, arpeggiator, monitor and display settings. The setup runs in the
emulator and on the pedal. Verify the FANTOM's audible response and the
pedal's readability on the physical rig before using it on a gig.
