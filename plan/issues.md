# CNTRL review resolutions

The numbering follows the review of `b99eb7b7`. The checks below cover host
behavior, simulated connections and native firmware code. Physical USB
transitions and interrupted writes on a real card still need hardware testing.

## Saving and recovery

1. **Empty collections and restore checks.** [ZIP extraction](../cntrl/browser/zip_backup.py)
   recreates the implicit setup directory. Verification and restore share
   [offline preparation](../cntrl/browser/backups.py) for setups, history,
   song libraries, selection, preferences, language packs and referenced assets.
   A valid checksum cannot excuse a missing selection. Space and device
   compatibility are still checked against the destination at restore time.
2. **Edits during capture.** Archive records the storage generation before
   reading. The device checks it when accepting cleanup. Any intervening save
   stops cleanup. See the [factory checks](../cntrl/maker/morningstar/mc/firmware/test_boot_selection.cpp).
3. **Song assets.** Capture walks both the active and undo libraries, including
   clips with extensions other than `.mid`, independently of `--copy`.
4. **Playback collisions.** Playback and stream indexes use the reserved
   `.cntrl-` prefix. Existing files at the former names remain untouched.
5. **Interrupted reset.** Factory status identifies the model and cleanup phase
   even when ordinary status is unavailable. Reset can resume. Archive refuses
   partial cleanup. See the [host tests](../cntrl/maker/morningstar/mc/test/test_factory.py).
6. **Delayed writes.** Creation syncs the completed ZIP and its parent directory
   on POSIX before verification. A sync failure stops the operation.
7. **Failed local saves.** Compiled output and replay exports use a temporary
   sibling. Publication follows a successful close and sync.
8. **Concurrent edits.** [Sync and recovery](../cntrl/browser/setup_sync_store.py)
   recheck each destination during publication and retain the journal on
   conflict. Independent editors can still race the final check and rename.
   The set of files is not an atomic transaction.

## Playback, memory and progress

9. **Failed block reads.** [MIDI storage](../firmware/include/cntrl/midi_files.h)
   invalidates before refill, publishes only successful reads and copies
   contiguous spans across block boundaries.
10. **Busy storage.** Failed starts release handles immediately. Storage polling
    closes finished and canceled players after cleanup.
11. **Lost USB sessions.** [Transport](../cntrl/browser/transport.py) reports
    an unknown outcome on session loss. A dropped response in the same session
    can still be retried with bounded backoff.
12. **Output starvation.** Generator visits resume at the next route and step.
    Queued output gets a delivery slot. With one slot the roles alternate.
    [Native tests](../firmware/test/test_midi_stream_files.cpp) exercise both
    small and production budgets.
13. **Borrowed nodes.** [CheckedList](../firmware/include/cntrl/checked_list.h)
    stops on an invalid donor move, swap or destruction. Nested lending is
    covered by [MIDI state tests](../firmware/test/test_midi_state.cpp).
14. **Long recordings.** [Replay capture](../cntrl/emulator/midi_history.py)
    spills each stream beyond 256 KiB to temporary storage. Export reconstructs
    MIDI framing and retains the take for repeated saves. Disk use grows with
    the recording.
15. **UTF-8 previews.** Font fitting removes complete code points. The
    [UI tests](../firmware/test/test_ui.cpp) cover accents and combining marks.

## Simpler implementation and help

16. Temporary ZIP captures write history once. Directory backups retain
    incremental checkpoints.
17. [Monitor polling](../firmware/include/cntrl/midi_monitor.h) advances an
    iterator and repairs it on disconnect, avoiding repeated walks from the head.
18. [Preview keys](../cntrl/emulator/preview_cache.py) track compiler inputs
    and selected dependencies separately from source archive provenance.
19. Backup, mirror and storage reporting share [one scan](../cntrl/browser/storage_info.py).
20. Downloads, assets and replaceable outputs share the sibling-file writer.
    Exclusive downloads still refuse to replace a file.
21. Restore preparation runs without a connection. Manifest validation and
    history records have distinct names. Capture and deployment remain separate.
22. Factory commands share port selection. Archive offers only creation options.

## User guides

23. The [quick start](../README.md) links to preview, installation and recovery
    and warns that switching firmware interrupts USB.
24. [Setup sync](../doc/setup-sync.md) pairs each backup with its restore,
    explains collection replacement and describes startup count handling.
25. [Factory instructions](../cntrl/maker/morningstar/mc/firmware-distribution.md)
    cover boot defaults, original files and recovery after an interrupted upload.
26. The [overview](../doc/README.md) starts with navigation and links to the
    task index.
