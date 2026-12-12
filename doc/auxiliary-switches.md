# Add an external footswitch

Use a configurable socket that supports auxiliary switches. Connect a normally open switch between tip and sleeve. Replace `configurable-1` with your socket name in both places.

```toml
[trs_ports]
configurable-1 = 'aux'

[switches.start]
button = 'configurable-1.tip'
on = {type = 'start', output = 'din'}
```

Press the switch to send MIDI Start. For a second independent switch on the same socket, use `configurable-1.ring`. By default, closing both contacts triggers both assignments.

For an action that lasts only while held, use a [momentary assignment](momentary-latched.md).
