# Switch an amplifier channel

Use a controller with a relay output compatible with your amplifier’s switching input. Check both manuals before connecting them. Replace `amp.tip` with an output declared by the controller.

```toml
[relays]
'amp.tip' = false

[patches.drive]
operation = 'relay'
relay = 'amp.tip'
action = 'engage'
```

Add `'drive'` to a [patch list](patches.md). Use `action = 'disengage'` in a second patch for the other channel. Test which channel each state selects before performing.
