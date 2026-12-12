# Display a cue

A computer running your show can put a reminder on the pedal so you can keep your eyes on the stage. Try a cue by hand before using it in a show.

Connect the pedal over USB. Find [its serial port](setup-sync.md) and close any application using it. Open that port in a serial terminal, a program that sends text directly to the connected device. Set the speed to 115200 baud and send the first line below. End each line with a newline and wait for `CNTRL OK` before sending another.

```text
CNTRL TEXT CUE Chorus next
CNTRL TEXT WARNING Backing track stopped
```

Use 1–80 printable ASCII characters. Keep the important words first because a small display can cut off the end.

Look for **Chorus next** on the pedal. The second example displays a warning instead. Each cue stays up for five seconds. A new message replaces it immediately. Switches keep working, and the current page returns when the message expires.
