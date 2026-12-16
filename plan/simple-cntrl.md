# Using CNTRL by typing `cntrl`

A musician types `cntrl` to open a project, then answers the dialogs and edits files when they want to. A project folder holds the files and saved changes for one or more controller setups. A setup describes what the pedal displays and what its switches do. CNTRL remembers which setup the musician last worked on in each project. [Current-state plan](current-state.md)

The only command in this workflow is `cntrl`. The dialogs handle choosing a folder, finding a connected pedal, choosing the matching controller model, previewing a setup, and copying it to the pedal. The labels below are proposed dialog copy.

## 1. The user has never created a CNTRL folder

The user opens a terminal and types `cntrl`. Show **Set up your controller** with a short explanation. “Choose a folder for your pedal settings. You can try them on screen before connecting a pedal.”

1. Show the full path of the folder where they ran the command. Offer **Use this folder**, **Choose another folder**, and **Cancel**. The folder chooser can create a folder. This lets a musician start from their home directory and make a folder named for their rig in the same dialog.
2. Show what will be created before the user confirms. “Create setup **default** in **My pedal**?” If the folder contains setup files, offer **Use existing files** so they can preview what CNTRL found and choose a starting setup. Preserve their existing files and show any filename collision before proceeding.
3. After **Create**, save the setup and make it current. Start local Git history where needed and record the creation. Open the project dialog with **default** and the folder name in the title. The user can finish this step with a computer alone.
4. Offer **Try on screen** as the first action. If CNTRL knows the controller model, use it. Otherwise let the user choose a model with a recognizable name. The preview shows the controller's actual button labels and lets the user send an example sound change and see the resulting MIDI message. Explain that hearing that sound requires an instrument receiving the message.
5. When the user is ready to change something, **Edit setup** shows the sounds, switches, and pages. **Open files** opens the current setup's files in the desktop file manager or editor. The first successful edit gets a short confirmation, such as **Saved in default**. On the next launch from this folder, they see the edited setup again.

Canceling before creation closes the dialog with the selected folder intact. If creating the setup fails, show the file or folder that caused the failure and let the user choose another destination or retry.

## 2. The user has a CNTRL folder and runs `cntrl` somewhere else

Show **Open a CNTRL folder**. Include the current terminal folder so the user can see why their usual setup did not open. List recently opened projects by name and path, most recent first. For example, “My pedal · Documents/My pedal”. Clicking a valid entry opens that project's last selected setup.

Offer these actions in the same dialog.

- **Open another folder** lets the user find a moved project or one copied from another computer. Read the selected folder and open it when it contains a CNTRL project. If it contains only authored setup files, offer to use them in a project.
- **Create a project** opens the first-run folder picker, where the user can choose the current folder or a new one. Confirm the destination before saving anything.
- **Open parent project** appears when the terminal is in a subfolder of a recognized project, such as `instr/`. Show the parent project's name and path.
- **Cancel** closes the dialog.

Remember projects on the computer after a successful open. If a recent folder has moved, show its last known location and offer **Find folder**. Replace the stale entry when the user finds it. A musician with no recent entries can still open any existing folder through the chooser. A project opens the same way whether it was just picked in a dialog or was already the terminal's working directory. Opening it from the dialog applies to that session, and the next bare `cntrl` can find it through the recent list.

## 3. The user runs `cntrl` in a CNTRL folder

Open the project's current setup directly. Show the project folder and setup name in the title, for example **My pedal · default**. A musician with one setup can ignore the setup picker. The next launch in that folder opens whichever setup they last selected there.

| Action | What the user can do |
| --- | --- |
| **Edit setup** | Change a sound, a switch assignment, or a setting. Save each accepted edit in the current setup and show its effective value. |
| **Open files** | Open the source files and the saved changes for this setup. Show their names and what each contributes. |
| **Try on screen** | Preview the current saved setup in the emulator. |
| **Copy to pedal** | Choose a connected controller if there is more than one, review the destination setup, and copy. Offer **Use on pedal** after verification. If the pedal needs CNTRL firmware, show the installation steps from the dialog. |
| **Get pedal changes** | Review edits made on the connected pedal, resolve conflicting values, and save accepted changes to the matching desktop setup. |
| **Setups** | Switch to another setup, create a fresh one, or copy the current setup. Remember the selection in this folder. |
| **Save changes to files** | Move saved edits into a new source file or apply them to existing files. Show which other setups use a shared file before the user approves changes to it. |
| **History** | Show saves in plain language and let the user undo a change. Save that undo as a new revision. |
| **Open another project** | Return to the folder chooser. |

For example, the user opens **Edit setup**, finds **Horizontal scroll time**, and changes **75 ms** to **250 ms**. They see **Saved in default**, choose **Try on screen**, and then **Copy to pedal** to try it on the hardware. They can pull a later edit back from the pedal from the same dialog. The review shows the value the pedal started from and the values on the computer and pedal when those differ.

When the user saves a file in their editor, pick up the edit when they return to CNTRL or use **Reload files**. Show the file and line if the edit is invalid. Keep the last working setup available for preview or use on the pedal while they correct the file. When a file edit and a saved change both affect the same value, show the two values and let the user choose which to keep. Record accepted file edits and dialog edits in the project's Git history. Report any pending history entry if Git is unavailable, with the setup edits still saved in the project.

## How CNTRL chooses what to open

Recognize the project from its record in the current folder. A valid project here takes precedence over recently opened projects. If the project record exists but a setup or source file is missing, show the path and offer to locate it, open another setup in the same project, or cancel. If the saved selection is missing and exactly one valid setup remains, show that setup and save it as current when the user accepts. With several valid setups, ask which to open.

Use the recent list to choose which welcome dialog to show when the current folder has no project record. Keep the list local to the computer. Keep the setup selection, source files, and saved changes with the project so they travel with it. Git records project changes in the background. The project root and the current setup are visible in every dialog that can save or copy something.

## Acceptance walkthroughs

1. Start with a new user and an empty folder. Ask them to type `cntrl`, create **default**, see an example MIDI message on screen, change one setting, close CNTRL, and reopen it in that folder. They should find the edit without learning any other command.
2. Run `cntrl` from an unrelated folder with a project already saved elsewhere. Open it from the recent list. Move the project folder and repeat through **Find folder**. Check that the selected setup and edits follow the project.
3. Run `cntrl` in the project with two setups. Change one setup, switch to the other, and reopen the project. Verify that the displayed selection is correct and each setup has its own edits. Make an edit in a text editor, reload it, and verify that the preview uses it. Repeat with an invalid file and verify that correcting the reported line restores the normal workflow.
4. With a supported pedal connected, copy a setup, edit a setting on the pedal, and accept the edit on the computer. Repeat with a conflicting computer edit and then with a failed transfer. Check that the user can tell where each value was saved and what the pedal is currently using.
