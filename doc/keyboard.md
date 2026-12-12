# Use a USB keyboard

Plug a keyboard into the pedal’s USB host port. In **Rename**, type the song or setlist name. Enter saves, Escape cancels and Backspace removes the previous character. Use the pedal’s position buttons to move the cursor.

## Send a key to the computer

On a controller with keyboard output, this switch holds Space until you release A.

```toml
[switches.play]
button = 'A'
on = {operation = 'keyboard', action = 'press', keys = [44]}
gestures.release = {operation = 'keyboard', action = 'release', keys = [44]}
```

Focus the application you want to control before pressing the switch. The emulator logs keyboard actions without typing into your computer.
