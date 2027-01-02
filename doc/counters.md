# Step through controller values

Use a **counter** when two volume levels aren’t enough. Each press changes a stored number and sends the new value to the instrument. Here controller 7 sets the volume on channel 1.

Start with a fresh copy of [show.toml](patches.md). If you’ve already assigned A to sustain, remove that assignment first. Add both sections below. The first defines the range and the second connects the switch to it.

```toml
[counters.volume]
type = 'control-change'
output = 'din'
channel = 1
controller = 7
initial = 90
minimum = 60
maximum = 110
step = 5
boundary = 'bounce'

[switches.volume]
button = 'A'
on = {operation = 'scroll-counter', counter = 'volume'}
```

Reopen the setup in the emulator. Find **Switches** with **F** and open it with **C**. Press **A** six times. In **MIDI and errors**, look for messages beginning `b0 07`. The last byte should read `5a`, `5f`, `64`, `69`, `6e`, then `69`. Those are the hexadecimal values for 90, 95, 100, 105, 110 and 105. The first press sends the initial value. The sixth press goes down because `bounce` reverses at the limit.

The counter keeps its place even if another patch changes the volume. To start from the last volume CNTRL sent, [read the destination](values.md).

Omit `boundary` to wrap to the other end. Use `direction = 'backward'` in the action to step the other way.
