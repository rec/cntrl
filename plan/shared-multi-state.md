# Shared state for multistep switches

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

If any step contains an action whose result cannot be inferred, such as transport
or arbitrary SysEx, use the execution position for the whole cycle. Advance on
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

## Additional work beyond the prompt

None.
