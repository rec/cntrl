# Test a MIDI cable

When [MIDI Monitor](midi-monitor.md) shows a message leaving the pedal but your instrument stays silent, try the cable by itself. Use a pedal with matching input and output sockets. You’ll send a message out one end of the cable and check whether it comes back through the other.

Disconnect instruments from both test outputs. The test sends a stream of breath-controller changes that can affect a live performance.

1. Connect the cable from the pedal’s MIDI Out to its matching In.
2. Press **F** to reach **MIDI Cable Test** and press **C** to turn it on.
3. Check **Out** and **In**. Blue means the message came from DIN, green from TRS. The opposite color on an input means the cables cross.
4. Press **C** again to stop the test before reconnecting instruments.

With a working DIN cable, expect a blue indication at DIN In. A grey input means no matching messages are returning. Try a known good cable to isolate the fault.

For a custom [page cycle](pages.md), include `'cables'` in a region and add this page.

```toml
[pages.cables]
type = 'cable-test'
```
