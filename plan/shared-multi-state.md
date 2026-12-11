# Shared actions and multistep state

Replace authored latches with two-step cycles once cycles can follow a change
made elsewhere on the pedal. A player who turns Boost on in a Scene should be
able to open Switches, see Boost on, and turn it off with one press.

Today a latch can match its On and Off patches against MIDI values submitted by
the output scheduler. A cycle keeps a position in the open binding, advances
after successful execution, and starts again at step one when reopened.
The existing semantics are documented in [Multistate switches and shared
parameter state](../doc/momentary-latched.md#multistate-switches).

## Activating and inspecting a Scene

**Activate** is the default when you select a Scene in Patch Chooser or reach
it through song navigation. It runs the configured entry actions and installs
the Scene's controls. Authors can use the entry actions to establish a known
starting state, such as Clean with Boost off. Leaving an activated Scene follows
its normal cleanup rules. [Scene entry and cleanup](../doc/patches.md)

**Inspect** is an explicit, read-only way to view the same Scene. It displays
the steps that match the MIDI values the pedal currently knows. For cycles that
use an execution position, show the recorded position if one is available.
Opening and closing the inspection runs no entry or cleanup actions, sends no
MIDI, and preserves cycle positions. Closing returns to the active view and
its existing controls.

## Footswitches, MIDI input, and transport state

A footswitch and an incoming MIDI mapping can invoke the same action. For
example, bind a footswitch press and a Note On to advance the same Boost cycle.
After either input advances it, the other advances from the new position. A CC
mapping can instead request Boost On for a particular value. Receiving that
value twice must leave Boost on. An incoming message is evidence for a trigger;
the scheduler records destination state when it submits the resulting output.

Compile both bindings to the same action reference. Decode the physical edge
or matched MIDI message at its input, then enqueue one invocation through the
shared execution path. Resolve the next step when the invocation is dispatched.
For a command such as Finish Take, let the recorder check its own state at
dispatch. A second Finish Take after completion must never start another take.

Inspect reads the looper and file recorder directly. A stopped loop can remain
in memory while the file recorder is recording, so display both facts. Use the
looper's current state and the recorder's activity and error status, including
changes while Inspect is open. The selected recorder job controls which command
a switch performs. It cannot establish whether a take is running.
See [recorder controls](../firmware/include/cntrl/midi_recorder_controls.h).

## Choosing the next step

For a cycle whose steps all describe observable MIDI values, match each step's
final values against the scheduler's state for the destination and channel.
If exactly one step fully matches, display that step and run its successor on
the configured edge, wrapping at the end. Use the same rule on first entry,
after returning to a page, and immediately before dispatching a queued edge.
Opening a binding or updating an indicator sends no MIDI.

For example, A cycles through Clean, Crunch, Lead and B cycles through Lead,
Crunch, Clean. After A selects Crunch, both display Crunch. A's next press
selects Lead and B's next press selects Clean. A program selection made by
another patch has the same effect. Each button owns its ordering. The scheduler
already owns the shared values.

If no step fully matches, or several fully match, show no definite current step
and run step one on the next edge. Preserve useful feedback such as partial
match, unknown destination state, and pending execution. Follow the scheduler's
existing invalidation rules for disconnection, reset, and program changes.
The display describes what CNTRL has submitted to its outputs. A change made
directly on an instrument may be invisible to the pedal.

If any step contains an action whose result cannot be observed, such as an
external transport command without feedback or arbitrary SysEx, use the
execution position for the whole cycle. Advance on
successful completion. This also lets a sequence deliberately visit the same
MIDI value twice with different successors, provided it uses an explicit
execution position. Repeated indistinguishable states would otherwise always
fall back to step one.

## Firmware and compiler

1. In [switches.h](../firmware/include/cntrl/switches.h), extend the existing
   On/Off pattern preparation to the nodes in the cycle step table. Reuse
   resolved patch resources and the existing pattern matcher. Prepare patterns
   before the first press so a newly opened Scene can reflect an earlier write.
   For a compound step, use the last write to each parameter. Treat incomplete
   or empty patterns as opaque. Size storage from the actual step and resource
   counts during binding preparation and use the existing allocation failure path.
2. Use one step-selection routine for the indicator and the executor. Keep
   press, release, and both-edge dispatch through the existing event queue.
   While a step runs, show pending. On failure, retain the last successful
   execution position and re-evaluate observable state, since part of a compound
   patch may already have reached the output. The existing cycle record already
   supplies the ordered nodes required for MIDI matching.
3. Keep opaque cycles local by default. For deliberate sharing, propose a named
   cycle definition referenced from each participating binding. The definition
   owns one ordered step list and one execution position for the loaded setup.
   A Scene can close and reopen without losing that shared position. A setup
   reload starts it at step one. Resolve references in the compiler and encode a
   setup-local ID for the runtime. Serialize advances through the same shared
   position so two accepted edges execute consecutive steps. Confirm the
   authoring syntax and lifetime before adding this wire-format change.
4. Preserve cleanup ownership independently of position. Seeing Boost on
   through a shared match gives the observing binding no obligation to send Off.
   For a migrated latch that cleaned up on exit, retain its conditional cleanup
   only when that binding actually activated On and still owns it. An
   unconditional Scene exit action is appropriate only when the author wants
   Off sent on every exit.
5. Retire authored latches after the behavior above works in Switches and
   Scenes. Map On and Off to ordered steps with press advancement. Audit
   shifted latch actions, entry and exit hooks, and opaque latches before
   removing the old path. Current cycle validation forbids shifted actions.
   Verify each supported latch form has an equivalent representation. Update
   [SwitchBinding](../cntrl/patch_chooser/models.py), the switch record encoder
   and decoder, resolved setup export, and the control-binding documentation
   together. Keep existing compiled setups readable and verify their behavior
   before retiring the legacy runtime handling.

For Scene inspection, resolve the selected Scene's bindings and prepare the
patterns through the same code used for activation. Render the indicators with
the same matcher. Enter the inspection view before the activation path would
run entry actions or install a control map. Keep the active Scene and song
position live while the inspection is open. Route inspection inputs to viewing
and closing the inspection, so the displayed Scene's switches cannot dispatch
actions. The exact button or menu entry for Inspect is a UI decision.

## Acceptance tests

- Alternate a footswitch press and a mapped Note On against the same cycle,
  including while the first action is pending. Verify order and output count.
  Repeat an absolute Boost On request and verify it never switches Boost off.
- Inspect a stopped loop alongside an active file recording. Finish the file
  recording through incoming MIDI while inspecting. Verify the recorder display
  updates, the loop stays stopped, and closing Inspect emits no cleanup.

- Select a Scene through normal navigation and verify its entry actions
  establish the configured starting values. Leave it and verify normal cleanup.
- With Crunch and Boost already active, inspect a Scene whose entry actions
  would select Clean and switch Boost off. Verify the inspection shows Crunch
  and Boost on. Open and close it with no MIDI sent, then verify the active
  Scene, song position, and next cycle step.
- Turn Boost on in a Scene and press the corresponding switch on another page.
  Verify both indicators and the single outgoing Off message. Repeat after
  leaving and reopening the page.
- Select Crunch externally through CNTRL, then exercise two cycles with different
  orders. Check destination and channel isolation, compound steps, ambiguity,
  partial matches, and invalidation on disconnect.
- Exercise all three edge modes with an opaque step. Check wraparound, failed
  delivery, and two queued presses against a shared sequence. Verify that two
  independent local bindings keep independent positions.
- Close the observer first and the originating binding second. Verify the
  observer sends nothing and the originating binding performs its configured
  cleanup once. Cover shifted legacy bindings and compiled setup round trips.

## Open design issues

- **Ambiguous matches can strand a cycle.** Two steps that both send CC 7
  value 64 can repeatedly select step one under the fallback rule. Specify how
  an author selects execution-position tracking even for observable steps, and
  how long a local position survives after its Scene closes.
- **Queued actions can race across bindings.** A footswitch and MIDI mapping
  may both read Boost Off before either has submitted Boost On. Define ordering
  across sources, including bindings with different step orders targeting the
  same parameter, and what the second invocation sees after partial delivery.
- **MIDI mappings need a dispatch contract.** Specify the source port, channel,
  message and value match, the meaning of Note On with zero velocity, and
  whether matched input also follows normal forwarding. Inspect must keep the
  currently active mappings live without activating the inspected Scene's map.
- **Recorder commands need identities independent of the UI.** The current
  press handler interprets a slot according to the open menu and selected job.
  Resolve that context at the footswitch, then expose the underlying command to
  MIDI. Specify what a command reports when its required transport state has
  changed before dispatch.
- **Latch migration still has gaps.** Legacy On/Off actions can affect different
  parameters, so both patterns may match simultaneously. A latch whose On
  matches requests Off, whereas the proposed ambiguous-cycle rule requests
  step one (On). Cover this case, shifted actions and conditional cleanup
  before declaring two-step cycles equivalent to latches.

## Additional work beyond the prompt

None.
