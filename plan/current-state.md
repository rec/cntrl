# Current state of a CNTRL project

CNTRL adds new firmware to MIDI controllers. A setup describes what the controller shows and what it does when you use it. A musician should be able to open a folder, change how a switch or page behaves, try it, and come back tomorrow to the same setup.

The current setup in a folder is the result of applying its saved changes to an ordered list of source files. CNTRL saves edits as they happen and records them in Git. Users can keep working that way indefinitely. When they want to organize their files, they can move changes into a new source file or apply them to the files they already use. The resulting setup should behave the same after either operation.

## What a beginner does

### Open a folder and try the controller

1. The user makes or chooses a folder for their music and runs `cntrl` there. On the first run, CNTRL shows the folder name and opens a setup called `default`. The user can start editing immediately. CNTRL saves the setup in the folder and selects it for future launches.
2. The dialog offers **Try on screen**, **Edit setup**, and **Copy to pedal**. A short description explains that a setup holds the sounds, switches, and pages for this controller. Show the setup name in the dialog title. Introduce MIDI ports, channels, and program numbers when the user reaches a field that needs them.
3. **Try on screen** opens the emulator for the controller model the user has chosen. If they have connected a supported pedal, offer its model. Otherwise let them choose from the supported models. Start with two example sound names and show the MIDI message each sends. The preview can run without a pedal or synthesizer. Explain in the preview that hearing a sound requires a MIDI instrument receiving the message.
4. **Edit setup** shows the user's sounds, switch assignments, and pages in ordinary language. To add their own sound, ask which instrument should receive it and which program to select. Offer channel 1 as a starting value and show where to change it. To assign a switch, show the controller's actual button labels and let the user pick the sound or action from the setup.
5. After a successful edit, show a short confirmation such as **Saved in default**. The emulator shows the saved version. Closing CNTRL and running it again in the same folder opens the same setup with the edit in place. The user learns about the files when they ask to see them or choose to share a reusable part.

If the folder already contains setup files, offer **Use an existing setup** with a preview of the files that contribute to it. Create and select `default` for a new project. For an existing authored setup, adopting it under that name should preserve its source files and effective values. A folder with several unrelated setups needs a choice of which one to adopt. Keep opening a different folder meaningful, since its setup selection and edits belong to that folder.

### Try a setting on the pedal

1. The user connects a pedal already running CNTRL and chooses **Copy to pedal**. Show the controller, the destination setup, and the changes being copied. Detect the port and use the matching target. If several pedals are attached, ask which one to use. If the pedal still needs CNTRL firmware, show the installation guide and let the user continue editing or previewing.
2. After transfer and verification, offer **Use on pedal**. Show the setup the pedal is using alongside the current desktop setup when they differ. Choosing a setup in the desktop dialog changes what the user is editing. Choosing **Use on pedal** changes what the pedal is playing.
3. In the setup editor, the user finds **Horizontal scroll time**. Show the effective value and its unit. If the setup is using 75 ms, show 75 ms even when CNTRL's default for a fresh setup is 500 ms. A details view can show where the value comes from. The edit field accepts a value such as `250 ms` and explains the valid range if the input is rejected.
4. Entering 250 ms saves a change to the current setup immediately. The user previews it or copies the change to the pedal, switches between Arpeggiator and Time, and tries 500 ms the same way. **Undo** restores the previous saved value. An explicit **Use default** action clears the setup override and previews the resulting duration, including any pedal-wide preference relevant to the connected device.
5. The terminal workflow should use the folder and current setup for the same operation. A user should be able to discover how to read or change the duration, preview it, and copy it from `cntrl --help` or the dialog. The operation should identify the setup it changed and the effective value. It should work without requiring a setup name, target path, exported TOML, or handwritten overlay. Command names and argument spelling are implementation decisions.

On transfer failure, keep the desktop edit available and show whether the pedal still has the previous verified revision or whether its revision needs to be checked. Retrying should use the same local setup and check the attached pedal's current revision first.

### Bring an edit back from the pedal

The user changes a setting or assigns a switch on the pedal at rehearsal. Back at the computer, they open the same folder, connect the pedal, and choose **Get pedal changes**. The dialog identifies which setup the changes belong to and shows a review in terms the user saw when editing. For example, **Horizontal scroll time** shows **75 ms → 250 ms**. Accepting it saves the change in the project and records a local Git commit.

If both sides reached 250 ms, the change is already agreed. If the computer changed the same value to 500 ms, show **Last copied 75 ms**, **Computer 500 ms**, and **Pedal 250 ms**, with a choice of which value to keep. Changes to different settings can be accepted together. If CNTRL cannot establish the shared revision, show the available values and ask for an explicit choice. If the pedal has an unknown setup, offer to recover it as a new setup.

The user can review and reapply the result in the emulator before copying it back. When the computer and pedal agree, the next sync should show **No changes**. Keep pedal-wide preferences distinct in the dialog so changing a setup's scroll time or bindings has the intended scope.

### Create another setup and organize the files

Most users can stay in `default`. When they need another setup, they choose **New setup** in the dialog. Offer a fresh setup or a copy of the one they are using. The dialog makes their choice current and remembers it after closing. A copy starts with the same effective configuration and can reuse the same files. Later edits belong to the selected setup until the user applies them to a shared source.

**Save changes to files** offers two choices. **Save to a new file** lets the user name a reusable file and adds it to the setup's source list. **Apply to existing files** shows which file supplied each value and which other setups use that file. Show a preview before changing shared files. The ordinary edits are already saved while the user decides where to put them.

The proposal starts with a setup file and creates further directories as users first save something in them. A possible layout is `setup/default.toml` for the starter setup, with its source list and saved changes stored as TOML in the project. CNTRL should use the same directory names on small screens and on disk.

| Directory | Contents |
| --- | --- |
| `instr/` | Instrument definitions, program-name tables, and instrument-specific tags. |
| `patch/` | Reusable sounds, MIDI actions, and scenes. |
| `list/` | Ordered patch lists for browsing and playing. |
| `setup/` | Named setups and their composition records. |
| `song/` | Songs and their song-specific scenes. |
| `set/` | Setlists that order songs for a performance. |
| `control/` | Button and expression assignments, keyboard shortcuts, and multi-state switch definitions. A definition gives the states, what each does, and how the switch moves between them. The setup or song assigns it to a physical switch. |
| `route/` | MIDI routing, filters, channel remapping, clock routing, and USB or TRS assignments. |
| `page/` | Page layouts and display allocation. |
| `style/` | Patch views, typography and color choices, and tag styles. |
| `media/` | MIDI files and recordings, artwork, fonts, and animations. |

Keep the initial setup small. A song-specific scene can live with its song, and a setup's layout, scroll duration, and switch assignments can live together until someone wants to reuse them. Split a file when the split helps the user find or share something.

## How the project records its state

- **Current setup.** Store the selected setup by a stable identifier in the project folder. Use the display name for the dialog and filenames where practical. Resolve sources relative to the file declaring the reference. Allow explicit external sources and show when the setup depends on one.
- **Base files.** Record their order and the exact revisions used for each build. Include transitive files, referenced media, defaults, the controller target, and compiler identity. Reuse CNTRL's source archive and compiled baseline where possible. Retain the recipe with the pedal deployment so a desktop project can recover it.
- **Changes since the base.** Record edits against fields or stable object IDs, including the value or revision they expected to find. Support setting or clearing an override, and add, move, or remove entries when those editors are introduced. A list index alone is too fragile for a patch list, song, or multi-state switch that can be reordered. Distinguish clearing an override from removing a named object. Coalesce repeated edits to a scalar against the same base. Trying 250, 500, and 300 ms from 75 ms leaves one pending change, 75 → 300 ms. The history can retain the intervening saves.
- **Effective setup.** Compose the sources and changes before validation and compilation. Use that result for the editor, emulator, copy, and sync preview. Display inherited values in the editor and record a setup-level override only when the user makes one. Compile a normal pedal setup and record which exact revision was copied. Stage updates so an interrupted copy leaves a usable setup.
- **Source changes.** Compare against the last agreed revision during sync. Use existing three-way review for pedal data created before edit recording. Where a pedal editor can record an edit directly, retain its base and identity with the edit. Treat explicit source edits and generated bundles by the same revision rules so external file changes and a reconnect cannot silently roll back a newer edit.
- **Moving changes to files.** Preview the proposed writes and build again with those edits removed from the pending changes. Compare the effective setups for the chosen target. Include other setups that share any modified file, and show their proposed changes before applying. Publish the new files, source list, and remaining edits together after validation. If the move fails, the saved changes are still available to play or retry.

## Automatic history

Initialize local Git history for a new project. When the folder belongs to an existing repository, use that repository and scope CNTRL's commits to the project files changed by the operation. Record setup creation, edits, selection, accepted pedal changes, and moves into source files. Include project-owned source and media used to reproduce the project. Use the archive or a Git revision to identify inputs outside the project. Put generated firmware, compiled previews, and caches outside the tracked project state.

Save first, then record the Git commit. If Git cannot record it, keep the edit saved, show that the history entry is pending, and allow retry. Preserve already staged and unrelated changes. Show a simple **History** view with descriptions such as **Set horizontal scroll time to 250 ms**. Undo writes a new change that restores the prior value. A project can be reviewed or shared with ordinary Git commands when the user wants them.

## Implementation and acceptance

1. Add the directory entry point and persistent setup selection. Reuse the current setup wizard and compiler. Verify first launch, relaunch, setup switching, and adoption of an existing authored setup.
2. Add changes as a build input for the numeric settings already editable on the pedal. Start with horizontal scroll time and cover editing, undo, preview, and copy using the existing firmware document. Test save failure and unavailable Git separately.
3. Integrate with source archives and setup sync. Verify 75 → 250 ms from pedal to desktop, with a concurrent desktop edit to 500 ms and with unrelated edits on each side. Verify import from a pedal with no shared revision, transfer retry, and two connected pedals. A rebuild and copy of an accepted edit must produce the chosen value and leave the next sync with no changes to reconcile.
4. Add the two save-to-files operations. Verify that extracting a reusable source reproduces the setup and that editing a shared source shows every affected setup. Then extend the same model to bindings and multi-state switches, patches and lists, songs and setlists, routing, pages, styles, and media as their editors adopt it.
5. Give a new user an empty folder and a controller model, then ask them to preview a sound, change scroll time, close and reopen CNTRL, and find the change. Repeat with a connected pedal for the copy and return-sync steps. Success means they can do this from the visible controls and messages without being taught the setup file structure or Git.

The existing setup wizard, source archive, and sync review are the starting points for the implementation. [Setup wizard](../cntrl/browser/setup_create.py) · [Source archive](../cntrl/browser/source_archive.py) · [Setup sync](../doc/sync.md) · [Setup directory names](../doc/setup-sync.md#organize-more-than-one-setup)
