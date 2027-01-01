# Define an instrument

An instrument file is your address book for one synthesizer. It tells CNTRL where to send messages and which program number goes with each sound. Keeping it in a separate file lets several setups use the same names.

## Start a new project

In a new folder, run `cntrl project create mc6-pro`, using your controller’s
model. Create an `instr/` directory and save the instrument below in
`instr/keys.toml`. Use the MIDI output and channel for your instrument.

## Name the sounds

Suppose the instrument’s first three programs are Piano, a sound you don’t
use, and Strings.

```toml
[instruments.keys]
output = 'din'
channel = 1
programs = ['Piano', {}, 'Strings']
```

Strings is program 3. Use `{}` to skip an unknown sound without changing later numbers. CNTRL uses channels 1–16 and programs 1–128. Add one to program numbers in a manual that starts at zero. Keep bank and controller values in 0–127.

For an instrument that needs Bank Select, check its MIDI implementation first. For example, replace the `programs` line with these lines if CC 0 selects consecutive banks starting at zero.

```toml
bank_select = 0
banks = [['Piano', 'Flute'], ['Bass', 'Strings']]
```

## Use the file

Add the instrument to the project. Give the setup a patch list that includes
every named program on `keys`.

```sh
cntrl --offline project.configs.instr += instr/keys.toml
cntrl --offline setup.Live = '{}'
cntrl --offline setup.Live.patch_lists.Keys = '{instrument = "keys"}'
```

Preview with `cntrl emulate cntrl-project.toml`. Browse to Strings and
press A. Look for `c0 02` in **MIDI and errors**. That selects the third
program even though only two names appear.

## Name MIDI controllers

Put CC numbers under the receiving instrument. Use those names for
switch actions and expression pedals.

```toml
[instruments.keys.controllers]
Expression = 11
Cutoff = 74

[switches.bright]
button = 'b'
on = {instrument = 'keys', controller = 'Cutoff', value = 96}
```

In the desktop app, pick a named controller in **Edit Switches** or
**Assign Expression Pedal**. A switch sends the value you enter. An
expression pedal sends values as you move it.

In a setup file, use the same instrument and controller names for an
expression input.

```toml
[trs_ports]
configurable-2 = 'expression'

[page_settings.expression.configurable-2]
instrument = 'keys'
controller = 'Expression'
```

For a FANTOM-07, copy `cntrl/maker/roland/fantom-07/controllers.toml`
into your project's `instr/` directory and reference it in `instrument_files`.
Use `[instruments.fantom07]` in the setup to set the MIDI output and channel.
