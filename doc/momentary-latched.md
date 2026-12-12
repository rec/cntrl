# Give a footswitch a job

Suppose you want a sustain pedal. Pressing the switch should hold the notes, and releasing it should let them go. CNTRL calls this a **momentary** switch.

## Hold to sustain

Start with the two sounds in [show.toml](patches.md). Add this at the end of the file.

```toml
[switches.sustain]
button = 'A'
mode = 'momentary'
on = {controller = 64, value = 127, output = 'din', channel = 1}
off = {controller = 64, value = 0, output = 'din', channel = 1}
```

Reopen `cntrl emulate show.toml`. Press **F** until you see **Switches**, then press **C** to open it. Release the switches you used to get there. Now hold **A**, then release it. In **MIDI and errors**, look for `b0 40 7f` on press and `b0 40 00` on release. Those are the hexadecimal messages for controller 64 on channel 1, first at 127 and then at 0.

The page matters. In Browser, **A** still sends the highlighted patch. On Switches, **A** controls sustain. Press **F** to leave Switches.

## Tap to alternate

For a volume boost you can leave on, make B cycle between two levels. Add this below the sustain assignment.

```toml
[switches.level]
button = 'B'
mode = 'cycle'
steps = [{controller = 7, value = 60}, {controller = 7, value = 100}]
```

Reopen the setup and open Switches again with **C**. Press B three times. The messages should alternate between `b0 07 3c` and `b0 07 64`, volume 60 and 100. Releasing B leaves the volume where you set it.

For a single action, use just `button` and `on`. To change the action as you play, try [scenes](control-bindings.md). You can also [let a switch follow the looper or recorder](midi-looper.md#let-one-switch-follow-the-loop).

Other uses include [stepping through values](counters.md), [external switches](auxiliary-switches.md), [keyboard shortcuts](keyboard.md) and [amplifier channels](relay-outputs.md).
