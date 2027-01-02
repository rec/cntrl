# CNTRL command reference

Run `cntrl` on its own to open the desktop app. In the terminal, use
`cntrl --help` to list commands or add `--help` after a command or property,
as in `cntrl project preview --help` or `cntrl device.brightness --help`.
For more detail about errors, put `--verbose` immediately after `cntrl`.

In the tables, replace uppercase words with your own names, files or values.
Brackets mark optional arguments. An ellipsis means you can give more than
one. `TARGET` is a controller description file such as `target.toml`.
Commands that accept `--port PORT` can usually find the pedal over USB.
If several are connected, choose one at the prompt or give its port.

## Projects

A [project](state.md) keeps your setups, instruments, songs, setlists and
device preferences together in a **State**. Run project commands in the
project folder or add `--folder DIR`.

| Command | What it does |
| --- | --- |
| `cntrl project` | Show the project, controller, current State file, selected setup and config files. |
| `cntrl project create CONTROLLER` | Create an empty project for a controller such as `mc6-pro`. |
| `cntrl project preview [STATE]` | Open the virtual pedal in your browser. Press Ctrl-C to stop the local server. |
| `cntrl project publish [STATE]` | Publish to CNTRL’s GitHub Pages site. The same State filename updates the same public URL. |
| `cntrl project copy` | Back up the pedal and replace its whole State after confirmation. This removes setups absent from the project. |
| `cntrl project sync` | Compare the project with the pedal and write a review file. |
| `cntrl project sync --apply REVIEW` | Apply the reviewed pedal changes to the project. |
| `cntrl project sync --recover PENDING` | Recover local files after an interrupted apply using the reported journal. |
| `cntrl project save-changes FILE` | Move the selected setup’s edits into a new TOML file. Use `--existing` to update one of its existing source files. |

Preview and publish use the current State unless you give a State file.
For example, `cntrl project preview state/vl70.toml` leaves the project’s
selection alone. See [publishing a State](state.md#publish-a-state-on-cntrls-website)
for access requirements and what becomes public.

## Read and edit properties

Use `cntrl PATH` to read a property and `cntrl PATH = VALUE` to change it.
For example, `cntrl instr.keys.channel` shows the channel for `keys`.
Run `cntrl --offline instr.keys.channel = 2` to change it locally.

**With a pedal connected, editing the project can copy the entire State
to the pedal.** Use `--offline` to keep edits on the computer. Outside a
project, `setup`, `setup.current` and device preferences address the pedal
directly.

| Command | What it does |
| --- | --- |
| `cntrl project.state_file` | Show the path to the current State file. |
| `cntrl project.history` | List local project revisions. |
| `cntrl project.configs` | Show which files supply each part of the State. |
| `cntrl project.configs.setup.NAME += FILE` | Add a file to a new or existing setup and select it. |
| `cntrl project.configs.instr += FILE` | Add shared instrument definitions. |
| `cntrl project.configs.song += FILE` | Add songs, setlists and their patch definitions. |
| `cntrl project.configs.device += FILE` | Add a device preferences file. |
| `cntrl setup` | List setups in the project or on the pedal. |
| `cntrl setup.current` | Show the selected setup. Use `cntrl setup.current=NAME` to select another. |
| `cntrl setup.current += 1` | Select the next setup. Use `-= 1` for the previous one. |
| `cntrl setup.NAME = '{...}'` | Add or edit a setup with a TOML table. Use `'{}'` to create one with defaults. |
| `cntrl setup -= NAME` | Remove a setup from the State. |
| `cntrl setup.NAME` | Show a setup’s effective settings. Append a field to read or edit it, or use `current` in place of the name. |
| `cntrl setup.current.switch.BUTTON` | Read or assign a switch’s patch or list of patches. |
| `cntrl setup.current.values.saved.initial = 85` | Change the starting number for a [named value](values.md). Read all definitions with `cntrl setup.current.values`. |
| `cntrl setup.NAME.patch_lists.LIST = '[...]'` | Define a named patch list. A selector such as `'{instrument = "keys"}'` builds a list from an instrument. |
| `cntrl setup.NAME = '{pages = {...}, regions = {...}}'` | Define pages and their placement in one edit. Use individual `pages.PAGE` or `regions.REGION` fields for changes that leave the layout valid. |
| `cntrl instr` | Show shared instruments. Use `instr.NAME.FIELD` to read or edit one setting. |
| `cntrl instr.NAME = '{output = "din", channel = 1}'` | Define a shared instrument. Use `cntrl instr -= NAME` to remove it. |
| `cntrl patch` | Show named setup and song patches. Use `patch.NAME.FIELD` to change a shared patch. |
| `cntrl patch.NAME = '{instrument = "keys", program = 1}'` | Define a named patch. Use `cntrl patch -= NAME` to remove it. |
| `cntrl song` | Show songs. Use `song.NAME.patches` to read or change the ordered steps. |
| `cntrl song.NAME = '{patches = [...]}'` | Define a song. Use `cntrl song -= NAME` to remove it. |
| `cntrl setlist` | Show setlists. Use `setlist.NAME.songs` to read or change the song order. |
| `cntrl setlist.NAME = '{songs = [...]}'` | Define a setlist. Use `cntrl setlist -= NAME` to remove it. |
| `cntrl device` | Show device preferences. Use `device.FIELD=inherit` to clear an override. |
| `cntrl project.name_and_contact` | Show the owner contact saved on this computer. |
| `cntrl device.name_and_contact` | Read or edit the owner contact in the State or on the pedal. |
| `cntrl device.contact_sync=TEXT` | Save the contact on this computer and update the connected pedal. Use `inherit` to clear it. |

## State revision history

Use **State history** in Settings on the pedal or `cntrl device.history`
on the connected computer to list the same [State revisions](setup-revision-history.md).
Restore, delete and clear ask for confirmation. Use `--yes` to confirm in a script.

| Command | What it does |
| --- | --- |
| `cntrl history save` | Save a revision of the pedal’s State. Add `--label TEXT` to name it. |
| `cntrl history download --revision N --output FILE.zip` | Download a State revision as a ZIP snapshot. |
| `cntrl history compare --revision N` | Compare the current State on the pedal with a saved revision. |
| `cntrl history restore --revision N` | Save the current State as a revision, then activate the selected revision. |
| `cntrl history delete --revision N` | Delete one saved State revision. |
| `cntrl history clear` | Delete all saved State revisions. |

## Backups and recovery

A [ZIP restore](backup.md) replaces the setup and song collections. A
[directory restore](recovery.md) keeps unrelated setups.

| Command | What it does |
| --- | --- |
| `cntrl backup [FILE]` | Create a ZIP backup. Add `--copy` to include original sources stored on the pedal. |
| `cntrl backup --restore [FILE]` | Restore a ZIP backup. Add `--set-starts` to restore the saved startup count too. |
| `cntrl backup --directory DIR` | Save the pedal’s State, State history and assets to a new directory. |
| `cntrl backup restore DIR --target TARGET` | Restore a directory backup, replacing setups with matching names. |
| `cntrl backup verify DIR --target TARGET` | Compare the pedal with a directory backup without changing it. |
| `cntrl backup convert DIR --destination NEWDIR --target TARGET` | Convert a backup offline, leaving the original intact. |
| `cntrl backup recover --root N` | Select a retained storage root compatible with the firmware after a failed update. |
| `cntrl global restore FILE` | Restore a saved snapshot of pedal preferences. |

## Pedal status and firmware

| Command | What it does |
| --- | --- |
| `cntrl version` | Show local versions and check connected pedals for State transfer compatibility. Use `--local` to skip USB. |
| `cntrl device.status` | Read the pedal’s status report. Append `.FIELD` to read one value. |
| `cntrl device.serial` | Show the selected pedal’s USB serial number. |
| `cntrl status --reset-starts` | Reset the startup counter to 1 and report status. |
| `cntrl status disk-speed` | Measure USB throughput by writing, reading, verifying and removing a scratch file. |
| `cntrl language install TAG` | Install a [language pack](languages.md) and English on the pedal. Select a language with `cntrl device.language=TAG`. |
| `cntrl flash --controller CONTROLLER` | [Install or update CNTRL firmware](firmware.md). Use `--prepare-only` to prepare an image without accessing the pedal. |
| `cntrl factory info` | Check whether CNTRL is installed and which firmware starts by default. |
| `cntrl device.default_firmware` | Check the boot choice. Assign `stock` or `cntrl` to change it. |
| `cntrl factory archive [FILE]` | Create and verify a ZIP backup, then erase CNTRL data and reinstall the [original firmware](factory.md). |
| `cntrl factory reset` | Erase CNTRL data and reinstall the original firmware **without a backup**. |

## Emulation, compilation and development

| Command | What it does |
| --- | --- |
| `cntrl emulate [FILE]` | [Run the desktop emulator](emulator.md) with a setup or project file. Omit the file to mirror a connected pedal. |
| `cntrl compile FILE... --target TARGET --output FILE` | Write a compiled setup bundle and its assets. Also sync saved owner contact details if a pedal is connected. |
| `cntrl font-book TEXT` | Render text in every bundled font. Write `font-book.html` in a terminal or send HTML to standard output when redirected. |
| `cntrl font-coverage` | Write a Markdown report on font character coverage. |
| `cntrl language build` | Build language packs and generate the firmware message header and source. |
| `cntrl build --target-dir DIR --output DIR` | Build firmware and a controller target description from source. |
| `cntrl import --target-dir DIR -- ARGS` | Run the controller’s importer with the arguments after `--`. |
| `cntrl qualify --target-dir DIR -- ARGS` | Run the controller’s qualification tools with the arguments after `--`. |
