# CNTRL as a desktop app

CNTRL adds new firmware to MIDI controllers. The desktop app gives a musician a place to prepare what their pedal displays and what each switch does. They can try the setup on a virtual pedal in the same window, copy it to a real pedal, and bring edits back after rehearsal.

The app opens from the user's desktop or application launcher. It uses the project and setup model described in the current-state plan. The same project also opens through the CLI, including the dialog workflow for people who start by typing `cntrl`. The labels below are proposed dialog copy. [Current-state plan](current-state.md) · [Bare-command workflow](simple-cntrl.md)

## 1. Install CNTRL and make a project

1. The user downloads the desktop app for their operating system, installs it using that system's normal app installation flow, and opens **CNTRL**. The installation includes the emulator needed to preview the controllers the app supports.
2. The start screen opens with a virtual MC6 Pro. Play the two starter sounds, with MIDI kept inside the app. **New Project**, **Open Project**, and recent projects are available alongside the preview. The starter uses temporary storage until the musician creates or opens a project.
3. **New Project** asks for a name and a folder. Let the user create a folder in the chooser and show the destination before confirming. If the chosen folder already contains a CNTRL project, offer to open it. If it contains setup files, offer to use them and show which files will be included. Confirm any proposed replacement of an existing file.
4. Ask which controller they want to try. If a supported pedal is connected, offer its model by name. Otherwise show the supported models with enough detail to identify each pedal, such as a picture and its switch count. The choice determines the physical button labels, screens, and features in the preview.
5. After **Create**, store the source files and setup selection in the project folder. Select **default** and open the project window. Record the initial state in local Git history. The user can reach this point with a computer alone.

## Reopen CNTRL and carry on

On a normal launch, resume where the user quit. If they quit while editing switch **B** in **My pedal · Rehearsal**, reopen that project and setup, with switch **B** selected, the field they were editing in focus, and the emulator on the same pedal page. Restore the open editor or review, pane sizes, scroll positions, and any unfinished input. Keep unfinished input as a draft until the user applies it and it validates.

Save the current setup with the project. Save the last open project and the desktop session on that computer. For the emulator, restore the session state needed to continue from the same page, selection, and point in a game or other activity. Use the same setup revision and resume the emulator's clock from the saved point. Release held emulator controls on quit and restore the emulator without replaying MIDI to external equipment. If the user left a pedal transfer in progress, check its outcome against the connected pedal before resuming the transfer view.

Use the start screen on the first launch, after **Close Project**, or when the app needs help reopening a project. **Close Project** leaves the app at the start screen and clears automatic reopening. Quitting with a project open remembers it. Keep recent projects by name and path on the start screen and in the **Open Recent** menu. **Open Project** opens a different folder and makes it the project to resume next time.

If the last project folder has moved, show its name and previous location on the start screen and offer **Find Folder**. Once the user locates it, restore the session and remember the new location. If the files or selected setup changed through the CLI or another editor, open the current revision, restore the corresponding editor selection where it still exists, and show any saved draft that needs review. When a source file needs attention, show the problem in the project window.

## 2. Try the pedal and change a switch

The project window shows the project name, the current setup, and the emulated pedal together. Keep **Copy to Pedal** visible. Put project management, backups, and file access in the app menus. Let the preview and editor fit next to each other on a normal desktop screen, and let either take the full width when the window is narrow.

1. The first setup contains two example sounds. A short prompt next to the emulated pedal points to the actual buttons used to choose and send a sound. The musician clicks a switch and sees a result such as **Program Change 2 on channel 1**. Explain that this selects a sound on a receiving instrument. The MIDI message can be inspected with the controller and instrument disconnected.
2. The virtual switches behave like the physical ones, including holds and combinations. Offer an editing action separately from playing a switch. For example, under **Edit Switches**, the musician selects **B** and sees the assigned action before changing it. Keep **Play** available so they can try the new assignment immediately.
3. To add their own sound, the editor asks for the receiving instrument and its program number. Offer channel 1 as a starting value. Introduce MIDI ports, banks, and expression settings as the user encounters a field that needs them. Show the real controller label beside each assignment. A user who wants a multi-state switch can choose an existing control or describe its states and which switch advances them.
4. When a change validates, save it to the current setup and update the preview. Show **Saved in default**. If an input is invalid, keep it available for correction, explain the problem beside the field, and keep the last working setup playable. If a preview is still loading, show which revision is visible. Undo saves the previous value as a new edit.
5. **Connect MIDI Instrument** offers the computer's available outputs. The user chooses where the virtual pedal sends messages. Show that connection beside the preview and provide a disconnect action. Start with MIDI confined to the emulator so a first click can be tried without sending messages to external equipment.

For a display change, the user opens the setup settings and reads the actual **Horizontal scroll time**, such as **75 ms**. They enter **250 ms**, try a page change on the virtual pedal, and later try it on the hardware. They can undo the edit or change the value again from the same field.

Use the existing emulator on screen as an embedded part of the window. It runs the shared firmware UI and MIDI runtime with the selected controller's capabilities and physical labels. A preview of the desktop setup compiles the current project. **Preview Pedal** is a separately labeled action for viewing the setup already on a connected pedal. In that view, load the pedal's compiled setups, stored assets, language packs, and preferences as they exist on the device. Offer an explicit import when the user wants a copy they can edit in the project. [Emulator guide](../doc/emulator.md)

## 3. Copy a setup to a real pedal

1. The musician connects the pedal by USB and clicks **Copy to Pedal**. Detect compatible controllers and choose the matching target from the project and device. If several pedals are attached, show enough identifying information for the user to pick the right one. If nothing is detected, tell them what to connect and offer **Try Again**.
2. If the pedal needs CNTRL firmware, show the supported installation path in the app. Explain that firmware is the software on the pedal and that setup copies are the musician's settings. Guide the user through the supported backup and installation steps and show the verified firmware version before allowing setup transfer. Where a model or installation path is unavailable, state that in the dialog and keep the emulator available.
3. Before copying, show the destination pedal, the setup name, and which existing setup would be updated. If the pedal has saved edits to the same setup, open the review before replacing them. Run the existing preparation and transfer workflow with progress and readback verification. After success, offer **Use on Pedal** and show which setup is playing there.
4. If USB disconnects or a transfer fails, keep the desktop edit. Show the last verified pedal state when known. After reconnect, check the pedal before offering to retry. Keep the dialog's status distinct from the project save status, so **Saved in default** and **Copied to pedal** each describe the right place.

The musician can then unplug the pedal and use it standalone. The project still opens with the last desktop setup on the computer.

## 4. Bring edits back and build up a project

At rehearsal the musician changes a setting or a switch on the pedal. When they return, they reopen the project and click **Get Changes from Pedal**. The app identifies the pedal and setup, then shows the changes with the names used in the editor. For scroll time, the review might show **75 ms → 250 ms**. If the computer also changed the value to 500 ms, show the last copied value and both edits. Let the user choose the result. Accepting the review saves the edit to the current project and makes it available in the emulator. If the pedal has a setup the project does not recognize, offer to recover it as a new setup.

Use **Setups** to choose, create, or copy a setup. Offer a fresh setup or a copy of the one the musician is using. Keep the selected setup when they close the app. A user with one setup can stay in **default** and work from the same project window.

Keep the ordered source files and saved changes together in the project and record them in local Git history. **Open Project Folder** makes the files available in the system file manager. **History** shows edits by their meaning, such as **Set horizontal scroll time to 250 ms**. Offer **Undo** and report a pending history entry if Git is unavailable, with the edit still saved. When the musician wants to share or reorganize a change, **Save Changes to Files** can put it into a new source file or show the existing source it would update and any other setups affected. Use the short directory names from the current-state plan.

Offer **Back Up Pedal** and **Restore Backup** through file dialogs. A restore preview identifies the pedal, archive, and data that will be restored before asking the user to proceed. Keep backup and recovery status readable from the app.

## What belongs in the app

The app covers the musician's work of creating and editing setups, using songs and setlists, trying the virtual pedal, managing a supported connected pedal, exchanging changes, and recovering their data. Add a visible action when it helps the musician complete one of those tasks. Keep low-level tools for developing, building, and qualifying CNTRL firmware in the CLI. This includes raw USB commands, development images and artifact publishing, hardware qualification probes, internal timing and memory diagnostics, and test fixtures.

App actions should use the same project, compiler, emulator, sync, and device services the CLI uses. Put reusable behavior below both entry points. Distribute the app with its supported emulator components and device resources. Keep project files portable between operating systems and between users who launch the app and users who work in a terminal.

## Proposed addition to `AGENTS.md`

Add the following section after **Emulator fidelity** in the project `AGENTS.md`.

> # Desktop app and CLI
>
> Keep one project model and one implementation of project loading, editing, validation, compilation, preview, sync, and pedal transfers. Both interfaces must use the same source files, saved changes, setup selection, and revision history. Preserve the existing emulator fidelity rules in the embedded preview.
>
> A workflow offered by both interfaces must have the same defaults, effective values, saved results, and effects on the pedal. Apply the same validation, conflict handling, confirmations for destructive operations, and recovery rules. Present the choices in a form that suits each interface.
>
> Make everyday musician workflows complete in the app, including their common error and recovery paths. Keep developer commands and low-level diagnostics in the CLI. CLI capabilities may extend beyond the app. For new user-facing capabilities, identify the intended entry points and verify the full workflow through each one that exposes it.
>
> Test shared behavior at the service boundary. When a change affects both interfaces, exercise both public entry points where their wiring or presentation can affect the outcome. Include a round trip that creates or edits a real project in one interface, opens it in the other, and verifies the effective setup or device revision.

## Acceptance walkthroughs

1. Give a new user the installed app and no pedal. Ask them to click a virtual switch and find the outgoing message before creating a project. Create a project and assign a different action. Select a second setup, navigate to a pedal page, and leave an editor field partly filled. Quit and relaunch. Check that the project, setup, editor position, input, and emulator state are back on screen. Resume a game from the same point and verify that restoring a session sends no external MIDI. Use **Close Project**, quit, and check that the next launch opens the starter preview.
2. Connect a supported pedal. Ask the user to preview and copy their setup, select it on the pedal, edit a setting there, and accept the edit on the computer. Repeat with a conflicting computer edit and with a transfer interrupted by a USB disconnect.
3. Open an existing project in the app, change the scroll time, and open the same folder with the CLI. Verify the current setup and effective duration. Make another edit through the CLI and reopen the project in the app. Verify that both use the same saved history and produce the same effective setup.
4. Verify the installation and first-use flow on macOS, Windows, and Linux. Exercise a small app window, keyboard navigation, and the case where two pedals are attached. Move the project folder while the app is closed, locate it on the next launch, and check that its selected setup opens and that the next launch uses the new location.
