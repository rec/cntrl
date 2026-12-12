# Avoid sudden controller jumps

Pickup is on by default. After changing sounds, move the pedal through the destination’s last known value. Control resumes when you reach or cross it in either direction.

If you want the physical position to take effect immediately, add this at the top of your setup.

```toml
pickup = false
```

To make an exception for one patch, put `pickup = true` in that patch’s table. Omit the field to inherit the setup choice.
