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
its optional, explicitly configured cleanup patch. Configure Boost Off there
when the Scene should turn Boost off on departure. [Scene entry and cleanup](../doc/patches.md)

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
value twice must leave Boost on. Match MIDI by source port, channel, message and value. Treat positive-velocity
Note On as a press and both Note Off and zero-velocity Note On as release.
Forward matched messages along their configured routes by default. Allow a
mapping to explicitly consume its trigger. During Inspect the active Scene
continues to handle incoming MIDI. The scheduler records destination state when it submits the resulting output.

Compile both bindings to the same action reference. Decode the physical edge
or matched MIDI message at its input, then enqueue one invocation through the
shared execution path. Process accepted triggers in arrival order. For actions affecting the same
state, finish the previous invocation before resolving the next one, even when
the triggers came from different bindings. After partial delivery, use the
scheduler's actual known values.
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

During config validation, resolve patch references and aliases before comparing
steps within each multistate. Reject duplicate resolved steps. For an observable
multistate, each pair must assign different final values to at least one shared
parameter on the same destination and channel. Otherwise the steps can both
match. For example, Boost On overlaps Boost On plus Delay On. Report both step
positions and the conflicting patterns before emitting the compiled setup.
Different multistates may freely share steps such as Crunch.

If no step fully matches, show no definite current step
and run step one on the next edge. Preserve useful feedback such as partial
match, unknown destination state, and pending execution. Follow the scheduler's
existing invalidation rules for disconnection, reset, and program changes.
The display describes what CNTRL has submitted to its outputs. A change made
directly on an instrument may be invisible to the pedal.

If any step contains an action whose result cannot be observed, such as an
external transport command without feedback or arbitrary SysEx, use the
execution position for the whole cycle. Advance on
successful completion. Keep the last successful position for the loaded setup
across page visits.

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
4. Run optional Scene cleanup once on departure from an activated Scene.
   Merely observing or advancing a cycle creates no automatic Off action.
5. Remove the authored and firmware latch mode. Represent toggles as two-step
   cycles. Update [SwitchBinding](../cntrl/patch_chooser/models.py), the switch
   encoder and decoder, resolved setup export, examples and documentation
   together. There are no existing installations requiring migration.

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
  orders. Check destination and channel isolation, compound steps,
  partial matches, and invalidation on disconnect.
- Exercise all three edge modes with an opaque step. Check wraparound, failed
  delivery, and two queued presses against a shared sequence. Verify that two
  independent local bindings keep independent positions.
- Reject duplicate steps through aliases and overlapping compound steps at
  validation. Accept a named step reused across different cycles.
- Send a Note On followed by a zero-velocity Note On to a press-only binding.
  Verify one invocation and check default forwarding and explicit consumption.
- Leave a Scene with Boost on, first without cleanup and then with an explicit
  Boost Off cleanup patch. Expect zero and one Off messages respectively.
  Opening and closing Inspect sends neither entry nor cleanup messages.

## Open design issues

- **Recorder commands need identities independent of the UI.** The current
  press handler interprets a slot according to the open menu and selected job.
  Resolve that context at the footswitch, then expose the underlying command to
  MIDI. Specify what a command reports when its required transport state has
  changed before dispatch.
## Additional work beyond the prompt

None.
