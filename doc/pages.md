# Find your way around the pedal

A **page** gives the switches a job. For instance, **C** can tap the tempo on Time or freeze a list of messages on MIDI Monitor. Check the page title before pressing a switch.

## Try it on screen

Open the [starter example](cross-platform.md).

```sh
cntrl emulate examples/browser/program-changes.toml
```

On the default MC6 Pro layout, press **F** repeatedly. Watch the tool title change. Stop at **Time** and tap **C** several times at a steady pace. Look for a tempo close to your tapping speed.

When a guide names a control, use these switches in a menu.

| Action | Switch |
| --- | --- |
| Previous or Next | A or B |
| Confirm or open | C |
| Previous Section or Next Section | D or E |
| Back | F |

At **Setups**, **Songs and setlists**, **Switches** or **Settings**, press **C** to enter. Press **F** to back out before browsing pages again. During a [song](songs.md), hold **F** to browse tools. A short click advances the song.

The built-in page catalogue contains no blank page. When a setup leaves both the page definitions and the region page lists unspecified, CNTRL inserts one blank stop into the default rotation. Browser mode puts it last, after any available games. Song and setlist mode start on that stop and show the performance view. If you supply a page list, include a blank page yourself wherever you want one.

## Choose a tool

- **No sound?** [Watch MIDI traffic](midi-monitor.md), [check a cable](midi-cable-test.md) or [stop stuck notes](panic.md).
- **Connecting equipment?** [Route MIDI between ports](midi-processing.md) or [use the pedal as a computer interface](midi-interface.md).
- **Playing in time?** [Set the tempo](midi-clock.md), [arpeggiate a chord](arpeggiator.md) or [loop a phrase](midi-looper.md).
- **Saving a performance?** [Record or play a MIDI file](midi-files.md).
- **Changing the display?** [Choose a language](languages.md), [display a cue](text-messages.md) or [style labels](formatting.md).

## Keep just two pages

When troubleshooting, you might want only Browser and MIDI Monitor. A **region** is an area of the display that cycles through a list of pages. Add this to a copy of [show.toml](patches.md) to try one region.

```toml
[pages.sounds]
type = 'browser'

[pages.traffic]
type = 'midi-monitor'

[regions.main]
pages = ['sounds', 'traffic']
```

Reopen the copy and press F to switch between the two pages. This list replaces the usual choices. Remove all three tables to restore the defaults.
