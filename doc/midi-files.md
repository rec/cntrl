# MIDI file patches

For beat-synchronized live capture, overdub and Undo, use the
[live MIDI looper](midi-looper.md).

## Recorder Scenes

The `midi-recorder` patch combines live looping, recording to a MIDI file and
file playback. Assign it to one switch in a Scene. CNTRL adds the other
switches for you and enables the looper with its existing settings or defaults.

```toml
[patches.take]
operation = 'midi-recorder'

[patches.verse.scene]
a = 'take'
```

For Mono Arp playback, set `mode = 'mono'` under
`[page_settings.arpeggiator]`. Its channel filter, outputs, selection, grid and
gate apply to both MIDI files and recorded loops. Chord notes occupy individual
steps in source order, with simultaneous notes in separate MIDI tracks ordered
by track. Note velocities and expression follow their notes onto the new grid.
Start the shared MIDI clock to hear the arpeggio.

In Commands, choose **Use Mono Arp**. Play file now arpeggiates the selected
file or Latest. Choose **Use original timing** to return to regular file
playback. To arpeggiate a live take, stop the loop and choose
**Arpeggiate loop**. Use **Stop Mono Arp** to stop it. Both arpeggios repeat
until stopped, and the original file or loop remains available for regular
playback.

In Loop, tap to record and finish a take or overdub, double-tap to play or
stop, and hold to open Commands. In Commands, tap to advance, double-tap
to select and hold to close. A one-switch tap waits up to 300 ms after release
for a possible second tap. If you need to close takes near a beat, give the
recorder a second switch. The primary action then fires on press, and holding
the second switch opens Commands.

With three switches, Commands gets its own switch. A fourth, fifth and sixth
give Undo overdub, Toggle direction and Save loop their own switches. Commands
provides the same operations at every size. Use it to change jobs, choose a MIDI
file or Latest, and confirm Clear or Load. In Record file, the primary control
starts or finishes the file and secondary plays Latest. In Play file, primary
plays or stops the selected file and secondary starts a new recording while
idle. An explicitly stopped loop stays in memory while you work with files.

Switches fill windows in pairs, starting in the anchor's row. On a controller
with A/B/C below D/E/F, six switches from `c = 'take'` are C, F, B, E, A, D.
Set `switches = 6` on the patch for that layout. From the middle window, also
set `extend = 'left'` or `'right'` when the patch needs a second window. The
whole footprint must be free. Browser keeps Back, so use a smaller
footprint there. Song navigation also keeps its configured switches.
For a one-Scene song on a six-switch controller, set `song_navigation = false`
on the Scene to give the recorder all six switches. The usual song controls
still enter the Scene. On the MC6 Pro, C+F still opens Settings during the Scene.

Use the playback and recording fields below on `midi-recorder` to configure
the respective jobs. A named `filename` is the initial playback selection.
The [looper settings](midi-looper.md) configure the Loop job.

## Standalone file actions

Store MIDI files in `/cntrl/midi/` on the SD card. Playback accepts Standard MIDI
Files types 0 and 1, merges simultaneous tracks, and follows tempo changes.
Both ticks-per-quarter-note and SMPTE timing divisions are supported.

`cntrl setup copy` uploads explicitly referenced playback and looper-load files
to that directory, including file sources in MIDI streams and referenced
companion setups. Put each file beside the source document that declares its
`filename`. Composed documents retain their own source directories. Files with
the same pedal filename must have identical bytes; filenames differing only in
case are rejected so the collection behaves consistently across filesystems.

The host checks all referenced source files before opening USB. Files already
on the pedal with identical contents are reused. Replacing different contents
requires the existing `--overwrite`/`-o` flag. File uploads are staged, checked
and read back before the setup bundle is sent. A failed transfer does not
establish a synchronization baseline. Setup snapshots and backups retain these
MIDI files too; backup restore uploads them before restoring setups.

If an overwrite commits but the pedal cannot delete the previous copy, CNTRL
reports cleanup pending and verifies the new file by reading it back. A later
access tries to remove the previous copy again. A further overwrite requires
that cleanup to succeed first.

This requires firmware with the named MIDI-file transfer handler. A CLI update
alone cannot add that handler to an already flashed pedal. Active MIDI file
playback, recording or stream readers must stop before transferring these files.
The `.cntrl-` filename prefix is reserved for playback indexes, transfer staging and recovery.

```toml
[patches.play]
operation = 'play-midi-file'
filename = '255-3.mid'
outputs = ['din', 'trs']
loops = 1
pre_delay = 0
post_delay = 0
speed = 1.0
reverse = false
transpose = 0
output_channel = 5

[patches.record]
operation = 'record-midi-file'
channels = [1, 2, 3]
inputs = ['din', 'trs', 'usb-device', 'usb-host']
```

`filename` defaults to the empty string, selecting the most recently completed
recording. It is a basename within the fixed directory. `outputs` defaults to
`['din']` and accepts the target's enabled MIDI output names. All selected
outputs receive the same events. One file can play at a time.
An empty filename is a runtime selection and does not cause a host file upload.

`transpose` shifts notes by semitones from -127 to 127 and defaults to 0.
Notes shifted outside the MIDI range are skipped. `output_channel` sends
channel messages to one MIDI channel from 1 to 16. Omit it to preserve the
source channels. Both fields also apply to the Recorder's file playback and
to MIDI file sources in MIDI streams. When the Recorder arpeggiates a file,
its transpose adds to the arpeggiator's transpose, and a specified file output
channel takes precedence over the arpeggiator's output channel.

`loops` defaults to 1; 0 repeats indefinitely. `pre_delay` and `post_delay` are
nonnegative integer seconds, applied before and after each pass. Unit strings
such as `'2 seconds'` are also accepted. The post-delay starts after the file's
end time and local delivery of its final events. `speed` is a positive multiplier
for the MIDI timeline; the delays use wall-clock seconds.

Reverse playback mirrors event times over the complete file duration and
exchanges Note On and Note Off, including zero-velocity Note On releases. Each
reversed release uses its matched original Note On velocity. Unmatched releases
have no onset to reverse and are skipped. Notes still held at the file end
receive a matching release there, so they also play when reversed.
Sustain, portamento, sostenuto, soft pedal, legato and hold-2 switches (CC 64–69)
restore their previous values at each mirrored event, independently per channel
and controller. Their initial value is assumed to be 0 (off). This preserves
repeated presses and intermediate pedal values. Controls still held at the file
end are activated at the beginning of reverse playback and released at their
mirrored original onset. Other control changes retain their original values.
SysEx messages retain their byte order,
including messages stored in several continuation events. Transposition applies
to note numbers and polyphonic pressure; notes outside 0–127 are skipped.

Playback occupies its invoking patch until all passes and delays finish. Normal
patch cancellation releases its outstanding notes, turns off CC 64–69 switches
held by the file, and terminates any open SysEx. Held notes and
pedals are also released at each pass end.
A momentary switch or a cycle with a stop step provides cancellation for an indefinitely looping
On patch through its usual release or Off action, for example:

```toml
[switches.loop]
button = 'A'
mode = 'momentary'
on = {operation = 'play-midi-file', loops = 0}
off = {patches = []}
```

Each invocation of `record-midi-file` toggles recording. Use
`finish-midi-file` to close an active file recording explicitly. A request
while the file recorder is idle is rejected. Channels default to all
16 and inputs default to all four available input types. Recording observes
input independently of MIDI forwarding. Channel messages obey the channel
filter; SysEx and system messages have no channel and obey the input filter.
Supported system-common and real-time messages, including Clock, Start,
Continue, and Stop, are retained as SMF escape events. A file containing MIDI Clock
owns clock delivery on its selected outputs while active. The internal generator
and forwarded clock are suppressed there. Start the internal generator again
after playback if it should resume on those outputs.

Recordings use SMF type 0 at 1000 ticks per quarter note and a fixed 60 BPM tempo,
giving millisecond timestamps. Names are `{Starts}-{recording_count}.mid`.
`Starts` is the existing durable startup counter, and the recording count starts
at 1 each restart. The third recording during startup 255 is `255-3.mid`.
Existing files are opened with exclusive creation. A recording becomes the
latest file after successful finalization and synchronization. Startup scans
completed recordings to recover the latest filename; unfinished files are
excluded. Input or storage overload reports an error and leaves that recording
unfinished.

Playback prepares a temporary `.cntrl-playback-index` in the same directory, with one
32-byte record per event. This supports seeking backward while keeping only
track heads, active notes and CC 64–69 values in RAM. Preparation and playback
advance in bounded polling steps. Record input is queued with timestamps and drained outside the
input-reading loop. Concurrent input streams are serialized around SysEx
messages; deferred channel events follow the complete message. An unfinished
SysEx is closed when recording stops. During a playback SysEx message, ordinary bridge traffic on
its selected outputs waits until the message ends; real-time messages can pass.

Native tests cover scheduling, tempo maps, reverse velocity, transposition,
multiple outputs, backpressure, loops, cancellation, SysEx, timer rollover,
recording filters and record/playback round trips. Physical SD latency and MIDI
wire timing require hardware qualification.
