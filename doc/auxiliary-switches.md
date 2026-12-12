# Add an external footswitch

An external footswitch gives you another button without taking over A through F. Here it starts a drum machine connected to the pedal’s DIN Out. Set the drum machine to follow MIDI Start.

Use a configurable socket that supports auxiliary switches. Connect a normally open switch between tip and sleeve. Add these sections to [show.toml](patches.md). The first tells the pedal what you plugged in. The second gives that switch a job. Replace `configurable-1` with your socket name in both places.

```toml
[trs_ports]
configurable-1 = 'aux'

[switches.start]
button = 'configurable-1.tip'
on = {type = 'start', output = 'din'}
```

[Copy the setup](setup-sync.md), open **Switches** with **C** and press the external switch. Look for MIDI Start on DIN Out in the [monitor](midi-monitor.md). For a second independent switch on the same socket, use `configurable-1.ring`. By default, closing both contacts triggers both assignments.

For an action that lasts only while held, use a [momentary assignment](momentary-latched.md).
