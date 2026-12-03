# One MIDI recorder patch for Scenes

Give the performer one instrument with three jobs. **Loop** captures a phrase on the beat and overdubs it. **Record file** captures a performance to the SD card, including time between events. **Play file** plays a named MIDI file or the latest completed recording. The same patch should be playable with one footswitch and worth giving six switches to. Adding space should make actions quicker to reach.

## What the Scene author writes

Proposed TOML for a recorder occupying two switches in the left window:

```toml
[patches.take]
operation = 'midi-recorder'
switches = 2

[patches.verse.scene]
a = 'take'
```

The Scene key anchors the first switch. Switch count defaults to one. The anchor determines which window and row to start in. From an outside window, expand toward the other edge. For a middle anchor with a span that crosses windows, require an explicit placement direction (proposed field `extend = 'left'` or `'right'`). The author supplies no gesture bindings, page declaration or separate window count. The new operation should enable the looper with its existing defaults and honor any authored looper settings.

## Place switches in physical pairs

Fill the anchor window first, then its immediate neighbor, then the third. Within each window take the anchor's row first, then the opposite row. For example, on a board with A/B/C below D/E/F, a bottom-left anchor produces **A D B E C F**. A bottom-right anchor produces **C F B E A D**. Take the first N entries. Thus counts 1–2 use one window, 3–4 use two, and 5–6 use three. A top-row anchor exchanges the rows. Derive these pairs from the controller layout, so the performer sees actual pedal labels.

Claim exactly those switches. With an odd count, the partner of the last switch stays available for another Scene entry. Render only owned captions and available window content. Song and setlist overlays keep their display priority. Check the entire footprint before activation. Report an overlap, missing physical pair or edge overflow with the offending switch or window. A browser's Back and a song's navigation are reserved switches: show an unavailable placement if the requested span crosses one. Six switches consequently require a context with six free switches. Never skip a reserved switch or consume it to dismiss a recorder control.

## Foot controls

Start in Loop. A command list local to the patch makes every operation reachable at every size. The following proposed mapping gives the frequent musical actions dedicated clicks first. Numbers denote physical switches in the expansion order above.

| Switches | Click actions in order | Other gestures in performance |
| --- | --- | --- |
| 1 | 1 Primary | Double-click 1 for secondary transport. Hold 1 for commands. |
| 2 | 1 Primary, 2 secondary transport | Hold 2 for commands. |
| 3 | As for 2, plus 3 Commands | All three are click-only. |
| 4 | As for 3, plus 4 Undo overdub | All click-only. |
| 5 | As for 4, plus 5 Toggle direction | All click-only. |
| 6 | As for 5, plus 6 Save loop | All click-only. |

| Job | Primary | Secondary transport |
| --- | --- | --- |
| Loop | Record first take, finish take, arm overdub or finish overdub, as indicated by the looper | Play or stop the loop. Stop during capture discards the unfinished take. |
| Record file | Start recording or finish and close the file | While idle, play the latest completed recording and enter Play file. While recording, show this action as unavailable. |
| Play file | Play the selected file or stop its playback, including repeats and delays | While idle, start a new file recording and enter Record file. While playing, show this action as unavailable. |

Switches 4–6 act on the working loop. Dim them in file jobs. Show the *next action* on each switch, for example “Finish take” while capturing, and show actual state separately, for example “Waiting for beat.” Returning to a job reads live engine state.

With one switch, a click in the command list advances the highlighted item, a double-click selects it, and a hold closes the list. With two or more, click 1 to advance and 2 to select. Include **Done** in every list. With three or more, 3 also closes it. Keep the list inside the assigned windows and leave parent Back active. Offer the three jobs, file selection (named file or Latest), and all seven loop actions, including Clear and Load. Require a deliberate confirmation before Clear or replacing a working loop with Load. Show the selected basename before loading. A failed operation displays the engine's reason and leaves the controls usable.

Use the existing click, double-click and hold recognition. Leave double-click-and-hold unassigned. On a single-switch layout the primary click must wait for the double-click interval. Show this timing tradeoff in the documentation, particularly for closing a take near a beat. With two switches, 1 has no competing gesture and can dispatch on press. With three or more, every performance click can dispatch on press. Arm the command list on release after an opening hold so that the opening gesture cannot also select an item.

## What the windows show

| Windows | Content |
| --- | --- |
| 1 | Captions next to their switches. Middle band shows job and transport state, with errors taking priority. Commands temporarily show the highlighted item here. |
| 2 | Keep job and state in the anchor window. Its neighbor shows loop position and direction, recording filename, or playback filename and pass, according to the job. |
| 3 | Use the third window for pending beat or overdub, recording elapsed time, or playback progress. Keep each switch caption in its physical window. |

Mirror window roles with the anchor. If a parent owns a middle band, use the next available owned band for essential state or command selection. If every middle band is occupied, use the recorder's own switch caption for that feedback. Restore performance captions after dismissal. A neighboring Scene patch can still label and use its own switch in a shared window.

## Implementation sequence

1. Add the combined operation to the authored patch model, compiled setup and editable export. Resolve its footprint with the Scene's actual parent layout. Reuse the current input/channel filters, playback outputs, repeats, delays, speed, reverse and transpose, and looper timing, routing and capacity settings. Include explicitly named assets in setup copy. Existing single-action patches remain usable.
2. Connect the controls to the existing engines. Keep beat-synchronized loop capture in memory and free-running file capture in the recorder. Preserve the shared player/recorder lease while a loop is running, waiting on transport or cleaning up. An explicitly stopped loop can stay in memory while the combined patch works with files. If another job owns the lease, report Busy and leave the take and selected job intact. Selecting a job must never implicitly stop, clear, overwrite or save anything. Explicitly finishing file capture publishes Latest only after successful finalization. Loop Save writes recorded order. Toggle direction affects playback only.
3. Keep the controls responsive while file playback runs. Retain the playback invocation so Stop cancels exactly that playback and releases its notes and pedals. Read asynchronous completion, pending boundaries and storage failures from the engine. Leaving the Scene drops pending gestures and restores the parent's exact browser position or song step. Preserve the existing transport lifetime across navigation. Panic and setup replacement keep their existing cleanup behavior.
4. Implement captions, command selection and file selection in the shared firmware Scene renderer so the pedal and emulator exercise the same interaction. Document the one-switch and six-switch layouts with a mirrored example.

## Acceptance

- Compile all six sizes from both edges and both rows. Check footprint, captions, odd-count sharing, parent overlays, Back conflicts and out-of-bounds placements. Round-trip a setup containing the example.
- With just one switch, record a file, finish it and play Latest. Make a loop, overdub, undo, toggle direction twice, save, clear and reload it. Confirm every command is reachable and each gesture fires once. Check hold cancellation when leaving the Scene.
- Repeat the transport actions with two switches and with three. Verify the primary click on two and every dedicated click on three through six dispatch without the double-click delay. Exercise a take ending just before and just after a beat boundary.
- Compare firmware and emulator placement for mirrored layouts. Leave and re-enter during active transport, exercise Busy and failed Save/Load, and verify that the displayed state, surviving take, MIDI cleanup and parent navigation agree with the engines.

## Additional work beyond the prompt

None.
