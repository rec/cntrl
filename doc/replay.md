# Repeat a performance

Turn on **Record replay** before the first input. Turn it off after the last release and choose **Save replay**. Starting another take replaces the previous recording. Save it before closing the window.

To play back a file called `take.toml`, use the same setup and starting state. For a take made from a clean setup, choose a new storage directory.

```sh
cntrl emulate show.toml --scenario take.toml --storage replay-1
```

Look in `replay-1/replay-output` for one PNG per display and the MIDI and error log in `trace.toml`. Add `--interactive` to keep playing from the final position.
