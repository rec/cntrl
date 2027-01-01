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
| `cntrl setup.NAME` | Show a setup’s effective settings. Append a field to read or edit it, or use `current` in place of the name. |
| `cntrl setup.current.switch.BUTTON` | Read or assign a switch’s patch or list of patches. |
| `cntrl instr` | Show shared instruments. Use `instr.NAME.FIELD` to read or edit one setting. |
| `cntrl patch` | Show named setup and song patches. Use `patch.NAME.FIELD` to change a shared patch. |
| `cntrl song` | Show songs. Use `song.NAME.patches` to read or change the ordered steps. |
| `cntrl setlist` | Show setlists. Use `setlist.NAME.songs` to read or change the song order. |
| `cntrl device` | Show device preferences. Use `device.FIELD=inherit` to clear an override. |
| `cntrl project.name_and_contact` | Show the owner contact saved on this computer. |
| `cntrl device.name_and_contact` | Read or edit the owner contact in the State or on the pedal. |
| `cntrl device.contact_sync=TEXT` | Save the contact on this computer and update the connected pedal. Use `inherit` to clear it. |

## Setups

See [copying a setup](setup-sync.md) and [bringing pedal edits back](sync.md).

| Command | What it does |
| --- | --- |
| `cntrl setup create` | Answer prompts to create a setup and commented instrument files. |
| `cntrl setup add-patch-list FILE` | Add a patch list built from an instrument’s named programs. |
| `cntrl setup copy FILE...` | Compile and upload setups and assets. CNTRL detects the target. Use `--target FILE` to override it for standalone setups and `--overwrite` to replace existing setups. |
| `cntrl setup download [NAME...]` | Download editable setups and their files. Omit names for all setups. Use `-o DIR` to choose the destination. |
| `cntrl setup rotate` | Select the next setup alphabetically on the pedal. Use `--backward` to go the other way. |
| `cntrl setup del NAME...` | Delete the named setups from the pedal after confirmation. |
| `cntrl setup sync FILE... --target TARGET` | Compare saved pedal edits with source files and write a review. |
| `cntrl setup sync --apply REVIEW` | Apply reviewed changes to the source files. |
| `cntrl setup sync --recover PENDING` | Restore the original files after an interrupted apply. |
| `cntrl setup add-doom NAME --target TARGET --region REGION --before PAGE --backup FILE` | Back up the compiled setup and insert the Doom page on a supported pedal. |

### Setup revision history

Use `cntrl device.history.NAME` to find revision numbers on the pedal.
For help with [history actions](setup-revision-history.md), include the setup
name, as in `cntrl setup history Live --help`.

| Command | What it does |
| --- | --- |
| `cntrl setup history NAME save` | Save a revision of the setup. Add `--label TEXT` to name it. |
| `cntrl setup history NAME download --revision N --output FILE` | Save a compiled revision to a new file. |
| `cntrl setup history NAME compare --revision N` | Compare the current setup on the pedal with a saved revision. |
| `cntrl setup history NAME restore --revision N` | Replace the setup on the pedal with that revision. |
| `cntrl setup history NAME delete --revision N` | Delete one saved revision. |
| `cntrl setup history NAME clear` | Delete all saved revisions of this setup. |

## Songs and setlists

Use [song files](songs.md) to work with a library separately from the whole State.

| Command | What it does |
| --- | --- |
| `cntrl songs new FILE [--scenes NAME...]` | Create a song in the given scene order. Repeated scenes share one definition. |
| `cntrl songs copy FILE` | Upload a song library and its assets. Supply `--target TARGET` for standalone song patches. Use `--overwrite` to replace an existing library. |
| `cntrl songs download DIR` | Download the pedal’s song library and associated files. |

## Backups and recovery

A [ZIP restore](backup.md) replaces the setup and song collections. A
[directory restore](recovery.md) keeps unrelated setups.

| Command | What it does |
| --- | --- |
| `cntrl backup [FILE]` | Create a ZIP backup. Add `--copy` to include original sources stored on the pedal. |
| `cntrl backup --restore [FILE]` | Restore a ZIP backup. Add `--set-starts` to restore the saved startup count too. |
| `cntrl setup backup DIR` | Save setups, revisions, assets, songs and the current selection to a new directory. |
| `cntrl setup restore DIR --target TARGET` | Restore a directory backup, replacing setups with matching names. |
| `cntrl setup verify DIR --target TARGET` | Compare the pedal with a directory backup without changing it. |
| `cntrl setup convert DIR --destination NEWDIR --target TARGET` | Convert a backup offline, leaving the original intact. |
| `cntrl setup recover --root N` | Select a retained storage root compatible with the firmware after a failed update. |
| `cntrl global restore FILE` | Restore a saved snapshot of pedal preferences. |

## Pedal status and firmware

| Command | What it does |
| --- | --- |
| `cntrl version` | Show local versions and check connected pedals for State transfer compatibility. Use `--local` to skip USB. |
| `cntrl device.status` | Read the pedal’s status report. Append `.FIELD` to read one value. |
| `cntrl device.serial` | Show the selected pedal’s USB serial number. |
| `cntrl device.history.NAME` | List the saved revisions of a setup on the pedal. |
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
