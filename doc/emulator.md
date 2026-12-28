# Try your setup with an instrument

Open **CNTRL** to try a virtual MC6 Pro with two example patches. Press **B** to highlight Flute, then **A** to send its Program Change. The starter keeps MIDI inside the app. Look for the message in **MIDI and errors**.

Choose **File → New…** to pick your controller and save a setup, or **File → Open…** to work on an existing project. When you quit with a project open, CNTRL remembers the selected setup and the last page you visited. **File → Close Project** returns to the starter preview.

If you installed CNTRL with the emulator extra, you can open a project window by typing `cntrl`. From a project folder, these commands read and change the same setup the app uses.

```sh
cntrl project
cntrl --offline setup.current.scrolling.horizontal_duration = "250 ms"
```

## Edit a setup and copy the project

Use **Add Patch** to name a program on your MIDI instrument. Choose **Edit Switches** to assign that patch to a switch. Use **Alternate with** or **More States** to play patches in order on successive presses. On the MC6 Pro, press **F** until you reach **Switches**, then **C** to open it and try your assignment.

Connect your pedal by USB and choose **Copy to Pedal**. This [copies the whole State](state.md#copy-the-whole-state-to-the-pedal), including every setup, the selection, songs, setlists and preferences. Review the removals before confirming. CNTRL saves a ZIP backup first. If the pedal is running its original firmware, the app offers to install CNTRL.

Use **Get Changes from Pedal** to [review the whole State](state.md#bring-pedal-edits-back). You can bring back changes to any setup, switch to the setup selected on the pedal, and review shared instruments, songs, setlists and device preferences together. Choose which changes to keep and click **Apply**.

## Open a standalone preview

The emulator lets you rehearse changes before copying anything to a pedal. Start with [the first lesson](cross-platform.md) to install it, then open [your two-patch setup](patches.md).

```sh
cntrl emulate show.toml
```

## Which firmware am I previewing?

The desktop app and `cntrl emulate` build the native emulator from the
checkout you activated. You can keep your project in a different folder.
To try another checkout explicitly, use
`cntrl emulate show.toml --source-root ../cntrl`.

Each launch checks for source changes, including uncommitted edits, then
asks the executable for its Git revision. A mismatch stops the launch.
The packaged desktop app checks its bundled executable against the
installed package revision. Updating a checkout leaves a running preview
alone.

`cntrl version --local` shows the last verified native build for the
activated checkout, including its path. It flags a changed or missing
executable without running it. Matching revisions alone can't tell you
whether you've edited the sources since the build. Open **Pedal → Check
Compatibility…** to see the running preview's revision as well.

## Play the switches

Click a switch or press its letter on the keyboard. Right-click or Shift-click to hold it while you press another switch. Leaving the window releases held controls.

Click **B** until Flute is highlighted, then **A**. Check **MIDI and errors** for `c0 01`, the Program Change for Flute. At first, MIDI stays inside the emulator.

## Hear the result

1. Connect your synthesizer to a MIDI interface on the computer. Set it to receive on channel 1.
2. Find the emulator output corresponding to `din` in your setup. Choose **Host MIDI…**. If prompted for an input, cancel that choice. For the output, select the interface connected to your synthesizer.
3. Press **A** again, then play a note on the synthesizer. Program Change selects a patch without playing a note. Try both patches and listen for the difference.

Choose **Host MIDI…** again to disconnect. If the names don’t match the patches you hear, check the instrument’s current bank and [program numbers](instrument-definitions.md).

## Preview a connected pedal

Choose **Pedal → Preview Pedal** to try the setup currently selected on a connected MC6 Pro. The app reads the pedal’s compiled setups, assets, languages and preferences. Changes you try in the preview stay on the computer. Choose **Preview Project** to return to the project, or **Import Pedal Setup** to recover a setup you can edit.

From the command line, omit the setup filename to preview a [connected pedal](setup-sync.md#identify-the-pedal).

```sh
cntrl emulate
```

For file previews, use `cntrl emulate show.toml --storage trial` with a new directory to keep an experiment separate. You can also [save and repeat your switch presses](replay.md).
