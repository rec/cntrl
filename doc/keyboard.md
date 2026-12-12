# Use a USB keyboard

You can use a computer keyboard in two directions. Type a song name into the pedal, or use a footswitch to send a keystroke to a computer.

## Type a name on the pedal

Plug a computer keyboard into the pedal’s USB host port. Open [Songs and setlists](songs.md), choose a song and select **Rename**. In the editor, type the song or setlist name. Enter saves, Escape cancels and Backspace removes the previous character. Use **D/E** to move the cursor.

## Send a key to the computer

On a controller with keyboard output, this switch holds Space until you release A. Here `44` is the USB key number for Space. Add the example to [show.toml](patches.md) with no other assignment for A.

```toml
[switches.play]
button = 'A'
on = {operation = 'keyboard', action = 'press', keys = [44]}
gestures.release = {operation = 'keyboard', action = 'release', keys = [44]}
```

[Copy the setup](setup-sync.md), connect the pedal to the computer by USB and open **Switches** with **C**. Focus an empty text document. Tap A once and check that the cursor moves one space. The emulator logs keyboard actions without typing into your computer.
