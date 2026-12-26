# Pedal state

A project remembers your setups, the selected setup, songs and setlists,
instruments, and device preferences. Together these make up the **pedal
state**. Assets such as fonts and images are separate. A running arpeggiator
and the notes you are holding belong to the live performance.

## Start a project

Choose **File → New** in the desktop app. Pick a folder and a controller.
You can start empty, select existing setup files, or use **New Setup** to
create a setup with two example sounds.

To try this from the command line, put a file called `keys.toml` in a new
folder. Give it these contents.

```toml
[instruments.keys]
output = "din"
channel = 1

[patches.Piano]
instrument = "keys"
program = 1

[patch_lists]
Live = ["Piano"]
```

Run these commands in that folder for an MC6 Pro.

```sh
cntrl project create mc6-pro
cntrl project add setup keys.toml --name Live
cntrl project edit instr keys.channel 2
cntrl project info
```

Open the folder in the app. You should see **Live** selected. The Piano
patch now uses MIDI channel 2. Open `keys.toml` and you'll still see channel 1.

## Add files and edit values

Use **File → Add Config File** or `cntrl project add`. Choose where the file
belongs.

| Section | Contents |
| --- | --- |
| `setup` | A setup or part of one. Choose a new or existing setup name. |
| `instr` | Shared `[instruments.keys]` tables, including bank maps and controllers. |
| `song` | Songs, setlists and their patch definitions from the project’s `song/` directory or another file. |
| `device` | A device preferences file in the same format as `device-globals.toml`. |

You can keep instrument tables in existing setup and song files. All setups
share the same instruments. Separate files can supply different parts of an
instrument. If two files give the same field different values, CNTRL reports
both files. Resolve the difference before adding the second file. Each
compiled setup carries the instrument definitions it needs on the pedal.

Use **File → Edit State** to enter a field and a TOML value. For example,
choose `instr`, enter `keys.channel` and give it the value `2`. For a string,
include the TOML quotes. The equivalent command for a language preference is
`cntrl project edit device language '"fr"'`.

To assign MIDI CC 7 to the controller name `volume` on instrument `keys`,
run `cntrl project edit instr keys.controllers.volume 7`. This changes just
that mapping. Other mappings still come from the config files and saved edits.

The app and CLI save each step. An edit takes precedence over its config files.
Changing a shared definition affects all setups the next time you compile
them. Use `cntrl project select Live` to return to Live.

## Where the edits go

`cntrl-project.toml` identifies the project and controller. The current State
file starts empty at `state/state.toml`. After the example above it contains
only the selection, config paths and edit.

```toml
current = "Live"

[setup.Live]
configs = ["keys.toml"]

[instr.edits]
"keys.channel" = 2
```

To switch to another State, put its path on one line in `state/file.txt`.
Both the pointer and config paths can be absolute or relative to the project
folder. Reopen the project. If the chosen file is missing, CNTRL reports it.
Remove the pointer to use the default again. Keep the State file inside the
project for local Git history.

Earlier project manifests that contain setups cannot be opened in this
format. Keep the old project and add its original config files to a new one.
Edits stored only in the old manifest need to be reapplied.

## Copy the whole State to the pedal

Save any edits on the pedal and connect it by USB. Choose **Copy to Pedal**
or run `cntrl project copy` in the project folder. CNTRL copies all the
setups with their shared instruments, selects the current setup, and replaces
the songs, setlists and device preferences.

**An empty State clears the pedal’s setups, songs and preferences.** A setup
found only on the pedal will be removed. To keep it, use **Get Changes from
Pedal** first and import it. If CNTRL finds unreviewed changes to a setup
you’re replacing, [review those changes](#bring-pedal-edits-back) before
trying the copy again.

Read the list of replacements and removals. Choose **Yes** in the app or
type `COPY` in the terminal to proceed. CNTRL saves and checks a
[ZIP backup](backup.md#return-to-a-saved-version) under
`.cntrl/setup-sync/` in the project before writing to the pedal. It keeps
setup history and language packs. It copies required assets and leaves
unrelated assets in place.

Wait for the verification message and the path to the backup. If USB
disconnects, reconnect the same pedal and choose **Pedal → Check Interrupted
Copy** or run `cntrl project copy` again. If a copy was interrupted during
activation, CNTRL checks which State is active before allowing another
copy. If the previous State is still active, repeat the copy.

## Bring pedal edits back

Choose **Get Changes from Pedal** or run `cntrl project sync` in the
project folder. One review covers every setup, the selected setup, shared
instruments, songs, setlists and device preferences. You can start with an
empty project.

Choose which version to keep for each difference. Accepting an instrument
edit from one setup changes that instrument in every setup. If two setups
offer different values for the same instrument field, accept at most one.

You can import setups found only on the pedal. To use the pedal’s selection,
include that setup in the import if it isn't already in the project. Setups
found only on the computer stay in the project.

In the app, choose **Apply**. On the CLI, open the printed review file,
set each unresolved `choice` to `"host"` or `"pedal"`, then run
`cntrl project sync --apply PATH` with that file. Keep the pedal connected
so CNTRL can check that the reviewed values are still current.

Accepted edits go into the current State. Imported setups get new config
files under `setup/recovered/`. Sync leaves your original config files
and the pedal unchanged.
