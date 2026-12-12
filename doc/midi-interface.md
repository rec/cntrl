# Use the pedal as a MIDI interface

Connect the computer to USB Device and an instrument to a physical MIDI port. Put this option at the top of the setup, before any tables.

```toml
is_midi_interface = true
```

Select the corresponding pedal port in your music application. Check the [MIDI monitor](midi-monitor.md) for traffic in both directions. Avoid sending the same input back to its source.

## Connect a USB instrument

Connect one supported USB MIDI instrument to USB Host. With the default settings, the computer gets an additional MIDI port named after that instrument. Look for **USB MIDI** if it supplies no name.

To hide that extra forwarding path while keeping the physical MIDI interface, add `forward_device_to_host = false` at the top of the setup. Keep both USB MIDI roles enabled for hosted forwarding.
