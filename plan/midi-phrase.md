# Shared MIDI phrase storage and playback

Give the looper, file player and arpeggiator one C++ representation of a recorded phrase and one implementation of reverse traversal. Recording a loop, loading a Standard MIDI File (SMF) and capturing a mono arpeggio all produce a `MidiPhrase`. A consumer can play every timed event or select individual notes from that same phrase. A stopped loop can therefore become an arpeggio without copying its notes into a second phrase.

## Starting point

| Consumer | Current representation | Responsibility to keep |
| --- | --- | --- |
| [File player](../firmware/include/cntrl/midi_file.h) | Merges SMF tracks into a seekable index. Entries carry timestamps and, for SysEx, references into the source file. File playback and reverse event access both interpret that index. | Parse SMF timing, tempo changes and track order. Stream large files and SysEx with bounded work per service call. |
| [Looper](../firmware/include/cntrl/midi_looper.h) | [CompactLoop](../firmware/include/cntrl/midi_compact_loop.h) packs times, MIDI bytes and packet groups into RAM. It prepares reverse metadata on demand. | Capture against the pedal clock, retain a stopped loop, repeat at the recorded boundary and export SMF. |
| [Arpeggiator](../firmware/include/cntrl/midi_arpeggiator.h) | Mono capture and import build banks of note segments and expression groups. Poly mode selects from currently held notes. | Select notes in the configured order, schedule attacks on its grid, apply gate length and manage sounding voices. |

## Phrase contract

The following is an interface sketch. The writer operates on a candidate phrase until finishing succeeds. Readers bind to a finished phrase and keep independent positions.

```cpp
class MidiPhrase {
public:
    enum class Direction { forward, reverse };

    TimeBase time_base() const;
    uint64_t duration() const;
    WriteResult append(uint64_t time, const MessageGroup& messages);
    WriteResult finish(uint64_t end_time);
    EventCursor events(Direction direction) const;
    NoteView notes(Direction direction) const;
};
```

- Store each timed MIDI message once. Preserve ordering at equal times, input identity where capture uses it, and the boundaries and packet order of compound messages. Support both short messages and streamed payloads. Control changes, clock, SysEx and expression during rests remain available to event playback.
- Store the time base and end time explicitly. Live loops use musical time. File import retains the existing choice of musical or elapsed time and performs SMF tempo conversion once. A four-beat loop with its last release on beat three still repeats and reverses over four beats.
- Use one record encoding, writer and decoder over bounded RAM or seekable storage. Build from the compact loop's short-message representation and sparse offsets. Keep variable-size payloads out of fixed-size note records. For file-backed SysEx, retain the source file for as long as a cursor can read its payload. The internal phrase format does not replace SMF as the saved interchange format.
- A note view identifies an attack, its paired release and the applicable expression by event references. It supports selecting a note by rank for arp order as well as walking attacks in time order. Materialize only the indexes a consumer needs. Keep channel-wide pitch bend and pressure as channel events even when several notes refer to them. Polyphonic key pressure also matches pitch. Preserve the arp's expression state at attack and its scaling of expression offsets into the gate.
- Transport owns the clock, output reservations, backpressure and stop cleanup. Apply the existing `PlaybackTransform` at emission so transpose and output-channel mapping affect attacks, releases and expression together. Stored and exported events retain their original pitch and channel.

## One reverse traversal

For duration `D`, the interval from `on` to `off` becomes `[D - off, D - on]`. In an eight-beat phrase, a note from beat one to beat three plays from beat five to beat seven. Use the paired attack velocity when the old release becomes an attack. Both the event cursor and the note view use the same pairing, time mapping and boundary ordering. Arp step order and gate remain independent of phrase direction.

Reverse walks logical events from the far boundary. Preserve packet order inside a compound controller message and byte order inside a complete SysEx message, including one split across SMF chunks. Preserve the existing previous-value handling for pedal controllers 64 through 69. Give equal-time attacks, releases and adjacent groups a deterministic order, including at a loop wrap. Keep retry state on the cursor so a blocked output resumes at the pending packet.

**Pair the oldest matching attack first.** For overlapping attacks of the same pitch on the same channel, the first release pairs with the oldest outstanding attack. This follows the loop reverse index and arp file import. With attack velocities 30 and 90 in that order, reversing two subsequent releases emits attacks with velocities 90 and 30. Characterize unmatched releases, notes still held at the end and controller state at the boundaries. Preserve source-specific capture or import rules where required and put the interpretation of a finished phrase in one place.

## Migration order

1. **Establish the baseline.** Feed equivalent material through current file, loop and arp entry points. Record emitted packets and times in both directions where supported. Include trailing silence, same-time events, distinct attack velocities and note expression. Measure peak RAM, loop capacity, indexing work and reverse-start cost with the existing looper measurement and native suites.
2. **Move the looper first.** Introduce the RAM phrase writer and forward/reverse event cursors from the compact loop implementation. Preserve stable insertion of late capture groups and reserve the whole group before publishing it. Move loop playback, direction changes and SMF export to these records. Replace the old compact loop storage and reverse path as their last callers move. Verify that a failed capture or reverse-index allocation leaves the previously playable phrase intact.
3. **Move the file player and file-based MIDI streams.** Keep the SMF parser and incremental track merge. Have them feed the same phrase writer on seekable storage. Replace the file-specific index reader, reverse iterator and direct reverse logic in playback with the shared cursor. Preserve streaming, tempo, end-of-track silence, output stalls and cancellation. Keep recording to SMF on its existing path. Verify that a large file starts and plays within the pedal's RAM budget.
4. **Move mono arp capture and import.** Record live input into a candidate RAM phrase. For a stopped loop or loaded file, bind the note view directly to the finished phrase and keep its backing storage alive through the last scheduled release. Replace segment banks and copied expression payloads with event references. Preserve the previous live capture across an import, and release borrowed storage on stop or failed import. Poly arp keeps its held-key set for live input. Any stored material it consumes uses the same note view.
5. **Remove remaining duplicate paths and qualify the pedal.** Trace Recorder Scene Loop, Play file and Use Mono Arp, standalone playback, and file-based MIDI streams through the new types. Verify that no consumer keeps a private stored phrase or reimplements reverse note or controller conversion. Compare final RAM, flash size, supported event capacity and worst service time against the baseline before accepting the migration.

## Acceptance checks

- Write equivalent phrases to both backing stores. Compare ordered output, due times, duration and exported loop contents. Verify forward and reverse across silence, retriggers, overlapping channels, sustain and compound groups. Exercise split SysEx through the file path.
- Use the same phrase for straight playback and arp playback. Verify note selection, reverse onset and release, expression at attack and during the gate, plus standalone channel messages in straight playback. Include transpose and output-channel remapping and verify the stored phrase is unchanged.
- Exercise stop, direction change, looping, output stalls and cancellation with sounding notes. Check for duplicate attacks, lost releases and stuck controllers. Keep a stopped loop while working with a file, then play the original loop again.
- Extend the existing [file](../firmware/test/test_midi_file.cpp), [loop](../firmware/test/test_midi_looper.cpp), [arp](../firmware/test/test_arpeggiator.cpp) and [reverse stream](../firmware/test/test_midi_stream_reverse.cpp) tests at their normal entry points. Use the [looper measurement](../firmware/test/measure_midi_looper.cpp) and the target firmware build to check the resource budget. Each cutover should pass its consumer's tests before the next one begins.

## Resource comparison

The host looper measurement uses the same optimized test program against the headers from `3c213baa` and the shared phrase implementation. For a 512-event note loop on one output, both versions retain 3,584 bytes of MIDI records. The initial packed layout reduced phrase allocations at rest from 3,672 to 3,664 bytes and raised peak checked allocation from 5,560 to 7,088 bytes. With separate timestamp and MIDI-byte buffers restored, the retained allocation is back to 3,672 bytes and the peak is back to 5,560 bytes. Reverse preparation peaks at 4,512 bytes with separate buffers and the shared reverse index, compared with 4,504 bytes in the packed layout and 4,520 bytes at baseline.

In seven alternating runs comparing packed and separate buffers, the median of the per-run maximum receive time went from 4.1 to 2.0 µs. The median of the maximum poll time went from 19.8 to 18.5 µs and the median reverse preparation time went from 14.2 to 12.9 µs. Individual timings varied with host scheduling. Physical pedal service latency has not been measured.

The MC6 Pro baseline link uses the archived `3c213baa` headers with the same target sources and toolchain. The firmware linked successfully. The baseline package export stopped at a catalogue mismatch between the archived headers and the current language packs. The application link reports the following sizes in bytes.

| Region | Baseline | Shared phrases | Change |
| --- | ---: | ---: | ---: |
| Flash code | 485,600 | 487,920 | +2,320 |
| ITCM use | 192,492 | 191,292 | −1,200 |
| ITCM headroom | 4,116 | 5,316 | +1,200 |
| DTCM use | 315,648 | 316,000 | +352 |
| RAM2 static use | 91,392 | 91,392 | 0 |

## Implementation checks

- The looper, file player and live Mono Arp use [one phrase codec](../firmware/include/cntrl/midi_phrase.h). A loop export and re-import compares forward and reverse event ordering, timestamps, overlapping pitches and pedal values. A separate looper test injects a reverse-index allocation failure and plays the retained take afterward.
- The [file player tests](../firmware/test/test_midi_file.cpp) exercise split SysEx, reversal, and cancelled or blocked delivery. A 16,384-event file indexes and plays with at most 32 index writes per service call and within a 4 KiB checked-allocation budget in the host fixture.
- [Mono Arp tests](../firmware/test/test_arpeggiator.cpp) check note and expression references, late controller insertion, output remapping and the same reversed phrase in RAM and file backing. The [file integration tests](../firmware/test/test_midi_stream_files.cpp) also enter through the file and stopped-loop transports, verify the source survives playback, and exercise independent file-based MIDI streams.

## Additional work beyond the prompt

None.
