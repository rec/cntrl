# Remember a level and decide what to send

Suppose your footswitches control a keyboard. You want to raise the volume
for a solo, then return to the level you were playing at before it began.
CNTRL already remembers the last volume it sent. You can save that number
under a name and use it again later.

## Try it in the emulator

Start with [the two sounds setup](patches.md). Add the following to
`show.toml`. Leave buttons A, B and C free for this example.

```toml
[instruments.keys.controllers]
volume = 7

[values.saved]
initial = 80
minimum = 0
maximum = 127

[switches.louder]
button = 'A'
on = {
    instrument = 'keys', controller = 'volume',
    value = {read = 'destination', add = 5, maximum = 110, unknown = 70},
}

[switches.remember]
button = 'B'
on = {
    operation = 'set', target = 'saved',
    value = {instrument = 'keys', controller = 'volume'},
}

[switches.restore]
button = 'C'
on = {instrument = 'keys', controller = 'volume', value = {read = 'saved'}}
```

Reopen the setup in the emulator and go to **Switches**. Watch **MIDI and errors**.

1. Press **A**. With no previous volume, CNTRL starts at 70, adds five and sends 75 (`b0 07 4b`).
2. Press **B**. It saves 75 without sending MIDI.
3. Press **A** twice. The volume reaches 85. If an expression pedal sends a different level, the next press starts from that level.
4. Press **C**. It sends 75 again. Before the first successful save, C sends the initial 80.

The ceiling of 110 keeps A from taking the volume higher. If another patch
has already taken it above 110, A leaves it alone. For a quieter switch,
use a negative `add` and set a `minimum`.

## Choose between two patches

To limit the restored volume to 100, replace the `on` line under
`[switches.restore]` with this action.

```toml
on = {
    operation = 'if',
    condition = {left = {read = 'saved'}, below = 100},
    then = {instrument = 'keys', controller = 'volume', value = {read = 'saved'}},
    else = {instrument = 'keys', controller = 'volume', value = 100},
}
```

Save 105 with B and press C. You should see the `else` branch and a volume
of 100. The saved number stays at 105. Omit `else` to do nothing when the
test is false. Either branch can run a sequence.

Use `equal`, `below`, `above`, `at_most` or `at_least` to compare numbers.
A flag such as `[values.solo]` with `initial = false` can be tested directly
with `condition = {read = 'solo'}`. Use `{operation = 'toggle', target = 'solo'}`
to change it. Combine tests with `all`, `any` or `not`.

CNTRL checks both branches before it starts a patch. If a branch moves the
Browser cursor, a later action outside the branch cannot rely on that
selection for Send or Undo. Choose the patch by name in the branch instead.
A temporary visit to the original firmware must also precede any conditional
step in the same sequence so CNTRL can resume in the right place.

## What CNTRL knows

| Read | Result |
| --- | --- |
| `{read = 'saved'}` | The number or flag stored in this setup |
| `{counter = 'lead'}` | The current [counter](counters.md) without advancing it |
| `{instrument = 'keys', controller = 'volume'}` | The last volume written to this output and channel |
| `{instrument = 'keys', program = true}` | The program number from 1 to 128 |
| `{read = 'destination'}` | The parameter the outgoing message will change |

Use a number as a program with `on = {instrument = 'keys', program = {read = 'part'}}`.
When the program number comes from a read, send bank, volume or pan changes
as separate actions in the sequence.

Moving a knob on the keyboard itself can change the sound without CNTRL
knowing. A program change can also make a previous volume reading obsolete.
An unknown reading shows as `?`. Without an `unknown` starting value, CNTRL
skips the action that needs it. A comparison with an unknown number runs
neither branch. Test `condition = {known = {instrument = 'keys', controller = 'volume'}}`
to handle that situation explicitly.

Use `{value:saved}` in a switch label to see the saved number. Compare it
with `{midi:keys:volume}` for the output and `{midi:keys:program}` for the
selected program. Add `:14` after the controller name to read both halves
of a 14-bit controller. In a patch, set `resolution = 14` for the same read.

To count from one song part to the next without sending MIDI, define
`[values.part]` with `initial = 1`, `minimum = 1` and `maximum = 4`. Set
`on = {operation = 'set', target = 'part', value = {read = 'part', add = 1, boundary = 'wrap'}}`
on a free switch. The first press selects 2. After 4 the next press
selects 1. Without `boundary = 'wrap'` the number stops at 4.

## Remember an incoming controller

If your keyboard sends CC 11, use a MIDI trigger to save the number.
Add this entry alongside the three switches. Leave out `button` so every
invocation has a controller value.

```toml
[switches.capture]
trigger = {input = 'din', channel = 1, message = 'control-change', number = 11}
on = {operation = 'set', target = 'saved', value = {read = 'trigger'}}
```

With **Switches** open, receive CC 11 with value 64, then press C.
The keyboard should receive CC 7 with value 64. Capturing the number
doesn't send a reply. Existing MIDI forwarding still applies.

## Edit the starting values

Use **Edit Values** in the project window, or edit the same definition from
the command line.

```sh
cntrl setup.current.values.saved.initial = 85
cntrl setup.current.values.saved
```

With a connected pedal, review any unrelated changes before copying.
Choose **Save to project only** or pass `--offline` to keep the edit local.
Numbers need both limits within −32768 to 32767. Flags take only an initial
Boolean. Reserve the names `trigger` and `destination` for their special reads.

Switching songs or scenes in the same setup keeps your live values.
Reconfiguring the setup or restarting restores the initial values. Use
`{operation = 'reset', target = 'saved'}` to restore one earlier. Playing
doesn't edit your [project](state.md).
