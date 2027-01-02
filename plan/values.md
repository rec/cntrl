# Values

A musician wants one switch to raise the volume by five, another to remember
the level before a solo, and a third to restore it. The starting level might
come from a patch, an expression pedal or a MIDI file. Keeping a separate
volume counter in step with all three would be the hardest part of the setup.

Give patches, conditions and displays one way to read a **value**. Most of the
time CNTRL already has the number we want. Give musicians a way to name and
store the ones they want to remember.

This is a proposal. The TOML below illustrates the proposed additions to
[setup files](../doc/patches.md). The examples assume an instrument named
`keys` on DIN channel 1, with `volume` mapped to controller 7.

## Raise the volume from wherever it is now

```toml
[switches.louder]
button = 'A'
on = {
    instrument = 'keys', controller = 'volume',
    value = {read = 'destination', add = 5, maximum = 110},
}
```

Here `destination` means the parameter this message would write. Resolve the
instrument, controller and resolution once. If a patch sent 70, A sends 75.
If the expression pedal then sends 83, A sends 88. A movement suppressed by
[pickup](../doc/pickup.md) leaves the starting point alone.

At 108, send 110. At or above 110, do nothing. A switch marked Louder should
never turn the volume down. Apply the corresponding rule to a negative step
at the lower limit. Omitted limits come from the destination.

If CNTRL has no record of the volume, skip the action and explain why in
the monitor. A musician who wants a predictable first press can specify
`unknown = 70` inside the read. That supplies the starting point, so A sends
75. Reading a fallback alone never changes what CNTRL knows about the output.

## Remember a level and use it in a condition

```toml
[values.saved]
initial = 80
minimum = 0
maximum = 127

[switches.remember]
button = 'B'
on = {
    operation = 'set', target = 'saved',
    value = {instrument = 'keys', controller = 'volume'},
}

[switches.restore]
button = 'C'
on = {
    operation = 'if',
    condition = {left = {read = 'saved'}, below = 100},
    then = {instrument = 'keys', controller = 'volume', value = {read = 'saved'}},
    else = {instrument = 'keys', controller = 'volume', value = 100},
}
```

After A sends 88, press B. Nothing goes out. Raise the volume to 110 and
press C. It sends 88. Save 110 instead and C sends 100, leaving `saved` at
110. Before the first successful save, C uses the configured initial 80.
For an unconditional restore, use the `then` patch directly as `on`.

## Who owns each value?

| Source | Example read | What changes it |
| --- | --- | --- |
| Named value | `{read = 'saved'}` | An explicit local action |
| Counter | `{counter = 'lead'}` | An accepted counter action |
| MIDI output | `{instrument = 'keys', controller = 'volume'}` | The existing MIDI output tracker |
| Trigger | `{read = 'trigger'}` | The incoming event that invoked this patch |
| Literal | `80` or `true` | Fixed in the setup |

A read returns a typed result or **unknown**. It has no side effects. Keep
each source with its present owner. A condition is a Boolean calculation over
reads. A label reads the same result as a patch. Only an explicit copy such
as B takes a snapshot.

### Named values

Declare `[values.solo]` with `initial = false` for a flag. Require both bounds
for integers. Start with signed 16-bit integers and compute steps in a wider
type. Reject ambiguous names, including the reserved reads `destination` and
`trigger`. Use the setup's existing name resolution rules.

* `set` assigns a literal or copies a read. Reject incompatible types and
  out-of-range assignments. Never convert a Boolean to a MIDI number implicitly.
* `{operation = 'toggle', target = 'solo'}` flips a flag.
* Use `set` with `value = {read = 'part', add = 1, boundary = 'wrap'}` to
  count through song parts. Apply the target's bounds. Default to clamping.
  With an initial part of 1, the first increment selects 2.
* `reset` restores the named initial value. None of these operations sends MIDI.

Store definitions in the setup. Share live values across invocations of the
same compiled setup, including scene and song changes. Reset them when the
setup is configured afresh, as for counters, and on restart. A song that
should start at part 1 can reset it on entry. Keep live changes out of
[project State](../doc/state.md), history, backups and pedal transfers.

### Counters

Treat a counter as a bounded integer with a stepping rule and a MIDI action.
Share the integer read, range checks and stepping arithmetic. Keep the
counter's first-send flag and bounce direction private. Ordinary named
integers need neither. Keep existing counter and value references distinct
so an old counter name never changes meaning.

Preserve both existing operations and their compiled representations.
`scroll-counter` first sends the initial value in either direction, then uses
the configured signed step and wrap or bounce. `counter-message` can send
the current value or move by one with its own wrap choice and routing.
Commit the number and direction together when the executor accepts the send.
A read before the first press returns the initial value without consuming it.

The [counter guide](../doc/counters.md) currently predicts 95 on the first
press for an initial 90. Correct the guide during implementation to match
[the native tests](../firmware/test/test_counters.cpp). The first five sends
should be 90, 95, 100, 105, 110. The sixth is 105.

If a different patch sends volume 42, a counter last used at 95 still reads
95. A relative volume change starts at 42. Both answers are useful.

### MIDI output and input

Use [MidiState](../firmware/include/cntrl/midi_state.h) directly. Resolve
aliases to the same output, channel, parameter kind and address used by
pickup. Two instruments addressing the same parameter see the same value.
Keep different outputs and channels independent. This records what CNTRL
has written. An instrument can change independently.

Start with CC and program reads and allow the same reads in outgoing CC
values and program numbers. Use 0..127 for CC, 0..16383 for paired 14-bit
CC and 1..128 for programs, including program counters. Convert at the wire
boundary once. A missing half of a pair is unknown. Respect existing program
change invalidation, including the exception for bank select. Later expose
pitch bend, pressure, RPN and NRPN through the same parameter reader.

For input, let an existing CC trigger copy `{read = 'trigger'}` into a named
value. Bind the event's data to that invocation, even across a delay. Reject
trigger reads where no event is guaranteed. Preserve the trigger's forwarding
and consumption rules. Capturing a value creates no outgoing message and
never updates the output tracker directly. Keep incoming Program Change
selection of the working scene free of an automatic recall back to the sender.

## Conditions and execution

For example, suppose a counter called `lead` steps through the desired
volume levels. A patch can check whether another action has since reduced
the volume. Neither side of this comparison needs a named copy.

```toml
[switches.catch_up]
button = 'D'
on = {
    operation = 'if',
    condition = {
        left = {instrument = 'keys', controller = 'volume'},
        below = {counter = 'lead'},
    },
    then = {instrument = 'keys', controller = 'volume', value = {counter = 'lead'}},
}
```

With the counter at 95 and the output at 42, D sends 95 without stepping
the counter. At 100 it sends nothing. If a program change has invalidated
the volume, D leaves it alone until CNTRL knows the level again.

* Support equality for like types, ordered comparisons for integers and
  `known` for any read. Allow a flag directly as a condition. Add `all`,
  `any` and `not` if compound tests are needed. Bound nesting at compile time.
* Unknown differs from zero and false. A comparison involving unknown is
  unknown, as is its negation. False decides `all`, true decides `any`.
  Otherwise an unresolved operand leaves the result unknown. For unknown,
  skip both branches and report the missing source. Use `known` to choose
  an explicit alternative. A missing `else` does nothing on false.
* Each branch is an ordinary patch, including a reference or sequence.
  Evaluate once on reaching the condition and run only the chosen branch.
  Later steps read live values when reached. An earlier local assignment
  is immediately visible. A delay can therefore separate two different reads.
* Validate both branches before deployment. Reserve resources before effects
  using the existing executor rules. Waiting for output must never repeat an
  increment, switch branches or send twice. Serialize relative changes to the
  same destination through the output path so two quick presses at 70 reach
  80. Read after the preceding write is recorded. Preserve the distinction
  between executor acceptance and the bridge recording a successful write.
* A failed write must never manufacture a MIDI reading. A failed assignment
  leaves its target unchanged. Stop the sequence on an execution error and
  retain completed effects. An unknown required operand skips just its action.
  Show the source and patch in diagnostics.

## Delivery and checks

1. **Read existing values.** Add typed source references to the
   [setup models](../cntrl/browser/models.py) and
   [patch compiler](../cntrl/browser/patch_graph.py). Compile names to indices
   and parameter addresses. Use the same reader for counter displays and new
   live labels. Show unknown as `?`. Test aliasing, invalidation, zero,
   program numbering and first press. Keep existing golden documents unchanged.
2. **Use values in messages.** Implement A in the shared firmware and emulator.
   Test two rapid presses, another writer between presses, pickup, unavailable
   outputs, backpressure, fallback and limits. Check actual MIDI bytes.
3. **Remember and decide.** Add named storage, local actions and conditional
   patches. Run B and C as written. Test reset, isolated setups, inlined
   references, delays, cancellation, invalid types, malformed compiled indices
   and memory exhaustion. Measure RAM per value and maximum executor depth.
   Reject unsupported compiled features on older targets before transfer.
4. **Capture and inspect.** Test two overlapping CC triggers and scene selection
   without echo. Show live values, their sources and the selected branch in the
   emulator alongside MIDI activity. Use the same runtime for pedal and preview.
   Let the app and CLI edit the same saved definitions. Round-trip a setup
   between them and verify that playing it produces no saved edits.

Before implementation, agree on the proposed syntax, setup lifetime and
unknown handling. Keep further uses separate. A fade could start at the
current output level. An LFO would also need a direction when the same
level occurs twice in a cycle. A value alone cannot determine its phase.
