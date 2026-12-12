# Use the pedal as a MIDI interface

Use the pedal to play a hardware synth from a track on your computer. MIDI carries the notes. Listen through the synth’s headphones or audio outputs.

Connect the computer to the pedal’s **USB Device** port. Connect DIN Out to the synth’s MIDI In. Add this line above the first heading in [show.toml](patches.md) and [copy it to the pedal](setup-sync.md).

```toml
is_midi_interface = true
```

In your music application, set the track’s MIDI output to the pedal’s DIN port and match the synth’s receive channel. Play a few notes on the track. The synth should follow them. Check the [MIDI monitor](midi-monitor.md) for traffic in both directions. Avoid sending the same input back to its source.

## Connect a USB instrument

The **USB Host** socket faces the other way in this setup. Plug one supported USB MIDI instrument into it and keep the computer connected to USB Device. With the default settings, the computer gets an additional MIDI port named after that instrument. Look for **USB MIDI** if it supplies no name.

To hide that extra forwarding path while keeping the physical MIDI interface, add `forward_device_to_host = false` at the top of the setup. Keep both USB MIDI roles enabled for hosted forwarding.
