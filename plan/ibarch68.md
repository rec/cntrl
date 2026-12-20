# FANTOM-07 and MC6 Pro demo pack for ibarch68

Give ibarch68 one working example rig and a set of short guides he can try at
rehearsal. Keep song selection on the FANTOM's Scene Chain. Each song uses one
FANTOM Scene, with Keyboard Switch Groups selecting the combinations of zones
he plays in each part. Loading a FANTOM Scene should bring up the corresponding
CNTRL scene on the MC6 Pro. Once the song starts, the pedal handles the part
changes, fade, effects and any new playback features.

## Reproduce the two-way control first

**FANTOM → MC6 Pro.** Record what the FANTOM sends when each of two Scenes
loads from the chain. Record the input port, channel, Program Change byte and
any preceding Bank Select or other messages. Morningstar documents incoming
Program Change as bank selection. Confirm whether he uses that mapping or a
different message before choosing the example's receive mapping. Compare the
messages with the FANTOM's own Scene address, which CNTRL can already capture
when Learn Patch is armed. The existing example also sends Scene recalls in
the other direction. CNTRL needs a live receive binding that activates the
working CNTRL scene and its switch assignments without a pedal press. Map the
confirmed input to two existing CNTRL scenes, scope it to the relevant port and
channel, and use bank bytes only if the capture requires them. Enter the scene
without sending a FANTOM Scene recall back. [MC6 Pro MIDI implementation](https://help.morningstar.io/en/article/mc6-pro-user-manual-psevjy/) ·
[Existing FANTOM example](../cntrl/maker/roland/fantom-07/README.md)

**MC6 Pro → FANTOM.** Obtain the outgoing message or message list for two of
his working Morningstar presets, or capture it from a working rig with
permission. Roland describes a group as a saved combination of zone keyboard
switch states. Its MIDI implementation lists the stored group masks. Verify
the live group-selection message on a FANTOM-07 before publishing any bytes.
SysEx is the first path to check. CNTRL already has a SysEx output message and
named patch bindings, so try a TOML-only demo before proposing a new operation.
Check the device ID, required receive settings and full message on the wire.
Press **Verse** and **Chorus**, check the active group and zone indicators, and
play to confirm the sound changes within the same FANTOM Scene. Check a group
that includes a higher zone such as zone 12 on a rehearsal copy.
[Roland reference manual, Kbd Sw Group](https://static.roland.com/assets/media/pdf/FANTOM-06_07_08_Reference_eng01_W.pdf#page=106) ·
[Roland MIDI implementation, group masks](https://static.roland.com/assets/media/pdf/FANTOM-06_07_08_MIDI_Imple_eng01_W.pdf#page=36) ·
[CNTRL scene bindings](../doc/control-bindings.md) ·
[CNTRL MIDI message model](../cntrl/browser/models.py)

## Documents and files to ship

Use two rehearsal songs with different zone combinations and a shared set of
short pedal labels. Ship a copyable MC6 Pro setup in TOML, a short original
MIDI file and the guides alongside the program. Keep the rig-specific material
under [the FANTOM-07 directory](../cntrl/maker/roland/fantom-07/). Each guide
should give the steps, the expected display and audible result, and a way to
recover or reset the demo. Use the same files for the emulator and the pedal.

| Guide | What he tries |
| --- | --- |
| **Set up a rehearsal copy** | Use copies of two FANTOM Scenes in a rehearsal chain. Back up the Morningstar presets and link to the MC6 Pro install and return instructions. Connect MIDI in both directions. Show where to enter the capture's port, channel and song mappings, and how to preview and copy the setup. [Install and return to Morningstar firmware](../cntrl/maker/morningstar/mc/firmware-distribution.md) · [Copy a setup](../doc/setup-sync.md) |
| **Choose the song on the FANTOM** | Load either Scene in the chain and see the matching pedal labels immediately. Return to the first song and check that its controls come back. Give a manual CNTRL selection procedure for rehearsal while automatic selection is pending. |
| **Play the parts from the pedal** | Use the Verse and Chorus switches to recall the saved Keyboard Switch Groups within the current FANTOM Scene. Include a fade across the example's sounding zones and a single effect control once their messages and reset behavior are verified. Preserve his existing control gestures where practical. |
| **Trigger a MIDI phrase** | Copy the included MIDI file with the setup and start it from a named pedal switch using `play-midi-file`. Play the FANTOM normally while the phrase sounds on a designated receive zone. Demonstrate how to stop, replay and replace the file. Verify destination, channel and timing. Use the pedal's file playback for this demo. [Record and play MIDI files](../doc/midi-files.md) |
| **Play a programmable arpeggio** | Send notes from the FANTOM to CNTRL, return the arpeggio to a designated FANTOM zone and play a held chord. Change the step length, gate or note selection. Demonstrate how to enable and stop it. Verify the FANTOM Zone INT/EXT, local sound and routing settings so the intended part remains playable and returned notes do not feed the arpeggiator. [Arpeggiator](../doc/arpeggiator.md) · [MIDI routing](../doc/midi-processing.md) |
| **Trace a MIDI message** | Use MIDI Monitor to check the incoming song-selection message and outgoing part and note traffic. Show how to distinguish a missing input, missing output and an output the FANTOM does not act on. Provide a raw capture procedure if the monitor cannot show the full SysEx message. [MIDI Monitor](../doc/midi-monitor.md) |
| **Read the pedal standing up** | Compare two font and size settings with the same song and switch labels. Give a ready-to-copy higher-contrast style and show where to shorten a label that scrolls. Check it on the physical MC6 Pro at playing distance. [Display styles and font samples](../doc/formatting.md) |

## Verify before handing it over

1. Reuse the existing FANTOM example and shared firmware test harness. Test
   both captured song selections from the playing view and after visiting
   MIDI Monitor, plus an unmapped program, a wrong port or channel, and a
   repeated selection. Check the displayed scene, newly active bindings and
   absence of an outbound Scene recall. Keep Learn Patch working as before.
2. Compile the exact shipped setup and exercise its documented steps in the
   emulator. Compare MIDI output with the verified preset messages. On the
   physical rig, check group selection, fade and effects reset, playback stop,
   and arpeggiator note release. Change songs during playback and verify that
   the old phrase or arpeggio cannot continue sounding in the new Scene.
3. Use a clean rehearsal copy to follow the guides from backup through setup
   transfer, play and return to the original rig. Record the tested CNTRL,
   Morningstar and Roland firmware versions. The full demo is ready when both
   directions work on the two devices. The playback, arpeggiator, monitor and
   display guides can ship independently once their exercises pass.

## Rehearsal pack

The [FANTOM-07 rehearsal guides](../cntrl/maker/roland/fantom-07/rehearsal/README.md)
include the setup and an original MIDI phrase. The setup defaults to DIN and
channel 16 for song selection. Program Change numbers 1 and 2 are example
values. Use the actual port, channel and numbers from ibarch68's rig.
The [CNTRL scene binding](../doc/control-bindings.md#select-a-scene-from-a-keyboard)
uses the incoming Program Change and skips the scene's entry patches.

The handoff archive keeps the rehearsal folder and its linked guides at
their repository paths. Include the CNTRL wheel, the CNTRL source archive
for building the virtual pedal, and the matching MC6 Pro `distribution`
resources. The rehearsal replay injects both song selections, sends two
switch-group messages, plays the four-note phrase, and applies the River
Road reverb. Its `trace.toml` and final display images give the reader a
comparison for the physical rehearsal.

Before handing over the full pack, record the exact messages from his presets,
verify the example group selections on a FANTOM-07, and check the routing,
sound and display at playing distance. Check that changing to the other
mapped song while holding a chord stops the arpeggiator and releases its
generated notes.
