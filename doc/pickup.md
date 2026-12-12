# Avoid sudden controller jumps

Imagine your expression pedal is nearly at full volume. The next patch sets volume to 40. If the slightest movement sent the pedal’s physical position, you’d get a sudden burst of sound.

**Pickup** is on by default. Move the expression pedal down slowly. The volume stays at 40 until you reach or cross that value. From there it follows your foot, even as you move back up.

If you want the physical position to take effect immediately, add this at the top of [show.toml](patches.md), before any table headings. Turn down the amplifier before trying this.

```toml
pickup = false
```

[Copy the changed setup](setup-sync.md) and try the same movement. The first change now takes effect immediately.

To make an exception for one patch, put `pickup = true` in that patch’s table. Omit the field to inherit the setup choice.
