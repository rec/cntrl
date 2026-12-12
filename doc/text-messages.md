# Display a cue

Send one of these lines to the pedal’s USB serial port. Close any application using the port first. End each line with a newline and wait for `CNTRL OK` before sending another.

```text
CNTRL TEXT CUE Chorus next
CNTRL TEXT WARNING Backing track stopped
```

Use 1–80 printable ASCII characters. Keep the important words first because a small display can cut off the end.

Each cue stays up for five seconds. A new message replaces it immediately. Switches keep working, and the current page returns when the message expires.
