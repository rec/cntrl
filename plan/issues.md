# CNTRL issues

Static review of `b99eb7b7`. Start with 1–4 before relying on an archive as the
only surviving copy. The checks below describe how to reproduce or rule out
each problem. Hardware timing and sanitizer results remain unverified.

## Data loss and recovery

### 1. Factory archive can verify a ZIP that restore rejects

[ZIP writer and reader](../cntrl/browser/zip_backup.py#L149) and
[setup reader](../cntrl/browser/backups.py#L1123)

A pedal with no current setups, fonts, movies or MIDI files can still have
songs, preferences and history. Capture creates an empty `setups/` directory.
Both the manifest and ZIP list files only. Extraction never recreates that
directory. All checksums pass, cleanup can run, and restore then raises
`missing backup setup directory`.

Recreate the implicit directory for a valid empty collection. Run the same
offline restore preparation during archive verification and ordinary restore.
Check a preferences-only round trip and a history-only round trip. A snapshot
missing a required asset must fail before cleanup even if its manifest matches.

### 2. A completed save during capture can be erased

[Capture](../cntrl/browser/backups.py#L213), [archive sequence](../cntrl/maker/morningstar/mc/factory.py#L90)
and [device busy check](../cntrl/maker/morningstar/mc/firmware/browser/target.cpp#L1238)

Save a change on the pedal after its setup has been downloaded but before ZIP
verification finishes. A completed save leaves neither a dirty document nor an
open writer. The host lock cannot exclude pedal edits. Cleanup can therefore
erase the new version while every archived byte passes verification.

Reuse the [mirror generation check](../cntrl/emulator/mirror.py#L49) at capture
start. Have the device compare the expected generation as part of accepting
cleanup, in the same operation that blocks new writes. A separate final host
query leaves a race. Test a completed save both during capture and just before
cleanup. Both must preserve the newer data.

### 3. Song assets can be missing from an otherwise complete archive

[Song capture](../cntrl/browser/backups.py#L393), [asset scan](../cntrl/browser/backups.py#L570)
and [restore validation](../cntrl/browser/backups.py#L1137)

The card scan picks up MIDI files ending in `.mid`. Setup and history capture
also fetch named assets regardless of extension. The song and undo pass collects
source identifiers but never does the equivalent asset walk. A clip named
`intro.midi` referenced only by an embedded song setup can be omitted. Restore
checks song asset references and can refuse the ZIP after reset.

Use the same reference enumeration for saving and validating both libraries.
Test a song-only clip, an undo-only clip and a missing clip, with and without
`--copy`. Playback assets must survive independently of authoring sources.

### 4. Playback can truncate an uploaded file

[Upload rules](../cntrl/browser/midi_assets.py#L81), [device names](../firmware/include/cntrl/file_transfer.h#L141)
and [playback](../firmware/include/cntrl/midi_files.h#L260)

Both ends reserve `.cntrl-`. The [actual index](../cntrl/maker/morningstar/mc/firmware/browser/target.cpp#L149)
is `.playback-index`, with `.stream-N` variants. Those are legal uploaded
basenames. Playing even a different song opens the corresponding index with
truncation. Put indexes under the already reserved prefix. Verify that opening
normal and streaming players leaves existing user files at the old names intact.

### 5. Reset loses its simplest recovery path after a partial failure

[Reset sequence](../cntrl/maker/morningstar/mc/factory.py#L84),
[cleanup state](../cntrl/maker/morningstar/mc/firmware/browser/target.cpp#L1234)
and [command dispatch](../firmware/include/cntrl/animation/router.h#L45)

If the bootloader request fails after cleanup, CNTRL can still be running.
The device explicitly permits factory status and repeat cleanup in that state,
but rejects other commands, including the ordinary status request that the CLI
sends first. The host's handling of `CLEANING` is consequently unreachable on
that connection. A [deployment recovery error](../cntrl/maker/morningstar/mc/firmware/browser/target.cpp#L743)
also prevents ordinary status from authorizing reset.

Make the factory status reply identify the controller and cleanup phase
independently of setup health. Keep the model and serial checks. Simulate an
interrupted reset and retry without a power cycle. Never replace a previously
verified archive with a snapshot of a partially erased card.

### 6. The verified ZIP may still be in the host write cache

[Archive publication](../cntrl/browser/zip_backup.py#L149)

Closing and reopening verifies the bytes visible to the host. A delayed write
failure on a removable destination can still arrive after pedal cleanup. Flush
and sync the completed ZIP before verification, and sync its directory where
supported. Inject a sync failure and assert that cleanup is never requested.
Keep exclusive creation so an existing backup cannot be replaced.

### 7. A failed save can destroy the last good local file

[Bundle output](../cntrl/browser/cli.py#L696) and [replay export](../cntrl/emulator/backend.py#L673)

Both truncate the final path before finishing. A full disk or late replay
serialization error leaves a partial file. Write to a sibling and replace after
successful close. [Setup sync](../cntrl/browser/setup_sync_store.py#L127)
already does this for bytes. Its write-error handler tries to unlink an open
temporary file, which can hide the original error on Windows. Move cleanup
outside the context, including close failures. Exercise a failed second write
with an existing destination.

### 8. Sync can overwrite an edit made while another file is being published

[Apply and recovery](../cntrl/browser/setup_sync_store.py#L260)

Both validate the whole list once, then replace files in a second loop. An
editor saving file B while CNTRL replaces file A bypasses that check. Recovery
can even unlink a newly created B. Recheck each destination against the saved
before or after image immediately before changing it. Keep the pending record
on conflict. This narrows the window without promising atomicity across
independent editors. Test by editing B after the first replacement.

## Playback, memory and progress

### 9. An SD read error can turn into a false cache hit

[CachedMidiFile::read](../firmware/include/cntrl/midi_files.h#L24)

Read block A successfully, fail a read of block B, then retry B. The code sets
the offset to B before I/O while the valid flag still describes A. The retry
can return old or partially overwritten bytes as B. Invalidate before refilling
and publish the offset only on success. Copy contiguous spans per block instead
of testing the cache for every byte. Exercise a short read across byte 511.

### 10. A failed MIDI start can leave reset and mirroring busy indefinitely

[MidiFiles::play](../firmware/include/cntrl/midi_files.h#L278) and
[SD writer accounting](../cntrl/maker/morningstar/mc/firmware/browser/filesystem.h#L20)

With an existing MIDI directory, request a missing file. The writable index
opens even when the source failed. Both early returns leave handles open.
The writer count can stay positive until setup teardown. Playback completion
also needs an explicit owner for closing the index once cleanup has finished.
Open the source first and close both handles on every failed start. Check the
writer count after missing input, bad headers, natural completion and cancel.

### 11. Lost USB sessions keep retrying a request that cannot succeed

[Host retry loop](../cntrl/browser/transport.py#L145) and
[device session admission](../firmware/include/cntrl/usb_session.h#L112)

After a device restart, a non-opening frame gets `lost`. The host reports
that it will not replay the command, catches its own connection error and
resends the same frame. Interactive sessions have no overall deadline and
backoff doubles without a cap. Distinguish a definitive lost session from a
transient disconnect. Stop with an unknown-outcome message and keep same-session
retry for a dropped reply. Test both outcomes with interactive stdin.

### 12. Generators can consume every delivery slot

[Generator loops](../firmware/include/cntrl/midi_processing.h#L602),
[delivery loop](../firmware/include/cntrl/midi_routing.h#L405) and
[runtime budget](../firmware/include/cntrl/midi_runtime.h#L289)

Each pass starts at route zero. Each live file poll and each processor service
charges a slot even if it emits nothing. If those calls fill the budget,
later generators and ordinary output delivery get no turn. A file waiting for
its output to drain can keep consuming the slots needed to drain it.

Test with a budget of two, two continuously active generators and a queued
Note Off. Require bounded progress for all three. Rotate generator visits and
reserve work for delivery. Measure which configurations reach this limit with
the production budget of 64.

### 13. Borrowed list nodes rely on an unenforced lifetime rule

[CheckedList](../firmware/include/cntrl/checked_list.h#L108) and
[MIDI owner reclamation](../firmware/include/cntrl/midi_state.h#L354)

A node retains a raw pointer to its donor. Moving or swapping a donor transfers
its loan count while the pointer still names the old object. Returning the node
can decrement the wrong count or touch a destroyed donor. MIDI reclamation
checks outstanding loans. No failing live call site was established.

Add debug assertions against moving, swapping or destroying a donor with loans.
Exercise nested lending, teardown and allocation failure under AddressSanitizer.
Keep this as a lifetime check until a runtime failure is demonstrated.

### 14. Replay capture grows for the entire recording

[MIDI history](../cntrl/emulator/midi_history.py#L10) and
[session recording](../cntrl/emulator/backend.py#L649)

Capture retains all input bytes, message timestamps and non-MIDI events.
Stopping resets framing but retains the take for export. This is intentional
retention with no bound. Measure a long capture with continuous clock and
controller traffic. Spill completed chunks to session storage if needed.
Keep the whole take and preserve the documented ordering at equal timestamps.

### 15. Font preview can split a UTF-8 character

[Preview fitting](../firmware/include/cntrl/ui/pages.h#L862)

The preview removes one byte at a time. Measurement can stop at an invalid
suffix and accept a broken string. The adjacent ordinary label path already
uses `utf8::erase_last`. Use it for previews too. Fit an accented final letter
and a combining sequence into a viewport one pixel too narrow.

## Simplification and performance

- **History capture rewrites the growing table.**
  [backups.py](../cntrl/browser/backups.py#L366) serializes and writes all prior
  revisions after each download, then writes the final table again. For 100
  revisions this processes 5,150 rows. Write once for temporary ZIP snapshots.
  Preserve recoverable progress for persistent directory backups.
- **The monitor's eight-item limit hides repeated list walks.**
  [Monitor::poll](../firmware/include/cntrl/midi_monitor.h#L107) indexes a
  [linked list](../firmware/include/cntrl/checked_list.h) eight times. Each
  index restarts at the head. Keep a rotating iterator and repair it when
  connections disappear. Compare visits with many active cables.
- **Preview cache hits inspect unrelated software.**
  [key_for](../cntrl/emulator/preview_cache.py#L36) enumerates every installed
  distribution and [compiler_identity](../cntrl/browser/source_archive.py#L22)
  rereads nearly every package Python file. An unrelated GUI edit invalidates
  a setup. Separate preview inputs from archive provenance. Check both an
  unrelated package change and a real compiler change before narrowing the key.
- **Storage scans have three callers implementing the protocol.**
  [Backup](../cntrl/browser/backups.py#L575), [mirror](../cntrl/emulator/mirror.py#L130)
  and [storage reporting](../cntrl/browser/storage_info.py#L145) duplicate
  SCAN/NEXT sequencing. Share a client operation and leave filtering with
  each caller. This also removes the standalone reader's eager NEXT request.
- **File publication crosses module boundaries in both directions.**
  [backups.py](../cntrl/browser/backups.py#L526) imports `save_asset` from the
  CLI inside functions. [cli.py](../cntrl/browser/cli.py#L585) repeats the
  temporary-file, sync and hard-link sequence. Move that operation beside
  the existing byte writer. The sibling project's
  `reccy/runtime/files.py::atomic_output` is a useful streaming example.
  Its replace semantics would break exclusive downloads.
- **The backup module mixes separate jobs.**
  [backups.py](../cntrl/browser/backups.py#L713) combines capture, conversion,
  restore preparation, deployment and verification. Extract the offline
  preparation needed by issue 1 first. Rename `check_conversion` to describe
  validation of either manifest. Distinguish the `snapshot` mode flag from
  `snapshots`, the list of history revisions.
- **Factory help offers invalid combinations.**
  [Archive](../cntrl/maker/morningstar/mc/factory.py#L40) inherits restore
  options and rejects them at runtime. Share only creation fields. Use a
  common port-options model instead of making reset and boot changes kinds
  of `Info`. Verify help exposes only accepted options.

## User documentation

- [README](../README.md) promises switching without rebooting. The
  [boot instructions](../cntrl/maker/morningstar/mc/firmware/boot_switch/README.md#L7)
  describe a reset and USB disconnect. Tell performers to expect interruption.
  Replace the video placeholder and empty second introduction with links to
  installation, first preview and recovery.
- [Setup sync](../doc/setup-sync.md#L1) opens with ZIP backup and later uses
  directory restore. Pair each creation command with the matching restore
  command and show which replaces the collection. Put the firmware requirement
  beside the startup-count option and leave the wire command in protocol docs.
- [Factory instructions](../cntrl/maker/morningstar/mc/firmware-distribution.md#L30)
  should say explicitly that enable selects Morningstar and disable selects
  CNTRL. Explain what to do if stock upload fails after disk cleanup, and that
  the default archive omits original authoring files.
- [Documentation overview](../doc/README.md) starts with authorship commentary
  and future hardware plans. Start with choosing a view and navigating pages.
  Link to [the index](../doc/index.md) for individual tasks.
