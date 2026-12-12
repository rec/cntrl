# Test a MIDI cable

Disconnect instruments from both test outputs. The test sends a stream of breath-controller changes that can affect a live performance.

1. Connect the cable from the pedal’s MIDI Out to its matching In.
2. Open **MIDI Cable Test** and press Confirm to turn it on.
3. Check **Out** and **In**. Blue means the message came from DIN, green from TRS. The opposite color on an input means the cables cross.
4. Turn the test off before reconnecting instruments.

A grey input means no matching messages are returning. Try a known good cable to isolate the fault.

For a custom [page cycle](pages.md), include `'cables'` in a region and add this page.

```toml
[pages.cables]
type = 'cable-test'
```
