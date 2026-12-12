# Open plans

## Setup and performance

- **Create patch lists on the pedal.** In the setup editor, choose an instrument
  alias and optionally a tag. Show the proposed name and count before saving.
  Include unused named programs in bank and program order, preserve routes and
  distinguish duplicate names. Share program records. Reject empty or oversized
  selections without changing the setup. Export the selector, then verify that
  sync and recompilation follow tag changes without reordering manual lists.
- **Dynamic labels.** Extend templates to `display_name`. Test literal braces,
  multiple substitutions, invalid names, tempo becoming available, existing
  counter and page substitutions and editable round trips. Refresh only
  labels whose inputs change.
- **Stock backup import.** Extend the [existing examples](../cntrl/maker/morningstar/mc/backup_examples/README.md)
  beyond the converted banks. Account for all 19 native inputs and distinguish
  the separate FootSmart format. Report unsupported fields at their original
  locations. Check gestures, bank references, toggles, counters, expression and
  routing against independent MIDI captures per model. Preview the conversion
  and require an explicit destination. Keep the originals intact.
- **USB hosts and hubs.** Resolve [device binding](https://github.com/rec/cntrl/issues/3)
  for missing or duplicate serials, multiple interfaces, cables and port order
  before extending setup and export. Route each destination independently,
  including clock and expression. Check hub power, hot-plug and replacement
  under load. A new device must never inherit queued work for its predecessor.
- **Live remote control.** Keep offline mirroring available. First add an
  explicitly armed, expiring session for held buttons. Preserve physical input
  and pedal gesture timing. Release on focus loss and cancel stale gestures on
  disconnect without firing actions. Then show bounded, read-only page snapshots.
  Pause polling during transfers, mark stale feedback and measure MIDI latency
  with control and feedback enabled separately.

## Firmware capacity

- Audit remaining fixed limits and unchecked allocations against [target measurements](../cntrl/maker/morningstar/mc/dynamic-memory.md).
  Compare one and several controllers, navigation snapshots, concurrent features
  and replacement peaks. Test fragmentation, failed growth, nested ownership
  and allocation failure during playback and cleanup. Keep the previous state
  usable on failure. Measure stack, heap, largest free block and worst service
  time. Check that steady rendering, clocks and note releases need no allocation.
- Compare executable size without unused SD formatting code. Preserve mounting
  and timestamps. Never format or repartition a card. Revisit link-time
  optimization only after resolving descriptor and linker mismatches. Require
  the existing memory reserves and timing checks before changing build flags.
- **Proposed module experiment.** Measure resident and loadable code separately
  before changing production. Prototype loading and unloading MIDI Monitor,
  including failed loads, relocation, callbacks and memory reuse. Measure
  contiguous executable space, loader cost and cold timing. Require matching
  prebuilt sets, setup admission checks and recovery before extending this to
  other features. See [target constraints](../cntrl/maker/morningstar/mc/dynamic-code.md).

## Qualification before release

Record hardware, build, receiver captures, peak memory and worst timing in the
target directory. Repeat host checks on macOS, Linux and Windows.

- **Install and recovery.** Confirm vendor permissions. From a clean wheel
  without build tools, test first install, update, hub reconnects and interrupted
  uploads. Verify boot identity and restored data. Test reset and archive from
  both boot modes, including edits during capture and retry after partial cleanup.
- **First persistent format.** Before freezing f0, round-trip retained backups.
  Interrupt SD writes and updates, then verify rollback, recording names and
  MIDI ordering. Freeze fixtures at release and preserve original bytes, user
  data, behavior and provenance across adjacent format conversions.
- **Settings and sync.** Edit and clear overrides across two setups. Check
  brightness precedence, channel edits, rejected route changes during playback
  and recovery after interrupted saves. Reboot, export, review a concurrent host
  edit, apply, recompile and copy back. Verify shared sources, history, assets,
  unrelated setups and selection.
- **Songs and scenes.** Create a song without typing and build a five-song
  set. Exercise repeated names and occurrences, movement, removal, Undo,
  startup-set rename and restart. Editing must send no MIDI. Check chords,
  forward/back, navigation overrides, artwork and captions across layouts.
  Test stock visits, held return buttons and missing or changed source data.
- **MIDI.** Stress reconnects with sustain, partial SysEx, delays, blocked
  fan-out and queued cleanup. Check healthy outputs and resource recovery.
  Compare independent receiver timestamps for clock jitter, arpeggio attacks
  and releases, first loop wrap, drift, overdub, reverse, Undo and file I/O.
  Exercise clock loss, tempo changes, repeated pitches, canceled takes and
  full capacity. Test card removal and power loss without losing completed takes.
- **Displays and input.** Check Browser beside tools in both orders and both
  `left_wins` settings. Inspect scrolling in both directions. Verify monitor
  order, Freeze, overflow and disconnects against actual traffic. Check cue
  replacement, five-second expiry, forwarding and page restoration on serial
  and MIDI. Verify host MIDI cleanup and provisional emulator geometry on hardware.
- **Languages.** Have native speakers check fit, errors, numbers and authored
  names. Measure switching under MIDI and storage load. Qualify shaping, text
  direction and truncation before expanding script coverage.
- **Game handoff.** Measure 35 ticks and at least 15 frames per second, peak
  memory, held-switch return, missing data and preservation of setup and MIDI state.

## Deferred features

- Keep simple songs usable without sections. Define optional named sections
  and independent ordering per setlist occurrence before adding editors.
- Preview composite selections and restore known programs. Keep favorites and
  recent sounds distinct by instrument. Add drone controls and a visible
  performance mute that leaves navigation available.
- Add MIDI learn with confirmation, pedal speed calibration, travel zones,
  dead zones, multiple assignments, named parameter pages, pickup direction
  and continuous scene morphing. Distinguish reported device state from sent values.
- Track song position, schedule changes at beat or bar boundaries, synchronize
  metronomes and identify missing envelope functions.
- Extend keyboard navigation, [browser editing](https://github.com/rec/cntrl/issues/4),
  dismissible graphics and style images. Derive localized tooltips from actual
  control routing, starting with Time and a stateful page. Check six- and
  eight-button layouts, moved displays, hidden content and editor precedence.

## Additional work beyond the prompt

None.
