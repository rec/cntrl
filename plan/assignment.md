# Read and change CNTRL settings by name

Give a setting's name to see its value. Add `=` and a value to change it.
Stop at any table to see everything in it. For example, in a project with
an instrument called `keys`, try

```sh
cntrl instr.keys.controllers
cntrl instr.keys.controllers.volume = 7
cntrl instr.keys.controllers.volume
```

The last command prints `7`. If the first command showed `pan = 10`, the
next read of the table should show both mappings. With a pedal connected,
an assignment updates the project and the pedal.
Use `cntrl --offline instr.keys.controllers.volume=7` to edit just the project.

These pairs are equivalent.

```sh
cntrl setup.current.scrolling.horizontal_duration = "250 ms"
cntrl setup.current.scrolling.horizontal_duration="250 ms"
cntrl device.language = fr
cntrl device.language=fr
```

This is a proposal for the CLI. Keep the desktop app and CLI using the same
project operations. The first release should retire six of the ten
`project` subcommands. Then remove the direct pedal setters and listing
commands as their replacements pass the same tests. Keep verbs for operations
such as copying a project, reviewing conflicts and installing firmware.

## What can I ask for?

Use seven singular roots. Collection names at the top level are singular
even when a query lists many items. Keep field names such as `controllers`,
`patches` and `songs` inside individual objects.

| Root | Examples |
| --- | --- |
| `setup` | List named setups. `setup.Live` shows the effective setup and `setup.current` prints the selection. |
| `instr` | `instr.keys.channel` and `instr.keys.controllers` describe a shared instrument. |
| `patch` | `patch.Piano.program` addresses a shared patch. |
| `song` | `song.Yesterday.patches` gives the ordered steps of a song. |
| `setlist` | `setlist.Friday.songs` gives the songs in performance order. |
| `device` | `device.brightness` and `device.language` are preferences. `device.status` and `device.serial` require hardware. |
| `project` | Show the project name, folder, controller, State file, selection and setup names. Offer `project.history` and `project.configs` for details. |

### Select or address a setup

```sh
cntrl setup                         # lists one, two, three
cntrl setup.current = one
cntrl setup.current                 # prints one
cntrl setup.current.brightness = 160
cntrl setup.one.brightness          # prints 160
cntrl setup.two.brightness = 120
cntrl setup.current                 # still one
```

Reserve `current` under `setup`. At the end of a path it reads or sets
the name. With a suffix, resolve it once to the selected setup at the
start of the operation. Read and write the same fields as an explicit
name. A named edit must preserve the selection. Refactor the current
`update_state` behavior that selects a named setup when editing it.
An empty project can list setups. Explain how to add or select one when
an operation needs a selection. Flag legacy names colliding with the
reserved alias, including case variants, before migration.

### Match names

Add the configuration option `case_friendly: bool = True`. I propose
keeping it in the computer's `global.toml`, consumed before applying setup
defaults. Read it before resolving a request. It governs lookup and never
changes the spelling stored in State or sent to the pedal.

For each path component, look only among the children of the resolved
parent. Apply the same rule to a value that references an existing name,
including the right side of `setup.current`.

1. Use an exact match immediately, even if another key differs only in case.
2. On a miss with `case_friendly` disabled, skip the fallback comparison.
3. Otherwise compare with `str.casefold()`. Use the original spelling of
   the sole match. With no matches report an unknown name. With multiple
   matches list the candidates and require an exact spelling. Never pick
   the first match or use a later component to break a tie.

For a patch called `Piano` and a setup called `Live`, these work by default.

```sh
cntrl patch.piano.program = 7
cntrl setup.current = live
cntrl setup.current                 # prints Live
```

If both `Piano` and `PIANO` exist, `patch.Piano.program` still works and
`patch.piano.program` is ambiguous. With `case_friendly = false` only exact
spellings work. Test reads and writes in both modes, including nested
controller names and quoted names. Resolve references before validation
and any write. Preserve literal text, filenames and new names as supplied.
Keep existing uniqueness rules for each collection. Only a field that
supports creating a new mapping can accept a missing key. Check for matches
and ambiguity before creating it. A missing setup name always fails on
selection. An ambiguous request must leave State, history and pedal intact.

### Share patches across the State

Give each named patch one definition in State. Let setups, switches,
patch lists and songs refer to it by name. Remove the `sounds` mapping
and the setup lookup it requires. Use “patch” in the CLI and GUI for
the same object. Keep inline actions available.

During migration resolve each old song sound link against its named setup
before removing the link. Collect named definitions from setups, the song
library, instrument files and computer defaults. Coalesce identical
definitions. Report conflicting definitions with their sources and
affected references. Require an explicit resolution before rewriting
anything. Verify each compiled setup and song against its previous
effective patches. Decide how to qualify instrument-local patches and
where to place library-wide settings such as fonts and bindings before
retiring the old representation.

### Keep the project and pedal in sync

Use the working directory or `--folder PATH`. Use `--port PORT` to choose
among connected pedals. With no pedal connected, save project edits
locally. With `--offline`, skip hardware discovery and communication.
Reject `--offline` with `--port` or a hardware-only property. Report an
unavailable explicit port or ambiguous device selection.

By default, apply a configuration assignment to both the project and
the connected pedal. Include each setup and song affected by a shared
definition. Reuse the existing sync review and transfer checks. Reconcile
independent edits and present conflicting changes before writing. Never
silently replace unrelated pedal data. Verify the result and retain enough
information to resume an interrupted write. Report which side changed if
only one succeeded. Reconcile offline edits on the next connected write.
Keep queries read-only and report discrepancies when detected.

Read effective values through the project resolvers. Use the existing
device setting registry and target to translate names, units, ports,
choices and IDs. Keep the snapshot encoding. Distinguish an inherited
preference (`inherit`) from an unknown name (error).

Print one scalar per read with a trailing newline. Print strings like `fr`
without TOML quotes, booleans as `true` or `false`, and durations in a
documented unit such as `250 ms`. Print lists as TOML arrays and tables as
TOML relative to the requested path. Include every entry, quote literal
keys as needed and keep output deterministic. Preserve meaningful order,
especially for patch lists and config files. For example, a read of
`instr.keys.controllers` might print

```toml
pan = 10
volume = 7
```

Print the resulting value after a successful assignment. Keep diagnostics
on stderr. Return a failure status on an unknown field, invalid value,
ambiguous name, conflict or failed transfer. A query must never save State,
record history, reset counters, change firmware or send performance MIDI.

## Parse one request

1. Keep bare `cntrl` opening the GUI. Recognize an existing verb before
   interpreting its arguments. In particular, keep the compiler's
   `NAME=FILE` syntax, escaped equals in filenames and options such as
   `--output=FILE` inside the command that owns them. During migration,
   distinguish `setup list` from `setup` and `setup.current.brightness`. Once a
   command is retired, reject its old argument form with a migration hint.
2. Parse a query or assignment from the original argument vector in
   [cli.py](../cntrl/browser/cli.py). Consume recognized options with their
   arguments, preserving `--verbose` and `--help`. Split on the first
   assignment separator. Accept `a=b`, `a = b`, `a= b` and `a =b`. Keep
   subsequent equals in a value, including inline tables. Require one
   path and, for writes, one shell argument for the value. Treat `-1` as a
   value. Reject missing operands, empty path components and extra words.
   Never interpret `path=` as a request to delete something.
3. Use the destination type to parse the value. The shell has already
   removed grouping quotes. Pass strings, names and quantities through to
   the existing model validators. Preserve `007` for a string field. Parse
   numbers and booleans for typed fields. Accept TOML arrays and inline
   tables as one argument for composite values. Keep explicit TOML strings
   available for ambiguous types and empty text. Report malformed structured
   input as an error. Reuse the project's unit handling and range checks.
4. Prohibit `=` in new names, including names supplied by a table, a file,
   the GUI or an import. Apply the rule to identifiers, keeping ordinary
   text, paths and filenames free to contain `=`. Check existing projects
   for incompatible names before conversion and report the source and key.
   Keep legacy files readable for inspection and recovery. Never truncate,
   silently rename or rewrite a name on load.
5. Preserve names with spaces and dots. Quote the whole path for spaces,
   e.g. `cntrl "setup.Friday Set.brightness"`. Use TOML-style quoted
   components for literal dots, e.g. `cntrl 'patch."Piano.1"'`.
   Parse into a list of components once. Do not infer the meaning of a dot
   by looking at which names happen to exist today. Test quoting through
   POSIX shells and PowerShell and document the corresponding Windows
   command prompt spelling.

## Remove commands

The tables give proposed replacements. The examples omit the initial
`cntrl`. Synthetic variables are views over existing operations. Keep them
out of the saved State and the firmware format.

### Project commands

| Retire | Replacement |
| --- | --- |
| `project info` | `project` for the summary, `project.state_file` for the path to the saved document. |
| `project edit instr keys.channel 2` | `instr.keys.channel=2`. |
| `project select Live` | `setup.current=Live`. |
| `project scroll "250 ms"` | `setup.current.scrolling.horizontal_duration="250 ms"`. |
| `project switch A Piano` | `setup.current.switch.A=Piano`. For a cycle use `setup.current.switch.A='["Piano","Flute"]'`. Preserve labels, style, physical switch lookup and target validation through `set_switch`. |
| `project add setup keys.toml --name Live` | `project.configs.setup.Live += keys.toml`. Use `project.configs.setup.current` for the selection and `project.configs.instr` for shared instruments. |

Recognize `+=` only on config lists, with the same spacing rules as `=`.
Quote a literal final name ending in `+` to disambiguate it. The existing add
operation can create and select a named setup. Keep its file-stem default
when no setup exists, duplicate checks and conflict handling. Reading the
same path lists the files in order. A plain `=` would imply replacing the
whole list. If we want exactly one assignment operator, retain `project add`
instead. Resolve this choice before implementing the sixth removal.

Keep `project create`, `project save-changes`, `project sync` and
`project copy`. Each has a distinct effect on files or hardware.

### Pedal commands and other queries

| Retire | Replacement and behavior to preserve |
| --- | --- |
| `setup list` | `setup` lists names, timestamps and validity. |
| `setup set [NAME]` | `setup.current` or `setup.current=Live` for the persistent selection. |
| `setup history NAME list` and the implicit list action | `device.history.Live` for revision numbers, labels, dates and sizes. |
| `global list` | `device` or a specific preference. Include inherited entries. Use `project.name_and_contact` for the saved local contact and `device.name_and_contact` for the pedal copy. |
| `global set` and `global clear` for preferences | `device.brightness=160` and `device.brightness=inherit`. Use `--offline` to stage edits locally. |
| `global list/set/clear default_firmware` | `device.default_firmware`, `device.default_firmware=stock` or `=cntrl`. The current clear operation chooses CNTRL. |
| Plain `status` | `device.status` for the full report. Expose individual fields such as the startup count when available. |
| `factory enable` and `factory disable` | Consolidate boot selection with `device.default_firmware` after preserving controller checks, locking, stock-mode entry and read-back verification in the hardware provider. |

Three details affect which commands can actually go away.

* Treat `inherit` as a reset only for preferences that support it. Use a
  literal TOML string when that word is text. On the pedal call the existing
  clear operation. For a project, distinguish removing an override to expose
  its source from masking an inherited source value. Define and test both
  outcomes before offering a reset on a layered field.
* Today setting or clearing the saved contact can also synchronize it to a
  connected pedal. Keep that combined operation explicit, e.g.
  `device.contact_sync="Sam Smith"`, with the same offline and error behavior.
  Show both destinations in help. Keep the existing command until this
  behavior has a tested replacement. Preserve the existing compile-time
  contact sync when retaining `compile`.
* `factory info` can enter CNTRL from stock firmware. A passive query may
  report that installation status is unknown. Keep the active probe as a
  verb. Keep `setup rotate` for atomic forward/backward selection, including
  wraparound. A read followed by a write races with the pedal. Keep the
  startup counter reset and disk speed test as explicit actions. The speed
  test writes a scratch file.

### Consolidate the remaining operations

After the assignments work, group the surviving verbs by what they do.
Use one Tyro command model per operation with explicit source and destination
choices where workflows overlap. The following are candidates for the next
pass. Check each option against existing callers before deleting any route.

| Existing families | Proposed consolidation |
| --- | --- |
| `project copy`, `setup copy`, `songs copy` | One `copy` with a required scope. Require explicit whole-project selection, retain partial copy, overwrite policy, backup, confirmation and interrupted-copy recovery. |
| `project sync`, `setup sync` | One `sync` with explicit scope. Preserve the review file, stale-review checks and apply step. |
| `setup download`, `songs download`, history download | One `download` with a scope. Keep editable sources distinct from exact revision bytes. |
| `backup`, `setup backup`, `setup restore`, `global restore` | Share `backup` and `restore` where formats and scope are explicit. Preserve ZIP snapshots, source inclusion, counter policy and legacy recovery. |
| `setup history` actions | Retain save, compare, restore, delete and clear with their existing confirmations. A revision read can supply the comparison only if it preserves the full diff. |
| `project create`, `setup create`, `songs new` | Consider a common `new` entry point. Preserve interactive setup creation, empty projects and scene-based song generation. |

Counting a renamed verb as a removal would overstate the reduction. Measure
distinct user operations and command spellings separately. Keep the
specialized workflows that generate files, convert or recover data,
delete setups, insert pages, install languages, emulate, build, flash,
qualify, import, produce font reports, archive or reset firmware. Hiding
those operations behind assignments like `device.reset=true` would make
repeating a command dangerous.

## Implementation order and acceptance

1. Inventory the public routes in [cli.py](../cntrl/browser/cli.py),
   [project_cli.py](../cntrl/browser/project_cli.py), nested command models
   and positional actions. Record accepted flags, output, exit status, files
   and pedal effects. Search the user guides, examples, CI, packaging,
   rehearsal scripts and tests for each old spelling. Agree on the breaking
   release and publish an old-to-new command table before removal.
2. Add the parser and read-only project views first. Use a typed request
   and a small set of root resolvers. Derive fields from the existing
   models and actual named entries. Use explicit handlers for synthetic
   values. Keep Tyro for verbs and help. Make `cntrl --help` show the
   syntax, roots and examples, and `cntrl PATH --help` explain type, units,
   allowed values, writability and destination without contacting hardware.
3. Route writes through [project.py](../cntrl/browser/project.py) and the
   shared GUI edit operation. Keep writer locking, validation of all affected
   setups and songs, atomic saving, conflict detection and one history entry
   per successful edit. Preserve the existing pending-history diagnostic.
   Reject writes to computed fields and private model attributes.
4. Resolve nested paths consistently. [Layer.apply](../cntrl/browser/state.py)
   splits legacy edit keys at the first dot. Instrument controller edits
   have their own storage. Keep those meanings for old files. Use the
   existing representation wherever it can express the edit. For deeper
   paths that need new storage, agree on a lossless component representation
   before writing it. Apply the same resolution to reads, source fingerprints,
   conflict review, removal, promotion to TOML and pedal sync. Changing one
   leaf must leave sibling values free to follow later source edits. Test
   parent replacement after a leaf edit and the reverse order.
5. Implement connected writes and live views through the existing transport and controller
   providers. Test with simulated connections, including no pedal, multiple
   pedals, explicit ports, unavailable capabilities and disconnects. Verify
   that offline assignments send no USB traffic and that a connected write targets
   only the requested device. Retire each old route with its callers, help,
   examples and tests in the same change.
6. Exercise all the opening examples through the public CLI. Test all four
   spacing styles, dotted and spaced names, strings containing equals,
   invalid names, empty strings, malformed values, `128` as a CC number,
   missing tables and unknown fields. Verify exact stdout, stderr and exit
   status. Reopen in the app, change a sibling mapping there and read the
   table from the CLI. Compile the project and check the effective values.
   Verify that failed edits preserve State, source files and history.
   Check bare GUI launch, retained verbs and migration diagnostics on
   macOS, Linux and Windows.
