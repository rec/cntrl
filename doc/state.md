# Pedal state

A project remembers your setups, the selected setup, songs and setlists,
instruments, and device preferences. Together these make up the **pedal
state**. Assets such as fonts and images are separate. A running arpeggiator
and the notes you are holding belong to the live performance.

## Start a project

Choose **File → New** in the desktop app. Pick a folder and a controller.
You can start empty, select existing setup files, or use **New Setup** to
create a setup with two example patches.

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
cntrl --offline project.configs.setup.Live += keys.toml
cntrl --offline instr.keys.channel = 2
cntrl project
```

Open the folder in the app. You should see **Live** selected. The Piano
patch now uses MIDI channel 2. Open `keys.toml` and you'll still see channel 1.

## Read and change settings

Run `cntrl` in the project folder to open the app. In the terminal, use a
property name to read a value or table. Add `=` and one value to write it.
Spaces around `=` are optional. Quote a value such as `"250 ms"` to keep it
together. The command prints the resulting value.

```sh
cntrl setup
cntrl setup.current
cntrl setup.current.scrolling.horizontal_duration = "250 ms"
cntrl setup.Live.scrolling.horizontal_duration
cntrl instr.keys.controllers.volume=7
cntrl instr.keys.controllers
cntrl patch.Piano.program = 7
cntrl setup.current.switch.A = Piano
```

`setup.current` prints the selected name. Assign a name to select that setup.
Use `cntrl setup.current += 1` for the next setup alphabetically and
`cntrl setup.current -= 1` for the previous one. Add a field to edit the
selected setup, or give a setup name to edit that setup without selecting it.
For a switch that cycles between two existing patches, use
`cntrl setup.current.switch.A='["Piano","Flute"]'`.

Use `--folder PATH` to choose another project. **With a pedal connected,
an assignment copies the whole State to the pedal.** CNTRL checks the
controller and saves a verified backup. If the pedal differs from the
project, review the replacements or use [project sync](#bring-pedal-edits-back)
to bring back changes first. Use `--port PORT` to choose a pedal.
With no pedal connected, CNTRL saves locally. Use `--offline` to skip USB
entirely, even with a pedal connected.

Outside a project, `setup` lists the pedal's setups and dates.
`setup.current` and device preferences then address the pedal directly.
`device.status`, `device.serial` and `device.history` always need a
pedal. Use `cntrl device.brightness --help` to see the range without one.

Names match exactly first. If you have a patch called Piano, `patch.piano`
also works unless another spelling such as PIANO makes it ambiguous.
Set `case_friendly = false` in [global.toml](global-config.md) to require
exact names. Use `cntrl 'patch."Piano.1".program'` for a literal dot.
Reserve `current` for the setup selection and leave `=` out of names.

The `patch` table combines named setup and song patches. Identical definitions
share a name. Resolve different definitions of the same name in their
sources before editing that patch. A patch edit saves the complete patch
in each layer that defines it. The original source files stay unchanged.
Instrument-local patches remain under their instrument.
Use `song.NAME.patches` or `setlist.NAME.songs` to read or assign the
ordered steps. These edits save the complete song or setlist in State.

## Add files and edit values

Assign an empty table to create a setup with default settings. Assign a
named patch list within the setup to give it sounds. This example selects
the first program on the shared `keys` instrument from `keys.toml` above.

```sh
cntrl --offline setup.Rehearsal = '{}'
cntrl --offline setup.Rehearsal.patch_lists.Keys = '{instrument = "keys", patches = [1]}'
```

Creating Rehearsal selects it. To remove it from the State, run
`cntrl --offline setup -= Rehearsal`. The original config files stay in
the project.

Assign pages and their region together when adding a page. This replaces
the default layout with Browser and MIDI Monitor in one region.

```sh
cntrl --offline setup.Rehearsal = '{pages = {Browser = {type = "browser"}, Monitor = {type = "midi-monitor"}}, regions = {main = {pages = ["Browser", "Monitor"]}}}'
```

On a controller with Doom support, use `{type = "doom"}` for a Doom page
and include its name in the region’s list of pages.

Use **File → Add Config File** or `cntrl project.configs.SECTION += FILE`. Choose where the file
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
`cntrl device.language=fr`.

To assign MIDI CC 7 to the controller name `volume` on instrument `keys`,
run `cntrl instr.keys.controllers.volume = 7`. This changes just
that mapping. Other mappings still come from the config files and saved edits.

The app and CLI save each step. An edit takes precedence over its config files.
Changing a shared definition affects all setups the next time you compile
them. Use `cntrl setup.current = Live` to return to Live.

## Moving from the previous commands

| Previous arguments after `cntrl` | New arguments |
| --- | --- |
| `project info` | `project`, `project.state_file` or `project.history` |
| `project edit instr keys.channel 2` | `instr.keys.channel=2` |
| `project select Live` | `setup.current=Live` |
| `project scroll "250 ms"` | `setup.current.scrolling.horizontal_duration="250 ms"` |
| `project switch A Piano` | `setup.current.switch.A=Piano` |
| `project add setup keys.toml --name Live` | `project.configs.setup.Live += keys.toml` |
| `setup list` | `setup` |
| `setup set` or `setup set Live` | `setup.current` or `setup.current=Live` |
| `setup create` | `project create mc6-pro` for the project, then `setup.Live = '{}'` to add a setup. |
| `setup rotate` or `setup rotate --backward` | `setup.current += 1` or `setup.current -= 1` |
| `setup del Live` | `setup -= Live` in the project. |
| `setup history Live list` | `device.history` lists whole-State revisions. |
| `global list` | `device` |
| `global set brightness 160` | `device.brightness=160` |
| `global clear brightness` | `device.brightness=inherit` |
| `global list name_and_contact` | `project.name_and_contact` for the computer or `device.name_and_contact` for the State |
| `global set name_and_contact "Sam Smith"` | `device.contact_sync="Sam Smith"` saves on the computer and updates a connected pedal. Use `inherit` to clear both. |
| `global set default_firmware stock` | `device.default_firmware=stock` or `device.default_firmware=cntrl` |
| `factory enable` or `factory disable` | `device.default_firmware=stock` or `device.default_firmware=cntrl` |
| `status` | `device.status` |

Uploading and downloading individual setups or libraries from the CLI
has been retired. Use `project copy` for the whole State and `project sync`
to review what to bring back from the pedal.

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

## Try a State in a browser

From your project folder, run `cntrl project preview`. Your browser opens a
virtual pedal with the current State, including all setups, the selected
setup, songs, setlists and device preferences. MIDI starts in simulation.
Each reload starts a fresh session. Press Ctrl-C in the terminal to stop
the preview. After editing the State, run the command again to rebuild it.

To try a different State without changing your selection, run
`cntrl project preview state/some-name.toml`. Relative paths start at the
project folder. Both web commands accept `--folder PATH`.

CNTRL includes the web emulator for each supported controller. Preview and
publish work from an installed copy of CNTRL without a compiler.

## Publish a State on CNTRL’s website

Maintainers with SSH push access to the CNTRL repository can run
`cntrl project publish` to publish the current State. To publish another
State, run `cntrl project publish state/some-name.toml`. The command pushes
to the `gh-pages` branch and prints the public URL. GitHub Pages may take
a little time to update.

The filename determines the address. For example, `some-name.toml` becomes
`https://rec.github.io/cntrl/try/some-name/`. Use an ASCII letter or digit
first, followed by letters, digits, hyphens or underscores. The site reserves
`assets`, `data`, `demos` and `font-licenses`.

**Publishing the same filename updates the same public page**, even from
a different project. The default `state/state.toml` publishes to `/try/state/`.
Check the name with `cntrl project.state_file` before publishing.

Only publish material you can share publicly. Visitors can download the
compiled State and its assets, including MIDI files and artwork. Previous
versions remain accessible. CNTRL leaves out the source archive, project
history and owner contact field. Neither web command uses the USB pedal.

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
