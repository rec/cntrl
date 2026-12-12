# Repeat a performance

Use a replay to check the same footwork after editing a setup. It captures your actions in the [emulator](emulator.md). For a musical phrase you want to play on an instrument, use the [MIDI recorder](midi-files.md).

Use the original [show.toml](patches.md) with Piano first. Start `cntrl emulate show.toml --storage rehearsal` with a new directory. Turn on **Record replay** before the first input. Press A to send Piano, B to browse and A to send Flute. Turn recording off after the last release and choose **Save replay**. Name the file `take.toml`. Starting another take replaces the previous recording. Save it before closing the window.

To play back a file called `take.toml`, use the same setup and starting state. For a take made from a clean setup, choose a new storage directory.

```sh
cntrl emulate show.toml --scenario take.toml --storage replay-1
```

Compare the two Program Changes with the original run. Look in `replay-1/replay-output` for one PNG per display and the MIDI and error log in `trace.toml`. Add `--interactive` to keep playing from the final position.
