# Rehearsal exercises

Start with the [rehearsal setup](README.md) on the pedal and **First Light**
selected from the FANTOM. **F** leaves the scene controls. From Browser,
press **F** to cycle between the configured pages. To bring back the song's
switches, return to Browser and select its Scene on the FANTOM again.

## Fade the zones and change the reverb

Hold a chord in **First Light** and press **D (Fade)**. Expression falls in
four steps on channels 1, 2 and 12. Press **E (Level)** to set their expression
back to 127. Use Receive Expression on the zones being tested. If your actual
Scene uses other receive channels, give each of those channels a CC 11
message at every step and in the Level patch.

In **River Road**, select **Verse** and press **D (Reverb)** to raise the
channel 1 zone's reverb send. Press **E (Dry)** to bring that send to zero.
Choose a tone routed to the FANTOM reverb and play to hear the difference.
If the reverb is already audible at zero,
check the tone's other sends. [Roland MIDI implementation, CC 11 and CC 91](https://static.roland.com/assets/media/pdf/FANTOM-06_07_08_MIDI_Imple_eng01_W.pdf)

## Trigger a MIDI phrase

Set zone 12 to receive channel 12 and give it a sound with a clear attack.
Press **C (Phrase)** from either song. The pedal sends four notes to zone 12
over about a second while you continue to play. Press **C** again after it
finishes to replay it. Changing to the other mapped song cancels the old
scene's file playback. For an emergency stop, open **Panic** and press **C**.
Panic affects the whole rig. [Panic](../../../../../doc/panic.md)

To try your own phrase, put a MIDI file next to the setup and change
`filename` in the Phrase patch. Give it a new filename and copy the setup
again. The patch sends the file's channel messages on channel 12, so start
with a file that has notes on a single track and contains no bank or program
changes. [MIDI file playback](../../../../../doc/midi-files.md)

The supplied file is an original four-note phrase. To regenerate it from
the source bytes, run this from the rehearsal directory.

~~~sh
xxd -r -p rehearsal-phrase.mid.txt rehearsal-phrase.mid
~~~

## Play a programmable arpeggio

On a rehearsal Scene, set zone 15 to transmit notes externally on channel
15. Enable that zone in a Keyboard Switch Group for the exercise. Keep zone
12's MIDI reception on channel 12. Set up zone 12 so it sounds on received
notes and does not also play directly from the keyboard during the exercise.
This keeps generated notes and the notes you play on separate paths.

Open **Time** and tap **C** twice at the tempo you want. Open **Arpeggiator**,
press **B** to enable it and hold C, E and G together. Expect separated
notes from zone 12. Release the chord and press **B** again to stop.
Loading the other mapped song also stops the arpeggio and releases its
generated notes. If the notes double up, check the zone
keyboard switches and look for a MIDI Thru path returning the original notes.

In the setup's arpeggiator table, try `step = '1/8 beat'` for a faster
pattern or a different `gate` for the duration of each note. Copy the
changed setup and play the same chord. [Arpeggiator settings](../../../../../doc/arpeggiator.md)

## Trace a MIDI message

With **MIDI Monitor** open, load each rehearsal Scene on the FANTOM. Look
for an **I** row for Program Change from DIN on channel 16, or the input and
channel you specified. There should be no corresponding outgoing Scene
recall. To trace a part switch while the scene controls are on screen, attach
a computer MIDI monitor to the pedal's output, or look in **MIDI and errors**
when using the emulator. Press the switch and look for the outgoing SysEx.

No incoming row points to the FANTOM's send settings, cable or pedal input.
An incoming PC with no scene change points to the mapping. Outgoing group
traffic with no audible change points to the FANTOM's receive settings,
selected pad mode or saved group. [MIDI Monitor controls](../../../../../doc/midi-monitor.md)

## Read the pedal standing up

Compare the sample's high-contrast **ArimoBold** labels with the same setup
using **Arimo** and `maximum_size = 18`. Change `font_name` and
`maximum_size` in the song's `binding_view` table, and change the setup's
`style.font_name` to match. Preview both at the pedal's size, then check
the display while standing where you normally play. The maximum size is
an upper limit and the pedal fits text to the available space. If a longer
label scrolls, give that patch a shorter `display_name` and leave its
references alone. [Display styles and font samples](../../../../../doc/formatting.md)
