# Switch an amplifier channel

Some amplifiers change between clean and drive sounds when a footswitch closes an electrical contact. A relay lets a controller act as that footswitch. The MC6 Pro target used in the other lessons has no relay outputs. This example requires a controller that lists one.

Use a relay output compatible with your amplifier’s switching input. Check both manuals before connecting them. Replace `amp.tip` with an output declared by the controller.

```toml
[relays]
'amp.tip' = false

[patches.drive]
operation = 'relay'
relay = 'amp.tip'
action = 'engage'
```

The first table starts the contact open. Selecting the patch closes it. Put `Amp = ['drive']` in your [patch list table](patches.md) and select drive in Browser. Use `action = 'disengage'` in a second patch for the other channel. Test which channel each state selects before performing.
