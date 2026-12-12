# Define an instrument

Run `cntrl setup create` to make a setup and instrument files. Enter the output name and the receiving channel for each instrument. Leave the next name blank to finish. Review the files before confirming. The wizard leaves existing files alone.

## Name the sounds

Edit the existing table in `instruments/keys.toml`. Match the alias, output and channel to your rig.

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

If an assistant fills in the file, give it the exact model, firmware, expansion banks and MIDI manual. Ask it to cite the program list in comments, leave unknown slots blank and preserve your routing and shared defaults.
