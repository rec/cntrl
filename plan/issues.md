# CNTRL issue inventory

## Review of ad273fe

Reviewed the fetched main revision on 2026-11-29. This pass traced firmware installation and recovery, distribution discovery and caching, host MIDI cleanup, emulator audio, embedded timing and score persistence. Findings below come from source inspection unless an observed failure is identified. The earlier inventory follows with its original evidence and revision.

### Resolution

The eleven items below were addressed together. The upload and enumeration calls
have separate deadlines, and the installer checks pedal state after an upload
timeout. The earlier description of item 2 overstated the exception path.
The uploader already converted enumeration exceptions into results. It now
distinguishes transient enumeration failures from invalid images.

For item 6, the flash installer now takes one per-account lock before
preparation and holds it through backup, upload, recovery, and verification.
Concurrent invocations exit before starting a second installation.

For stock rollback, the selected pedal's Morningstar USB identity stops further
writes. A nonzero uploader exit leaves the exact stock version unverified.
MIDI disconnect sends a bounded set of note and pedal releases and sends All
Sound Off on channels with overlapping outstanding Note Ons. Memon retries
a failed score save at most once per second during play, plus once on exit if
the storage path is available.

### High priority

1. **An updater that stops responding can strand the installation in the bootloader.** Board enumeration and the upload itself use synchronous subprocess calls without timeouts. The reconnect deadline cannot run until these calls return. Bound enumeration and supervise upload progress separately. After an uploader stalls, establish the physical unit’s state before considering another write. Exercise this with a fake uploader that never returns from listing and another that stalls after accepting an image. [Uploader](../cntrl/maker/morningstar/mc/firmware_upload.py#L218) · [Recovery loop](../cntrl/maker/morningstar/mc/flash_target.py#L304)

2. **A USB enumeration race bypasses recovery.** A retry checks for HalfKay, then the uploader enumerates the unit again. If it disappears between those checks, the uploader raises an exception. The retry loop handles returned results only, so the remaining attempts and first-install rollback are skipped. Distinguish transient enumeration failures from invalid images and identity mismatches. Test a disappearance between the two listings followed by the same serial returning. [Upload preflight](../cntrl/maker/morningstar/mc/firmware_upload.py#L220) · [Retry dispatch](../cntrl/maker/morningstar/mc/flash_target.py#L312)

3. **Successful stock rollback can trigger another stock write.** The installer observes the selected pedal running Morningstar firmware but also requires a zero uploader exit to stop. A late USB error can therefore send a working pedal back into HalfKay and eventually produce manual-recovery instructions. Define which stock identity and version observations establish success, and test a nonzero exit followed by verified stock boot. [Rollback decision](../cntrl/maker/morningstar/mc/flash_target.py#L339)

### Correctness and resource use

4. **Controller discovery treats disposable exports as installed controllers.** The recursive manifest search includes old distributions under device build directories. The November 27 flash encountered this with one connected MC6 Pro and required direct adapter invocation. A malformed unrelated manifest can also abort discovery because every candidate is parsed. Search only canonical adapter locations and test with an old nested export present. [Controller discovery](../cntrl/firmware/distribution.py#L87)

5. **Failed recovery advertises a nonexistent backup directory.** With `--recover-from`, the verified backup lives under the original installation. After another failed upload the message constructs a path under the new installation instead. The new receipt also cannot serve as the next recovery input because validation requires its backup to live under its own directory. Carry the verified backup location into the error and identify the reusable installation explicitly. Test two consecutive failed recoveries. [Receipt validation](../cntrl/maker/morningstar/mc/flash_target.py#L141) · [Failure message](../cntrl/maker/morningstar/mc/flash_target.py#L330)

6. **Concurrent uploads can associate a result with the wrong flash record.** The uploader appends the attempt heading before launching the process, then appends the outcome without an attempt ID. If two uploads overlap, the first outcome can appear under the second heading. Reconnect records already identify the attempt. Include the same ID in each upload outcome and check the interleaving A starts, B starts, A finishes. [Flash record writer](../cntrl/maker/morningstar/mc/firmware_upload.py#L239)

7. **An oversized or continuously streaming stock download can exhaust disk, then RAM.** The cache fills a temporary file until EOF, then reads the entire file into memory for hashing. A socket timeout does not bound total bytes while data continues arriving. Hash incrementally, enforce a limit derived from the supported stock image, and check cleanup on an oversized response. [Stock cache](../cntrl/firmware/distribution.py#L104)

8. **MIDI shutdown work can grow without bound for a single note.** Every repeated Note On increments a count. Disconnect sends one release per outstanding count synchronously before closing the port. An unbalanced stream can make disconnect or shutdown take arbitrarily long even though the number of MIDI keys is bounded. Test repeated Note On without Note Off and establish a bounded cleanup policy that also releases sustain. [Tracking and cleanup](../cntrl/emulator/host_midi.py#L65)

9. **A temporary audio failure silences Memon for the remaining emulator session.** A missing output device or short write calls `fail()`. It sets a flag that every subsequent note checks, and `clear()` never resets it. Attaching an output device or reopening the game cannot recover that audio object. Reattempt initialization on device change or explicit game re-entry and retain unwritten samples after a recoverable short write. [Audio lifecycle](../cntrl/emulator/memon_audio.py#L75)

10. **A failed high-score save suppresses another attempt for that score.** The page host advances its last-attempted score before the SD write succeeds. If storage recovers during the same visit, the comparison skips subsequent saves, including on exit. A power cycle then loses the score. Track successful persistence separately from retry timing. Check a failed sync followed by a working card and no higher score. [Page host](../firmware/include/cntrl/ui/page_host.h#L750) · [Score storage](../firmware/include/cntrl/ui/memon_score.h#L35)

### Maintainability

11. **The name `looper_button` conceals its role as a multi-page input dispatcher.** The function handles Memon, Doom, calibration, language, Pong and banked controls before reaching other page logic. A maintainer changing game navigation has to discover the looper path and preserve its consumed-event conventions. Name the entry point for page input and extract cohesive handlers as those pages change. Check both consumed inputs and fallthrough to ordinary navigation. [Page input](../firmware/include/cntrl/ui/page_host.h#L82)

## Earlier inventory

Source reviewed: `01afbc4eb920b9d66e795906dc32b2de5247fd41` from `origin/main`.
This is a static review of firmware, the Python CLI, emulator, packaging and
selected hardware notes. A **code finding** follows from the implementation;
its consequences have not been reproduced unless stated. A **risk to verify**
has an additional dependency or evidence gap. Priorities reflect impact and
likely exposure. Deliberately deferred pedal navigation is outside scope.

## P2 | Reliability, correctness and recoverability

11. **Live input history grows while recording (mitigated).**
    [Replay recording](../doc/emulator.md#deterministic-replay) is off by
    default. During capture, each input port stores the original MIDI bytes
    and one 64-bit timestamp per completed message. Export expands running
    status and writes one event at a time.
    An active recording still grows with input traffic.

14. **Verify keyboard overflow feedback on the pedal.** The name editor
    shows a localized warning after the queue drops a key, while retaining
    queued edits. The native regression fills the queue and verifies the
    warning. Verify on the pedal with a USB keyboard under simultaneous
    SD and display load.

## P2 | Distribution and release risks to verify

17. **First-party licensing and vendor image handling lack a clear release
    boundary.** The reviewed tree has asset-specific notices but no root
    project license or license declaration in [package metadata](../pyproject.toml).
    Separately, the [distribution plan](firmware-distribution.md#L24) explicitly
    retains a cached stock download while repository instructions prohibit
    preserving vendor firmware. Record the owner's intended license and
    resolve the retention policy. Verify package contents, caches and release
    artifacts against that decision. These are provenance and policy gaps,
    not conclusions about infringement.

## P3 | Maintenance and performance

21. **Historical setup snapshots have no retention limit (risk to verify).**
    [Sync snapshots](../cntrl/patch_chooser/setup_sync.py) create new
    directories with source and setup copies. A two-setup round-trip test
    retained five snapshots and conversion records using 320 KiB on disk.
    Measure growth during show use before choosing a retention policy that
    preserves current baselines, pending recovery and intentional backups.
    The [native build cache](../cntrl/firmware/native_cache.py) now has a
    separate 2 GiB limit for generated executables.

## Hardware and lifetime follow-up

- The [physical scrolling investigation](scrolling-bug.md) records an
  unresolved leftward fringe. Keep this as a hardware reproduction item.
  The source review does not establish whether today's firmware still
  reproduces it or what causes it.
- No confirmed use-after-free was found in the sampled allocation and language
  paths. Language lookup and localized font views borrow the active pack's
  storage, which [Languages::finish](../firmware/include/cntrl/ui/languages.h#L138)
  swaps and then releases. Verify that pending draws and other consumers
  cannot hold a view across a language change, using sanitizer checks on
  native code and a separate device check around display DMA. Audit other
  firmware ownership paths separately before making a general lifetime claim.
