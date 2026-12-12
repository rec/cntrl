# Define an instrument

An instrument file is your address book for one synthesizer. It tells CNTRL where to send messages and which program number goes with each sound. Keeping it in a separate file lets several setups use the same names.

## Start a new project

In a new folder, run `cntrl setup create` to make a setup and instrument files. For this example, name the instrument `keys`. Enter the output name and the receiving channel for each instrument. Leave the next name blank to finish. Review the files before confirming. The wizard leaves existing files alone.

## Name the sounds

Suppose the instrument’s first three programs are Piano, a sound you don’t use, and Strings. Edit the existing table in `instruments/keys.toml`. Match the alias, output and channel to your rig.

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

The wizard lists the file in the main setup. If you created the fragment yourself, add this at the top of the setup, before any tables.

```toml
instrument_files = ['instruments/keys.toml']
```

Paths are relative to the file containing the reference. Run `cntrl setup add-patch-list show.toml` with your setup filename to choose sounds.

Preview your setup with `cntrl emulate show.toml` using the same filename. Browse to Strings and press A. Look for `c0 02` in **MIDI and errors**. That selects the third program even though only two names appear.
