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

## Bring pedal edits back

Use **Get Changes from Pedal** to review the selected setup and device
preferences. Use **Songs → Review Songs from Pedal** to include songs and
setlists. The corresponding commands are `cntrl project sync` and
`cntrl project sync --songs`. Choose which version to keep for each difference.
On the CLI, edit the choices in the printed review file and run
`cntrl project sync --apply PATH` with that file. Accepted edits go into
the current State. The original config files stay in place.
