# Browser

The portable C++ implementation is under `include/cntrl/`. It contains no
Arduino headers or target pin numbers. `Hardware` accepts complete MIDI message
sequences and semantic panes; `BundledStorage` exposes setup records from one
indexed bundle and a persistent selection record. The State history stores
the bundle, selection, songs, preferences and language packs together.
`PatchExecutor` owns executable dispatch, ordered composition, pending delivery
and source pinning. Switch timing, browser activation and songs all use it.
The controller owns navigation, gestures, known program Undo and layout. A board adapter owns
scanning, electrical debounce, pixels, output queues and storage access.

Run host tests, including shared native programs with address and
undefined-behavior sanitizers, through pytest:

```bash
uv run --no-sync pytest
```

`make -C firmware test` runs the core `test/` pytest suite as a convenience.
The complete invocation above also includes manufacturer-specific tests. Shared
native tests have no separate runner, and fixture programs are built once per
pytest session.

The Python transport tests compile `test/document_server.cpp` and connect the
Python sender to the actual C++ receiver through a pseudo-terminal. They never
access a physical serial device. `test/show.golden` is the shared binary fixture,
stored as hexadecimal text; Python and C++ both verify it.

## Outgoing MIDI state

`midi::Sink::submit()` records each packet after the transport accepts it.
Patch actions, forwarded MIDI, expression pedals and diagnostics share this
path. Callers submit messages as before and can read the snapshot through
`Sink::state()`.

The snapshot contains a vector of used `OutputState` objects, each with a vector
of used `ChannelState` objects. Each channel stores used notes and controllers
in vectors, plus optional program, channel pressure and 14-bit pitch bend.
Channels use the MIDI wire numbering, 0 through 15. Repeated messages update
existing entries. Note Off, including zero-velocity Note On, removes the note.
Polyphonic pressure can create a note entry with unknown velocity. Empty
vectors allocate no element storage; vector capacity can be retained after
entries are removed.

All Sound Off, All Notes Off and the Omni/Mono/Poly mode commands clear the
channel's notes. Reset All Controllers invalidates controller values, pitch
bend and pressure, preserving notes and program. System Reset removes that
output's snapshot. SysEx invalidates the destination snapshot as well. These
snapshots describe accepted channel messages, including USB acceptance into its
transmit queue. Receiver acknowledgements and sustain-held voices require
information beyond these messages.

Switch indicators query the same snapshot. Recorded controller and pitch values
become uncertain after a Program Change until rewritten, while their last
accepted data remains available in the snapshot. Program-bank MSB and LSB are
captured when the program is sent. Standard NRPN selector/data-entry sequences
also establish parameter values. RPN values and incomplete NRPN data entry
have no inferred parameter value. Disconnects and cancelled pending output
invalidate the destination before further scheduler submissions.

Assignments addressing the same parameters share indicators and latched toggle
decisions. Selection-based `enter` and `exit` hooks run through the existing
executor, with `enter.override` optionally suppressing the selecting action.
See [switch controls](../doc/momentary-latched.md) for configuration and lifecycle.

## Live values

[Values](../doc/values.md) read the same MIDI snapshot through
`MidiState::parameter_value`. A relative send waits for the destination's
pending writes and invalidations before reading it. A switch triggered by a
CC carries the incoming number in its event queue and invocation, so another
message cannot replace it during a delay.

The optional `CVAL` section follows the counter section. Its 16-bit count
can be zero when a patch or display reads only existing sources. Each
definition occupies 71 bytes, including a 64-byte name, a Boolean type flag
and three signed 16-bit numbers for the initial value and bounds. Only
definitions travel in the document. The runtime keys live storage by setup
identity. On Cortex-M7 the first write reserves a table entry charged at 48
bytes and an array of two bytes per definition, rounded up to eight bytes
plus an eight-byte allocation header.

Patch kinds 22, 23 and 24 encode local changes, dynamic MIDI messages and
branches. A branch contains two child indices and a prefix expression up to
eight levels deep. The executor prepares both branches and records the
binding positions needed to skip the unused branch. During execution it
chooses once. See [the encoder](../cntrl/browser/values.py) and
[the firmware reader](include/cntrl/value_reader.h).

## Shared test fixtures

Run `uv run scripts/regenerate_fixtures.py` to regenerate `firmware/test/show.golden`,
`display.golden` and `actions.golden` after changing the compiled document format
or fixture inputs. The generator shares the switch-assignment builders used by
the action tests. Review the resulting fixture changes and run `uv run pytest`.

## Host command

Install the Python distribution with `uv tool install cntrl-VERSION.whl`, or use
`uv run cntrl` in this checkout. Python 3.13 or later is required. Serial upload
currently supports POSIX systems, including macOS and Linux.

```bash
cntrl compile examples/browser/patches.toml \
  --definitions examples/browser/definitions.toml \
  --table examples/browser/table.toml \
  --table examples/browser/tags.toml \
  --target TARGET.json --output patches.bin

cntrl backup --directory backups/before-flash --port /dev/YOUR_SERIAL_PORT
cntrl backup restore backups/before-flash --target TARGET.toml --port /dev/YOUR_SERIAL_PORT
cntrl backup verify backups/before-flash --target TARGET.toml --port /dev/YOUR_SERIAL_PORT
cntrl device.status
cntrl status disk-speed
```

Use [project copy](../doc/state.md#copy-the-whole-state-to-the-pedal) to compile
and transfer the whole State to the running application.
[Project sync](../doc/sync.md) brings changes back to the project. Close other serial users before
transferring data. A status response reports format version, active byte
count and CRC32. Recheck status after a power cycle to verify persistence.

`backup --directory` reads the pedal without changing its saved data. The destination
must not exist. It receives `selected.txt`, `catalogue.txt`, `status.txt`,
`songs.bin`, retained song undo data, history snapshots and reservations, and a
`setups/` directory containing current setup binaries and editable TOML exports.
Fonts, movies and MIDI recordings are included. Current firmware also provides
raw journal/adapter recovery data. `backup.toml` records file digests and whether
the capture is complete. Invalid content is retained raw where possible and
prevents the backup from being accepted as complete. Interrupted backups remain
marked incomplete; use a new destination when trying again. Firmware images
must be retained separately using the existing build/flash tools.

`backup convert` upgrades a supported development backup offline into a separate
directory and records its digests in `conversion.toml`. `backup restore` first
retains a recovery backup of the pedal, then stages the merged setup bundle,
history, song library and selection for one journaled activation. Referenced
assets must be present, space for staging is checked, unrelated setups and
history are retained, and recording-name collisions with different bytes fail.
See [Restore a directory backup](../doc/recovery.md) for recovery commands.

After flashing, `backup verify` requires a READY response for the document version
used by the installed host code, the same selection and catalogue, and identical
setup binaries, font and animation assets, and song-library bytes. It reports the first mismatch
as an error and never restores or recompiles data. A backup from an older format
must be converted separately before it can pass verification against new-format
firmware. Verification compares normalized supported documents while retaining
opaque records; it does not recompile musical operations from current defaults.

Add files to the same setup with `cntrl --offline project.configs.setup.Evening += jazz.toml`
and `cntrl --offline project.configs.setup.Evening += classical.toml`.
When compiling directly, use a standalone ` + ` to combine expressions,
as in `cntrl compile jazz.toml + classical.toml --target TARGET.toml --output patches.bin`.
The host setting `avoid_confict` defaults to true: recursively merge dictionaries,
concatenate lists and let later scalars overwrite earlier values. With
`--no-avoid-confict`, differing lists/scalars are errors; equal values are retained
once. Incompatible types are errors in both modes. Diagnostics accumulate before
any uploads. `--table` remains repeatable and each occurrence accepts expressions.

Names are 1..63 filename-safe printable ASCII characters, ordered and matched
case-insensitively, with display capitalization retained. Case-only duplicates
are rejected. For editable files, bring the pedal’s State into a project
with `cntrl project sync` and apply the reviewed import.

`cntrl setup.current` prints the persistent selection. Assign a name to select
it, or use `+= 1` or `-= 1` to cycle alphabetically. Selection never sends MIDI.
In a project, `cntrl setup -= Evening` removes Evening from the State.
Deleting the active setup selects the earliest remaining name. Deleting the
final setup is legal. When the resulting State is copied to the pedal,
all three screens say `No setups`, normal controls are silent and management
remains available. Invalid catalogue entries are reported rather than silently
treated as an empty card. No automatic migration of old single-show files occurs.

Listings show commit dates as local `YYYY-MM-DD HH:MM:SS`, or `unknown`. Copy
syncs the pedal's clock from the Mac. Without a persistent clock, on-pedal edits
after an offline reboot have unknown dates. A compile/copy batch is one bundle;
the complete replacement is validated before it becomes the bootable copy.

Both TOML and JSON accept the same show, definition and table structures.
User-adjustable controller settings belong in the show configuration whenever
possible, rather than firmware build options.
Set top-level `brightness = 192` in a TOML show, or `"brightness": 192` in JSON.
It defaults to 192 and accepts integers from 0 (off) to 255 (maximum PWM).
The controller applies it when the show is uploaded and whenever that show loads
at startup. Changing it requires a show upload, not a firmware rebuild.

An **instrument profile** names an instrument's bank mappings and optional SysEx
references. Declare profiles in `definitions.profiles` and select one with
`profile = 'default'` on an instrument or program-table entry. The former
instrument-level `setup` and `definitions.setups` keys have been renamed; update
existing source files to the new names. Performance setups and `cntrl setup`
commands retain their names. Compiled setup documents are unchanged, and
editable exports use the new profile keys.

A performance setup can carry its own tags:

```toml
tags = ['live', 'studio']

[tag_styles.sax]
foreground_color = 'yellow'
```

Setup tags default to an empty list and accept the same comma/colon-separated
string shorthand as patch tags. They describe the setup itself; patches do not
inherit them. Compilation, downloads and revision history preserve them as
metadata. They do not currently filter or reorder the pedal's setup list.
Style definitions now use `[tag_styles.NAME]` instead of `[tags.NAME]`, including
in song libraries. Patch and program tag lists retain their existing meaning.

Program numbers use 1..128 and channels 1..16. Definitions associate each
instrument/profile pair with explicit bank mappings. Table entries identify
`instrument`, `profile`, `program` and optional `bank`. When a table record omits
`instrument`, loading the file supplies its filename stem. Explicit values are
preserved. The program files, `instr/vl70m.toml` and
`instr/patchman.toml`, instead identify instruments by table key and programs
by bank key and array position. Tables join in command-line
order, filling missing metadata, combining tags in first-seen order, and
reporting conflicts. SysEx references are never read or included in the binary.
Personal program tags are separate from these program files: also supply
`--table instr/tags.toml` to include those classifications.

Regexes search within original synthesizer `name` values, never display labels.
Zero matches always fails; multiple matches fails
unless `take_first_match = true`. The first match follows table-file and entry
order. An explicit bank filters the search. Name matches inherit their table
bank; numeric PCs with no bank send no bank selection.

`name` is the original synthesizer patch name. It can be supplied directly on a
numeric show patch when no library name is available, but cannot replace a
different known library name. To change only the displayed text, use optional
`display_name` on the program description (table entry) or on the show patch.
Display precedence is show patch `display_name`, program `display_name`, then
original `name`. If none is supplied, numeric patches use `PC N` or
`Bank B / PC N`. Display labels never change the MIDI address or regex lookup.

For example, a table entry can have `name = 'Trumpet 2'` and
`display_name = 'Muted Trumpet'`; a show patch selecting that program can use
`display_name = 'Opening solo'`. All three values are retained separately.
Resolved downloads embed the used program descriptions in
`definitions.programs`, alongside `definitions.profiles`, and retain each show
patch's own `display_name`. They recompile without the original library files.
Font sizing and precomputed offsets use the final display label only; a hidden
original name is preserved as UTF-8 metadata without display-character limits.

A sequence uses `{ patches = [...] }` and runs its children in order.
State changes use `operation`, for example `{ operation = 'brightness', value = 192 }`.
To switch firmware, use `{ operation = 'stock-firmware', exit_buttons = 'A+F' }`.
MIDI messages use `type`. Use `'clean'` for a local reference or
`{ document = 'live', patch = 'clean' }` for a patch in another setup. Named definitions use `patches`;
ordered browser entries use `patch_lists`. Strings select named patches in
every patch position. Program-name lookup in Browser patch lists uses an explicit
`{ name = 'Flute' }` table. Delimiter shorthand and bare-list sequences are rejected. See
[the Patch schema and format 21 authoring changes](../doc/patches.md) for MIDI,
state, composition, switches and stable references. Independent authoring errors
are reported together before any binary is written. Display text is checked
against target capabilities.

Volume is CC7, 0..127. Pan is CC10, -64..63 plus 64 on the wire. A send emits
bank MSB, bank LSB, PC, volume and pan in that order, omitting unspecified values.
Acceptance means the local output queue accepted the complete sequence, not
that the receiving instrument acknowledged it.

## On the controller

The target maps four physical buttons to send, browse patches, undo and browse
patch lists. Browsing wraps within its collection and retains one cursor per list.
Browsing only changes NEXT. Send executes the candidate and leaves NEXT
unchanged. A simple program selection records a known program Undo entry.
Composites and side effects clear unsafe program history rather than invent an
inverse. Undo restores the latest known program selection by restoring that
instrument's previous selection, leaving other instruments unchanged. If its
previous selection is unknown, that send blocks Undo without changing history,
the candidate or the current patch. The centre pane retains the restored patch
after a successful Undo. A circle behind the candidate title text indicates that
Undo can restore a known previous selection; it is absent at a first-send barrier
and while the controller is executing a patch.

On the performance page, a successful send press that changes the instrument's
last-sent program or bank sets all screens to maximum brightness until send is
released. Release restores the configured brightness immediately, with no minimum
flash duration. The first send counts as a change because previous state is
unknown. Repeated program/bank selections and failed sends do not flash. Leaving
the performance page or changing the active setup also ends the brightness boost.

UNDO previews the next restoration target. SENT shows the last selected or
restored patch. Screens contain only patch list and patch, not titles or instrument
labels. Undo without a restoration leaves SENT unchanged
while history remains; emptying history blanks UNDO and SENT. A new show and
startup both clear history and select the first candidate without sending MIDI.

With `fast_debounce = true` (the default), browse buttons step on the first
sampled edge; debounce suppresses subsequent bounce. With it disabled, they
step after stable electrical debounce. Holding one repeats
after `navigation.hold_delay` (default 1.5 seconds), then every
`navigation.repeat_interval` (default 1 second). Pressing undo while a browse
button is held steps backward immediately and suppresses undo. Browsing stays
backward only while undo remains held. Releasing undo restores forward browsing
and restarts the hold delay. Delayed polls never produce a burst of catch-up
steps. Physical assignments are documented in the target's firmware guide.

In management, A/B browse, C confirms and F goes back. Choose a setup, then
Select or Edit. The numeric editor chooses a patch, a field and its value.
Program, bank, volume and pan belong to that patch; channel belongs to its
instrument alias; brightness and idle timeout belong to the whole setup. Bank
cycles through that instrument's declared mappings and None. Volume and pan
can also be None. F from patch selection offers Save/Discard/Cancel. No edit
auditions or sends MIDI; only Save updates storage. USB operations that could
displace unsaved edits return `unsaved-edits`. Text/font/routing edits are not
included. Management uses built-in readable typography even without a setup.
Management uses a 16-pixel Arimo font, twice the performance-independent
editor's original size. Labels and values occupy separate screens; long names
wrap at 12 characters per line within the padding, without truncation.

A+D used to wake the pedal does not open management. Release the complete wake
gesture, then press A+D again. During screensaver entry, buttons consume the
complete wake gesture and cancel the fade without a musical action, except C
on the performance page: C cancels the idle fade and sends normally. Successful
program-change feedback bypasses fading and applies at the button edges, including
a quick press/release. Startup-animation dismissal still consumes its gesture.

## Pages, displays and line styles

The default `patch` page reproduces the patch list and patch-name display. Undo,
sent and next supply their own patch to that page. The same generic text-line
renderer also draws management, empty-state and error messages.

```toml
contrast = 0.6
pad = 4

[style]
font_name = 'Arimo'

[patch_views.patch]
fields = ['patch_list.name', 'display_name']

[displays.undo]
view = 'patch'

[displays.sent]
view = 'patch'

[displays.next]
view = 'patch'

# Optional overrides:
# [displays.next.style]
# background_color = '0x002040'
# [patch_views.patch.line_styles.display_name]
# font_name = 'ComicRelief'
```

Field names share one namespace. Built-in patch attributes are `patch_list.name`, `tags`,
`display_name`, `name`, `program`, `bank`, `volume`, `pan` and `instrument` (the
routing alias). Built-in global settings are `brightness`, `splash_movie` (enabled),
`is_midi_interface`, `screensaver_timeout`, `navigation.hold_delay`,
`scrolling.horizontal_duration` and `scrolling.vertical_duration`.
These read the current document, including numeric edits. Additional shared
display values are defined as `[parameters.tempo]` with `value = 120` and an
optional `style` block; they are configuration values, not a tempo engine.
Their names must not collide with built-ins. Patch views list names in display order;
unknown or duplicate names are rejected. Absent/empty values are omitted, while
zero and false remain visible. A page supports at most 16 fields, further
limited by the available display height.

Each partial style supports `foreground_color`, `background_color`,
`font_name` and `icon`. Resolve properties independently: show style, display, page,
ordered tags, program, patch, shared parameter (where applicable), then
page field overrides. Omitted properties retain the earlier value.

Apply program tags in listed order, followed by patch tags in listed
order; later explicit properties win. A locally repeated tag applies again.
The `tags` field displays the unique first-occurrence membership list and
uses tag styles without program/patch overrides. Navigation headings and
global fields do not acquire patch styles. There are no tag priorities.
See [formatting](../doc/formatting.md) for the complete contract.

For example, the program can declare `tags = ['sax']`, while a patch that
sets up the whole board adds `tags = ['whole-system']`. That patch displays
`sax, whole-system`; another use of the same program displays `sax`. Tags
classify objects and supply styles; they do not cause MIDI or mixer actions.
Downloads preserve only each object's explicit assignments, with shared tag
definitions. Program tags joined from multiple table files form a union.

Configuration fragment:

```toml
[tag_styles.sax]
foreground_color = 'yellow'

[tag_styles.whole-system]
font_name = 'CourierPrimeBold'

[[definitions.programs]]
instrument = 'synth'
profile = 'default'
program = 1
name = 'Sax'
tags = ['sax']

[[patch_lists.'Song 1']]
type = 'program-change'
instrument = 'synth'
program = 1
tags = ['whole-system']

[patch_views.patch]
fields = ['patch_list.name', 'tags', 'display_name']
```

The default font is `Arimo`, default padding is 4, and default colors are
black on white. Set the show font with `[style].font_name`; each display may
override `pad`. Each line independently uses the largest available bitmap face
that fits its width and equal share of the padded height, preserving proportions.
There are no authored sizing controls. Performance pages reject initial overflow;
management retains wrapping/clipping. Numeric edits wider than their compiled
face are clipped. Styles support optional `icon` image-file references; omission inherits and an
empty string suppresses an inherited icon. Image rendering is deferred.

The compiler measures each line with its own font and stores centered offsets.
The pedal recalculates horizontal centering for mutable numeric/global fields.
Vertical spacing uses the current nonempty rows. Each line's background fills
its horizontal band inside the padding; band boundaries split the gaps halfway.

The whole screen is filled with its background, including empty history panes.
Text is clipped to the rectangle inset by `pad` on every side. Runtime errors
retain the center screen's colors/padding and use its left inset.

The leftmost candidate patch name is stippled when its instrument, program and
bank-select address match the most recent successful send for that instrument.
All populated history lines on the rightmost screen are stippled. The candidate
heading and the center screen keep their normal rendering.
Names/tags are not part of this comparison; the same addressed patch can
appear under different names. Sending to another instrument does not clear it.
Undo updates it only when a restoration is actually sent. A failed send does
not change it, and starting a new show clears known selections. Pressing C on a
greyed-out patch does nothing: it sends no MIDI, adds no history entry, and
triggers neither a transition nor brightness feedback.

The stipple preserves the resolved foreground color and exposes the
line's background at pixels where `(x + y) & 1` is nonzero. Masking follows
composition of all glyphs, so overlapping letters share a consistent pattern.
Stippling leaves background and padding colors unchanged.

Colors accept `0xRRGGBB` or case-insensitive names: black, white, red, green,
lime, blue, yellow, cyan/aqua, magenta/fuchsia, silver, gray/grey, maroon, olive,
purple, teal, navy and orange. Green is 0x008000; lime is 0x00FF00.
Distance is Euclidean RGB distance divided by `255 * sqrt(3)`, so black/white
distance is 1. This is not perceptual luminance contrast. A distance <= `contrast`
warns without rejecting the show; `contrast` defaults to 0.6 and accepts 0..1.
When only one color is supplied, the other starts at its RGB complement. The
compiler chooses the smallest uniform integer brightness shift (with channel
clamping) reaching the threshold. If no such shift works, it uses the furthest
RGB-cube corner, warning if that distance is still <= the threshold. Contrast is
computed in input 8-bit RGB; encoded display colors are rounded down to RGB565.

Text lines share the unused height inside the padding evenly: for N nonempty
lines, H is the remaining height divided by N. The top and bottom gaps are H/2,
and each gap between lines is H. Wrapped rows count separately, and each line
uses its own font height. Positions are rounded to whole pixels. If the text
exceeds the available height, extra gaps are zero and clipping still applies.
The renderer computes these positions from the complete pane; compiled row-y
values do not determine vertical spacing.

## Binary and transfer protocol

### Which versions have to match?

Read `CNTRL READY 48` as “this firmware expects setup schema 48”.
The USB frame version is 1 and the persistent file format is d46.
All three can change independently. The Git revision reported by
`cntrl version` identifies the build. No transfer requires equal Git revisions.

| Check | What passes |
| --- | --- |
| [USB frames](include/cntrl/usb_session.h) | Both ends require version 1. The pedal returns status 3 for an unsupported version. The [host](../cntrl/browser/transport.py) also checks block size, lengths, checksums and session sequencing. |
| [Status and capabilities](include/cntrl/documents.h) | `CNTRL STATUS` reports the setup schema. When global settings are ready, it also advertises `device_globals=1`, `language=1` and `name_and_contact=1`. The host checks individual features as needed. |
| [Values](include/cntrl/documents.h) | For setups using `CVAL`, the host requires the reply `CNTRL VALUES 1` to `CNTRL VALUES` before transfer. This query also works during recovery with no active setup. |
| [Uploads](../cntrl/browser/transport.py) | For wrapped documents the host asks `CNTRL FORMAT` and requires d46 (32814) and the requested kind. The current reply is `CNTRL FORMAT 32814 1 2 3` for setups, bundles and songs respectively. |
| [Live mirror](../cntrl/emulator/mirror.py) | The pedal must identify its model, match any requested controller and report exactly d46 in `persistent_format`. |
| [Verification after flashing](../cntrl/browser/backups.py) | `setup verify` requires `READY` with the compiler's setup version and compares the saved data against the backup. |

Copy to Pedal and `cntrl project copy` use the same [compatibility check](../cntrl/browser/compatibility.py)
as `cntrl version` and **Pedal → Check Compatibility…**. They check
both responses before uploading assets or staging State. Firmware at
`9c1bf4d7` also advertised d46, but expected setup schema 47. Only
`CNTRL STATUS` distinguishes those builds in this pair of replies.

Setup and song transfers check the document kinds they send. Songs can
contain compiled setups, so they also need the current setup schema.
During staging, the old selection can be absent until the new selection
is installed. The host rechecks `CNTRL FORMAT` for each document without
requiring `READY` in the middle of that change.
Reads, backup and interrupted copy verification keep their own checks.
When the active collection is unreadable, a converted recovery installation
can still use `CNTRL FORMAT` without a successful `CNTRL STATUS`.

The [native emulator protocol](emulator/protocol.h) uses length-prefixed
messages with no version handshake. The [host](../cntrl/emulator/backend.py)
can fall back to the older advance-time command during replay.

### Reading stored data

The [host](../cntrl/browser/binary_format.py) and [firmware](include/cntrl/binary_format.h)
write a `CNBF` envelope around setups, bundles and songs. Both read d44,
d45 and d46. They check the kind, length, checksum and required records.
Unknown optional records can be preserved but can prevent structural edits.
The contents have their own checks.

| Data | Reader requirements |
| --- | --- |
| [Setup](src/document.cpp) | Firmware requires `CSW1` version 48. The [host converter](../cntrl/browser/resolved.py) recognizes 36 and 38 through 48. Some old layouts require reimport. |
| Setup sections | Page layout `CPAG` requires 2. Looper `CLOP` and arpeggiator `CARP` accept 1 or 2. Memon `CMEM` accepts 1 through 3. |
| [Setup bundle](include/cntrl/setup_table.h) | `CSTB` version 1. The memory estimates must also fit the target and agree with its runtime requirements. |
| [Songs](include/cntrl/songs.h) | Firmware requires the `CSP9` marker and writes `CSG8` journals. It rejects committed `CSG6` and `CSG7` records and checks the contents of legacy `CSG5` records. The [host](../cntrl/browser/songs.py) recognizes song payloads from `CSP5` through `CSP9`. |
| [Device preferences](include/cntrl/global_settings.h) | `CGLO` versions 1 through 4 must match their record sizes. Version 2 added language, 3 added startup set and 4 added contact details. |
| Journals | Current setup `CNST`, selection `CSEL` and deployment `CDEP` have separate record signatures and integrity checks. Their sequence numbers track writes. A State revision `CST2` saves the active collection’s journal slots and language packs. |
| Assets | Fonts require `CFN2`, animations `CNSA` version 2 and [language packs](include/cntrl/ui/languages.h) `CLNG` version 3 with matching message count and catalogue schema. |

On the computer, [project loading](../cntrl/browser/project.py) rejects the
old inline `setups` field. State TOML has no numeric version.
[Source archives](../cntrl/browser/source_archive.py) require manifest format 1
and record the compiler, envelope and setup versions separately.

### Format history

See [Persistent binary formats](https://github.com/rec/cntrl/blob/2edd0b72ae08d61833db6c756014533fc02af990/doc/binary-format.md) for the envelope's byte layout,
development importers, editing rules, conversion and recovery commands. The
development format is not a public f0 release. Historical versions below describe
the inner setup schema rather than the envelope's release identifier.

Schema 47 retains the default bank page count in type-17 node flags. Implicit
empty pages have compiled nodes but no local definition names, so editable
export preserves the sparse bank and page mappings.

Schema 46 adds per-setup `frame_buffers` (integer 0 through 2, now defaulting to 1) and
`use_animations` (boolean, default true). Zero buffers disables scrolling while
ordinary pages and streamed movies remain available. One buffer retains scrolling
with incoming panes rendered as needed. Two buffers retain the existing cached
transition path. Disabling animations suppresses scrolling and movie playback
regardless of the buffer count; `target_pulse` remains independent.

Format 30 adds independent horizontal and vertical scroll durations and the
send, patch-browsing, and list-browsing directions.
Format 31 introduced separate apps and pages with configurable display allocation.
Format 36 unifies them into one ordered collection of named pages.
Recompile older setups for format 36. See [Pages](../doc/pages.md)
for configuration and the empty setup.

Format 29 added four per-setup TRS port roles, editable from the TRS Ports page.

Format 28 introduced `usb_device_midi` and `usb_host_midi`, both defaulting to true.
They independently enable MIDI communication on the USB Device and USB Host
ports, with automatic connection and reconnection. USB serial commands remain
available when MIDI is disabled. `is_midi_interface` separately controls
computer-to-DIN/TRS forwarding and still defaults to false. See
[USB MIDI configuration](../doc/midi-interface.md).

Version 14 stores resolved pages and line styles with foreground and background
colors. Each display record ends with four reserved zero bytes. Authored
formatting metadata, including icon references, is retained for editable exports. The
default-off `is_midi_interface` Boolean remains a
performance-setup setting, including in resolved exports and the pedal editor.
`screensaver_timeout` remains an integer
idle timeout in seconds.
Configuration quantities use `reccy.configuration.units`: `navigation.hold_delay` and
the two `scrolling` durations accept values such as `"100 ms"` and `"0.5 s"`, while bare
numbers mean seconds. `screensaver_timeout` accepts whole seconds such
as `"2 min"` or `"1:30"`; bare numbers remain seconds. Values must convert
to whole milliseconds and satisfy the existing bounds.
padding, target display dimensions and font metrics accept pixels (`"24 px"`);
the target document-size limit accepts bytes (`"64 KiB"`). Contrast accepts
dimensionless ratios or percentages (`"60 percent"`). Resolved exports contain
normalized numbers.

The setup's `[scrolling]` table controls animation speed and direction:

```toml
[scrolling]
horizontal_duration = '500 ms'
vertical_duration = '200 ms'
send = 'right'
patches = 'right'
patch_lists = 'right'
```

These are the defaults. Each direction can be `left`, `right`, `up`, or `down`;
it specifies the outgoing content's movement when sending or browsing forward.
Undo and backward browsing use the opposite direction. The selected direction
chooses the horizontal or vertical duration, each in the range 0.001..65.535
seconds. Smaller durations are faster. The former `transition` setting is
replaced by these two durations. Page browsing uses the horizontal
duration. Duration is a visual target, not a MIDI delay or a hard real-time
guarantee; transfer and rendering time can extend it.
Zero (the default) disables the screensaver. Positive values enable `idle_movie`
after no physical input for that interval, independently of `splash_movie`.
Older documents are rejected; recompile the source setup and upload it after
installing current firmware. Replace old `screens.NAME` color tables with
`displays.NAME.style` tables before recompiling. No automatic
conversion of stored documents is performed.

Startup and idle playback use `splash_movie` and `idle_movie`: an empty string,
a colon-separated filename string, or a list of non-empty filenames. Both
default to empty and disable that category. Setup copying prepares and uploads
the files automatically. Each playback session randomly selects one movie from
its category and retains the existing fades. Pixels stream from SD rather than
occupying RAM2; movie references are included in setup sizes. See the
[movie workflow](../cntrl/maker/morningstar/mc/splash/README.md).
Recompile setups for document version 34; the former `splash` setting is removed.

All integers are little-endian; fixed-width strings are NUL-terminated,
zero-padded ASCII. Name metadata uses length-prefixed UTF-8 instead.
Records have fixed widths; no C++ memory layouts or host pointers are serialized.

| Record | Layout |
| --- | --- |
| Header, 28 bytes | `CSW1`, u16 version (34), u16 navigation hold-delay milliseconds, u32 total bytes, u16 instrument/patch list/patch counts, u8 brightness (0..255), u8 flags (bit 0 splash, bit 1 USB MIDI interface, bit 2 animation color cycling, bits 3 and 4 enable USB device and host MIDI, bit 5 clock settings, bit 6 gestures, bit 7 expression assignments), u32 body CRC32, u32 screensaver timeout in milliseconds |
| Screen, 16 bytes, three records | u8 font ID, size, pad, zero; u16 foreground RGB565, background RGB565, line height, top-bearing adjustment; four zero bytes |
| Instrument, 68 bytes | alias[32], output[32], u8 channel 0..15, three zero bytes |
| Navigation patch list, 68 bytes | name[64], u16 first patch, u16 count |
| Patch, 82 bytes | u16 instrument, u16 navigation patch list, u8 PC, MSB, LSB, volume, pan, three zero bytes, effective display label[64], three u16 resolved page indices (next/sent/undo) |
| Metadata header, 80 bytes | `CMTA`, u16 bank mapping count, u16 horizontal scroll milliseconds, u16 target-pulse period milliseconds, u8 pulse minimum and maximum (0..128), u16 navigation repeat-interval milliseconds, u16 target-pulse delay milliseconds, then 23 u16 page settings, four u8 configurable jack roles, u16 vertical scroll milliseconds, and three u8 directions for send/patch/list (right=0, left=1, up=2, down=3), u8 flags including fast debounce in bit 0, u32 page RAM2 declaration, u32 sorted-name-table signature |
| Identity, 64 bytes per instrument | instrument identifier[32], instrument profile identifier[32] |
| Bank mapping, 8 bytes | u16 instrument index, u32 logical bank, u8 MSB, LSB (255 for omission) |
| Logical bank, 4 bytes per patch | u32 logical bank, `0xffffffff` for no bank |
| Page layout, after optional expression, clock, gesture and hook sections | `CPAG`, u8 page count, u8 display count, version=1, reserved=0; display IDs are name[32]. Each page has name[32], u8 type, u8 display count and one u8 surrender-order entry per display. At most four browsers and 36 pages. Page types follow `layout.PAGE_TYPES`; ID 9 is unassigned |
| Movie lists, after page layout | `CMOV`, u16 startup count, u16 idle count, then startup and idle CRC32 asset keys as u32 values |
| Program Change scene map | Optional `CPSC`, u16 count, then records sorted by MIDI input route, zero-based channel and program data byte. Each record stores those three bytes followed by a u16 scene root. |
| Name metadata | `CNAM`, then original `name`, program `display_name`, show `display_name` for each patch, in order; each value is u16 UTF-8 byte count followed by bytes, or `0xffff` for absent |
| Display header, 16 bytes | `CDSP`, u16 style count, page count, text count, page-data byte count; u32 source-metadata byte count |
| Resolved style, 16 bytes | Same layout as a screen record, one per distinct resolved style |
| Resolved page | u8 line count followed by 8-byte line records: u8 field code, u8 already-sent indication flag, u16 style index, centered cursor x, literal-text index |
| Literal text | u16 byte count including the final NUL, followed by ASCII text; at most 64 bytes |
| Display source metadata | UTF-8 TOML preserving pages, displays, partial styles, shared tag definitions, explicit program/patch tags, global parameter values, show style, padding and icon references within partial styles |

The existing firmware tag counters and target `max_patch_lists` limit refer
to navigation patch lists. Classification tags are resolved by the host and
stored in authored display metadata; they do not change navigation records.

Records occur in the order header, screens (next/sent/undo), instruments,
tags, patches, metadata header, identities, bank mappings, logical banks
and name metadata, followed by the display header, styles, pages, literal texts
and display source metadata. Name metadata has no terminators or trailing padding; empty
and absent values are distinct. Its variable length avoids allocating three
fixed-width name slots per patch. The firmware validates its bounds and retains
it unchanged; rendering continues to read the effective label from the patch.
MIDI values
are 0..127; optional values use 255 for omission. Tags contain contiguous,
nonempty patch ranges covering every patch exactly once. Both compiler and
receiver validate bounded sizes; the receiver also validates strings, routes,
indices and message values before activating a document.

Computer commands use a resumable USB session at 115200 baud, not a
bootloader-triggering baud rate. After three failed USB attempts, the client
prints `Waiting x seconds for USB (hit control-C to exit)` and retries after
1, 2, 4, 8 seconds and so on, without a retry limit. Control-C exits with status
130. Command validation and storage errors still fail normally. Firmware
uploads and live MIDI output are outside this policy.

Each wire frame has a 40-byte little-endian header followed by an unencoded
payload. There is no escaping or hexadecimal encoding of file data.

| Offset | Size | Field |
| --- | --- | --- |
| 0 | 8 | Magic bytes `89 43 4e 54 52 4c 0d 0a` |
| 8 | 1 | Protocol version, currently 1 |
| 9 | 1 | Frame kind |
| 10 | 2 | Status: OK=0, lost=1, invalid=2, unsupported version=3 |
| 12 | 4 | Session nonce |
| 16 | 4 | Request sequence |
| 20 | 4 | Acknowledged reply ID (request), reply ID (response) |
| 24 | 4 | Firmware block size (zero in requests) |
| 28 | 4 | Payload length |
| 32 | 4 | Payload CRC32 |
| 36 | 4 | Header CRC32 over bytes 0 through 35 |

CRCs use the IEEE CRC32 used by Python's `zlib.crc32`. Request kinds are
open=1, close=2, command=3, poll=4, setup=16, bundle=17, songs=18, font=19,
history=20, movie=21 and disk=22. Response kinds are text=128, data=129 and
protocol error=255. Command and text payloads contain the existing ASCII command
lines; transfer payloads contain raw file bytes, at most `usb_block_size` bytes
(4096 by default). Text replies may occupy up to 1024 bytes even with smaller
configured blocks. Open (sequence 1), close (sequence 0), and poll carry no payload.
Open starts a random nonzero session; subsequent requests increment the sequence.
The firmware target configures `usb_block_size` in bytes. Its generated
capability header sizes the transport and transfer buffers; the host learns the
value from replies, including the initial session handshake.

Replies echo the session and request sequence, with an empty payload when no
application reply is ready. A retry keeps the same session and sequence.
The receiver delivers input bytes once and retains each application reply until
acknowledged. Receivers find the magic and validate both CRCs, resynchronizing
after a partial or corrupted frame before accepting a retry.
This protects incremental uploads, listing cursors, rotation and history creation
from duplicate execution when a write or acknowledgement is lost. Storage
listings are also pulled one entry at a time with `CNTRL STORAGE NEXT`.

An active session keeps unfinished transfers alive across USB outages. Releasing
it, or opening a new session, discards incomplete incoming transfers after any
already-running commit finishes. The retained state is in RAM: the pedal must
remain powered. A reboot or replacement session produces a lost-status frame; the
client explains that the outcome may be uncertain and continues waiting rather
than replaying an operation that might already have completed. Control-C and a
fresh command are required after that loss. This is USB reconnect recovery, not
power-loss transaction recovery. Host and firmware must both use this framing.

Inside the session, `CNTRL STATUS\n` replies `CNTRL READY 27 SIZE CRC\n`.
Errors use `CNTRL ERROR REASON\n`. Names in commands are hex-encoded ASCII,
never paths. Requests are:

- `CNTRL TIME EPOCH_SECONDS`: synchronize commit timestamps, reply `CNTRL OK`.
- `CNTRL SETUP CURRENT`: reply `CNTRL CURRENT NAME_HEX` (empty name allowed).
- `CNTRL SETUP LIST`: first `CNTRL ENTRY NAME_HEX EPOCH SIZE CRC`, or
  `CNTRL INVALID NAME_HEX`; subsequent `CNTRL NEXT` requests advance until
  `CNTRL END`. Invalid records have no valid committed generation; tombstones
  are deliberately omitted.
- `CNTRL SETUP PUT NAME_HEX SIZE CRC OVERWRITE`: reply `CNTRL SEND`, receive
  exactly SIZE binary bytes, validate, commit and verify, then `CNTRL OK`.
  `OVERWRITE` is 0 or 1. The host reads back all bytes for verification.
- `CNTRL SETUP FINISH`: select the earliest setup if selection is empty after
  a copy batch; otherwise retain the selection, reply `CNTRL OK`.
- `CNTRL SETUP GET NAME_HEX`: reply `CNTRL FILE SIZE CRC`. Each `CNTRL NEXT`
  returns a data frame with up to `usb_block_size` raw bytes, until SIZE is complete.
- `CNTRL SETUP SET NAME_HEX`, `CNTRL SETUP FORWARD` and
  `CNTRL SETUP BACKWARD`: persist selection and restart the GUI, reply `CNTRL OK`.
- `CNTRL SETUP DELETE SIZE CRC`: receive a checksummed binary list of
  NUL-terminated names after `CNTRL SEND`; validate the whole list, safely change
  selection and commit deletions; reply `CNTRL OK` or report failure. Query the
  catalogue after a failure to determine which individual deletions completed.

Each setup has `/cntrl/setups/NAME/0.bin` and `1.bin`. Its 96-byte header contains
`CNST`, u32 generation, length, payload CRC, epoch timestamp, name[64], eight zero
bytes and a CRC of the preceding 92 header bytes. The document follows, then
`DONE`. A zero-length committed generation is a deletion tombstone: it suppresses
older content even after restart. Previous payload generations are retained
until the name is reused; deletion is logical, not SD garbage collection.
Selection uses two 84-byte records under `/cntrl/selection/`: `CSEL`, generation,
name[64], four zero bytes, CRC of the first 76 bytes, then `DONE`. An explicit
empty selection prevents interrupted final deletion from reactivating a setup
that was still awaiting deletion. Corrupt selection records are errors, not
equivalent to an unset selection. All metadata and payloads are checked on read.
Only the inactive slot is replaced. Boot chooses the newest valid committed slot.
Interrupted and short writes are covered by host tests; filesystem and physical
power-loss guarantees depend on the board's storage implementation and require
separate qualification.

### Expression pedal

The Expression page selects a jack, shows live travel and calibration
status, and captures its heel and toe. Setup assignments map movement to MIDI
CCs with a range, direction and response curve. See the
[expression pedal guide](../cntrl/maker/morningstar/mc/firmware/expression-pedal.md)
for the setup fields, controls and hardware qualification limits.

When expression assignments are present, setup flag bit 15 adds four 38-byte
records between the bank indices and `CNAM`. Each record holds a 32-byte
output name followed by channel, CC, minimum, maximum, reverse and curve bytes.
A zero channel denotes an unassigned jack.

### Pages

By default the rightmost display starts on Status. F cycles through Status,
Menu, MIDI Cable Test, Panic, TRS Ports, Expression, Time, Pong, Language and None using
horizontal scrolling. Hold D to browse backward; pressing D while F is held also
steps backward immediately. F never repeats automatically. C taps only on Time.
Sending and undo keep an auxiliary page in place.

Time occupies two displays. Its left display shows Tap, DIN and TRS tempos with
a green outline around the selected source. E cycles sources; B toggles MIDI
Clock sending, initially off. DIN and TRS are measured independently and become
blank after `clock_timeout` seconds without ticks. Automatic source selection
keeps a valid selection, chooses a measured source when it expires, and falls
back to Tap if none is measured. Set `autoselect_clock = false` to select manually.
Selected input ticks are relayed directly when sending is on.

The right display shows Tap Tempo in fixed-position Courier digits (`---.--` initially). Two taps
produce the first result; subsequent taps average the latest four intervals.
Intervals below 0.1 seconds are ignored. A gap longer than two established beat
periods, or the configured reset gap (3 seconds by default), starts a fresh tap
sequence. Its first tap preserves the previous tempo; at least two fresh taps
are needed to establish a new tempo. Each accepted tap anchors the beat.
The smaller flasher has a 40-pixel
red center and a 5-pixel black annulus. It lights for a configurable fraction of
each computed beat, defaulting to 40%. Holding C clears the tap measurement.
Tap tempo survives page changes and pauses between taps.

Status snapshots the setup name on entry and refreshes other values every second.
Utility page text headings use the configured title font. Standard heading
bands fit it against MIDI Cable Test within 1.5 times the configured title
height and display white text on black.
Status labels are dark blue (#00008B) and values green (#008000). The six
body rows share the remaining height equally and all use the same configured
status font at the largest size that fits every field. The setup line is centered.
Counts share one row, as do Clock and Tap; only the stale clock reading is stippled.
RAM shows both banks as `RAM: used/totalk used/totalk`, in KiB, on one row. Disk shows used/total GiB, read once at startup and cached. Uptime is
elapsed time since cntrl started, formatted as hours:minutes:seconds, and remains
correct across the elapsed-clock rollover. CPU is omitted because the busy-loop
firmware has no reliable CPU-utilization measurement. Incoming
clock uses the first active input stream; other streams cannot double its tempo.
After a clock timeout, the retained tempo is stippled until clocks resume.

All durations below are seconds and accept unit strings. Dimensions are pixels;
title and tempo heights reserve layout bands, while font size is fitted automatically.

Configure shared page preferences under `[page_settings]`. Select page types,
order and display counts under the setup's named `[pages.NAME]` tables. See [Pages](../doc/pages.md).

```toml
[page_settings]
refresh_interval = 1
clock_timeout = 0.250
autoselect_clock = true
clocks_per_quarter = 24
clock_average_beats = 1
tap_intervals = 4
minimum_taps = 2
minimum_interval = 0.1
reset_gap = 3
flash_fraction = '40%'
flasher_diameter = 40
annulus = 5
background_color = '0xFFF085'
title_height = 12
title_font = 'AtkinsonNextSemiBold'
tempo_height = 40
padding = 2
tempo_font = 'CourierPrime'
status_font = 'TamzenBold7x13'
off_color = '0x600000'
on_color = '0xFF0000'
ring_color = 'black'
digits = 3
decimals = 2
```

The first 23 page metadata words are, in order: refresh milliseconds, clock-timeout
milliseconds, clocks per quarter, clock averaging beats, tap averaging intervals,
minimum taps, minimum tap interval milliseconds, tap reset-gap milliseconds,
flash fraction in thousandths, center diameter, annulus width, title height, tempo height,
padding, tempo font ID, status font ID, off RGB565, on RGB565, ring RGB565,
integer digits, decimal digits, page-background RGB565, and title font ID.
Clock preferences use an optional format 29 section with six words for the
output mask, clock options and four zero-padded BPM slots. Clock options use
bit 1 to disable automatic source selection; other bits are reserved. See
[MIDI Clock](../doc/midi-clock.md) for shared timing behavior and qualification.
`flash_fraction` accepts 0.001..1 in steps of 0.001, including percentage strings.

The `stock-firmware` patch action starts the stock-firmware handoff and specifies
the exit-button pair. The handoff preserves boot selection and navigation continuation.

Target-pulse `delay` defaults to 2 seconds. When a different pending patch appears
or the pending patch becomes visible again, the pane stays at the configured
pulse maximum for this delay before starting the smooth throb. Holding or
releasing a button leaves the pulse running while the same pending patch stays
visible. Sending the patch cancels the pulse. Use `delay = 0` for an immediate
throb. The setting uses seconds and accepts unit strings, like the pulse period.

```toml
[target_pulse]
delay = 2
period = 4
minimum = 64
maximum = 128
```

Setup format 25 adds this delay to metadata. Recompile saved setups for format 25.

The MIDI Cable Test page follows Firmware. C toggles testing; F stops it and
continues cycling. Off leaves normal MIDI operation unchanged. See
[the cable tester](../doc/midi-cable-test.md) for test behavior and port ownership.

Panic follows the cable tester. Press C for its controller reset pass, or hold C
to repeat controller and Note Off sweeps. F cancels and advances to the next page.
USB MIDI forwarding remains controlled by `is_midi_interface` and patch state
operations. The cable tester shows DIN/TRS rows and Out/In columns: DIN test data
is blue, TRS test data is green, and each input takes the color of its latest
matching test stream.

Page titles use `title_font`, defaulting to `AtkinsonNextSemiBold`. The four UI
choices are Arimo, AtkinsonNextSemiBold, CourierPrime and TamzenBold7x13.
The title band adds two pixels above and below
the previous layout, without enlarging the text. Status shows `Up` beside Disk.
Setup format 27 appends the title-font word to the page metadata.
Panic stops an unfinished first sweep one second after C is released and shows
`Incomplete`; a completed sweep shows `Ready`.

### USB disk-speed measurement

Status commands discover cntrl devices automatically using USB device metadata.
They select a sole match or offer a numbered choice by
product name and serial number when several devices are connected. Unrelated
serial ports are not opened during discovery. No match produces a connection
message; multiple matches require an interactive choice. `--port` remains an
optional explicit endpoint override.

`cntrl status disk-speed -h` shows the benchmark's own help page and options.
`cntrl status disk-speed` uploads a 1 MB (1,000,000-byte) scratch file, syncs and
reopens it, then downloads and verifies its contents. It reports `Upload`,
`Download`, and `Round trip` in bytes/second. The round-trip rate is 2,000,000
bytes divided by the combined upload and download time.

Each direction has a tqdm byte progress bar on stderr, with elapsed time,
remaining time and transfer rate. Bars are shown when stderr is a terminal;
stdout contains the final throughput report. Connection setup, payload generation,
progress-bar setup, final comparison and scratch-file deletion are outside the
measured intervals. The rates include USB framing, acknowledgements and filesystem
I/O, so they measure the complete USB/storage path.

The host reads queued serial bytes in bulk and retains prefetched replies, avoiding
an OS read and availability query for each byte. Binary frames send each payload
byte once, plus a 40-byte header and acknowledgements. The firmware also avoids
the former per-byte hexadecimal formatting and parsing in both transport layers.

The command exclusively uses `/cntrl/.disk-speed.tmp`, which is reserved for this
test and may be replaced on the next run after a power loss. Success, transfer
errors, session cancellation and transfer timeout close and remove it. A removal
failure during a command is reported as `disk-delete`. The test uses the
firmware's advertised `usb_block_size` and never requires the 1 MB file to fit in device RAM.

The device must run firmware containing the disk-speed commands and configurable
USB blocks and the binary protocol. Host and firmware must be updated together.
An unanswered initial handshake or an incompatible reply reports a protocol error
with the received bytes and a matching-firmware diagnostic.

The commands are `CNTRL DISK BEGIN CRC_HEX`, `CNTRL DISK END`,
`CNTRL DISK READ OFFSET`, and `CNTRL DISK DELETE`. Between BEGIN and END, disk-kind
frames upload raw blocks of at most `usb_block_size` bytes and receive `CNTRL OK`
text replies. END acknowledges only after length/checksum validation, disk sync,
and reopening for reads. READ replies with a raw data frame.
