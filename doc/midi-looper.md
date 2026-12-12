# Loop a phrase

A loop is a phrase that repeats while you play over it. Start with a simple four-beat bass line. You’ll use the recorder switch for every step.

1. Set the [tempo](midi-clock.md) and open the verse with the [recorder on B](midi-files.md).
2. Hold **B** to open **Commands**. Tap to reach **Loop** and double-tap to select it.
3. Tap **B** to get ready. Recording starts on the next beat. Play four beats and tap again to finish. The first take sets the length of every repeat.

Double-tap to play or stop. An overdub adds a layer on top of the original. To record one, tap during forward playback and again to finish. Overdubs start and end at loop boundaries. **Undo overdub** removes the most recent completed layer.

## Keep the loop

Hold to open **Commands** and select **Save loop** before changing setups. Stop cancels unfinished work but keeps the last completed loop. After losing an external clock, restore it and select Play again.

To record only channel 1 from DIN In, add this to your setup.

```toml
[page_settings.looper]
inputs = ['din']
channels = [1]
```
