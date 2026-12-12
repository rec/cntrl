# Loop a phrase

Choose **Loop** in the [recorder’s Commands menu](midi-files.md). Start the [clock](midi-clock.md). With one switch, tap to arm recording for the next beat. Play your phrase and tap again to finish on a beat. The first take sets the loop length.

Double-tap to play or stop. To overdub, tap during forward playback and again to finish. Overdubs start and end at loop boundaries. **Undo overdub** removes the most recent completed layer.

## Keep the loop

Hold to open **Commands** and select **Save loop** before changing setups. Stop cancels unfinished work but keeps the last completed loop. After losing an external clock, restore it and select Play again.

To record only channel 1 from DIN In, add this to your setup.

```toml
[page_settings.looper]
inputs = ['din']
channels = [1]
```
