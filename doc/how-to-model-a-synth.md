# Model a synthesizer for CNTRL

Turn the manufacturer's MIDI documentation into TOML that a musician can use
to recall sounds and Scenes by name, assign MIDI controls, and browse a patch
list. You need the exact synth model, the relevant firmware version if the MIDI
implementation varies, and the kind of sound or Scene the musician wants to
recall.

## Establish the MIDI addresses

1. Find the manufacturer's MIDI implementation, sound or Scene list, and
   reference manual for the model. Record the title, revision, URL, and page or
   table for each mapping in TOML comments or a companion README. Follow the
   repository's rules on [device-specific files and intellectual property](../AGENTS.md#respect-intellectual-property).
2. Read the receive tables. Check which mode, part, or dedicated MIDI channel
   accepts Program Change, Bank Select, and Control Change. Record any receive
   settings the musician needs to enable. Check whether a synth's Scene,
   Performance, and individual tone use different addresses or channels.
3. For each requested program or Scene, match the name or slot label to its
   bank and program number. Check how the manual numbers programs. CNTRL uses
   `program` 1–128 and `channel` 1–16. If the source gives Program Change data
   bytes 0–127, add one when writing the program number. Bank Select MSB
   (CC 0), LSB (CC 32), and CC numbers use their documented 0–127 values.
4. Record the CC numbers the synth receives, what they control, and any value
   ranges or switch thresholds needed to use them. A named controller stores
   a CC number. Each switch action supplies its value separately.

Keep gaps where addresses are reserved or unknown. If a manual explains how to
recall user Scenes but omits their names, use documented slot labels or ask for
the musician's Scene list. Flag missing or conflicting addresses before adding
the affected entries to a patch list.

## Write the instrument file

Put reusable device definitions in `cntrl/maker/<manufacturer>/<model>/` when
contributing them to this repository. In a musician's project, put the
instrument file under `instr/`. Keep MIDI output and channel in the setup so
the musician can adapt them to the rig.

Choose the program table that matches the receive implementation.

- Use `programs = ['Piano', {}, 'Strings']` when recall only requires Program
  Change. Each array starts at program 1. `{}` leaves an unnamed slot, so
  `Strings` remains at program 3.
- Use `bank_select = 0` or `bank_select = 32` with `banks` when a single CC
  selects the bank by its array position. `banks = [['Piano'], [], ['Strings']]`
  has named programs at bank values 0 and 2. `[]` leaves an unused bank.
- Use a keyed `programs` table and an explicit profile when the synth requires
  both Bank Select bytes or the bank IDs differ from the values sent. The keys
  are CNTRL bank IDs. Each key used for recall needs a mapping in the profile.
  Set `msb` and `lsb` to the required bytes. Omit a component only when recall
  does not require that message.

The following illustrative `instr/keys.toml` models a synth whose Scenes are
recalled by Bank Select followed by Program Change. `A001`, `A003`, and `B001`
are slot labels. Use the actual Scene names when you have them.

```toml
[instruments.keys]
profile = 'scenes'

[instruments.keys.programs]
0 = ['A001', {}, 'A003']
1 = ['B001']

[instruments.keys.controllers]
Expression = 11
Cutoff = 74

[[definitions.profiles]]
instrument = 'keys'
name = 'scenes'

[definitions.profiles.banks.0]
msb = 85
lsb = 0

[definitions.profiles.banks.1]
msb = 85
lsb = 1
```

The profile's `instrument` matches the instrument alias here. If the
instrument table specifies an `instrument` identity, use that identity in the
profile instead. Give separate address spaces distinct profiles where needed.
For a real device example, see the
[FANTOM-07 controller map](../cntrl/maker/roland/fantom-07/controllers.toml) and
[FANTOM-07 Scene recall](../cntrl/maker/roland/fantom-07/README.md).

## Put the sounds in the setup

In `show.toml`, put `instrument_files` before the first table. Paths are
relative to the file containing the reference. Give the imported alias the
output and receiving channel for the rig.

```toml
instrument_files = ['instr/keys.toml']

[instruments.keys]
output = 'din'
channel = 16

[patch_lists]
Scenes = {instrument = 'keys'}
Live = {instrument = 'keys', patches = [{bank = 1, program = 1}, {bank = 0, program = 3}]}

[switches.bright]
button = 'B'
on = {instrument = 'keys', controller = 'Cutoff', value = 96}
```

`Scenes` browses every named entry in bank and program order. `Live` starts
with B001 and then offers A003. Keep the instrument arrays in address order
when changing the playing order. A patch can also select a program by name
using `program = '^A003$'`. Program strings are regular expressions, so escape
any metacharacters in a literal name and specify the bank if the name occurs
in more than one bank. A bare string in `patches` refers to a named CNTRL patch.
See [patch lists](patches.md) and [instrument files](instrument-definitions.md)
for more ways to use the model.

A synth Scene is a stored sound configuration. To recall one as a step in a
CNTRL song, put its recall patch in the song library and reference it in
the `patches` array under `[[songs]]`. See the [song library guide](songs.md)
and the [FANTOM-07 example library](../cntrl/maker/roland/fantom-07/songs.toml).

## Verify the result

- Check the source tables against the TOML at the first and last documented
  slots, on both sides of any gaps, and across a bank boundary. Compare the
  intended receiving channel, bank bytes, and Program Change data byte.
- Compile a setup that imports the instrument file and uses the named
  controller and both kinds of patch list. With the pedal disconnected, run
  `cntrl compile show.toml --target target.toml --output show.bin` using the
  [target file for the controller](setup-sync.md). Use a scratch output location
  for the compiled setup and its assets.
- If a preview is authorized, open `cntrl emulate show.toml` and check the
  Browser labels, order, and **MIDI and errors** output when sending patches.
  In the example, A003 should send `bf 00 55`, `bf 20 00`, then `cf 02`. B001
  should send `bf 00 55`, `bf 20 01`, then `cf 00`. The Cutoff switch should send
  `bf 4a 60`. Compare emitted bytes with the official receive table.
- Report the files and their sources, the modeled banks or modes, the checks
  performed, and any mappings that still need confirmation on the synth.
