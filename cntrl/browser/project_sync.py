"""Review pedal edits without rewriting a project's original source files."""

from enum import StrEnum, auto
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import cast

import tomlkit
from pydantic import JsonValue

from ..file_lock import writer_lock
from ..firmware.distribution import controller_directory
from . import (
    backups,
    data_files,
    device_globals,
    device_settings,
    project,
    project_songs,
    setup_sync,
    songs,
    transport,
    zip_backup,
)
from .setup_compiler import compile_inputs
from .setup_sync_sources import assign, lookup
from .setup_sync_store import (
    Change,
    Choice,
    Review,
    Source,
    SyncError,
    Value,
    digest,
    publish,
    read_review,
    read_sync_file,
    write_record,
)
from .state import Layer


class UploadState(StrEnum):
    verified = auto()
    unchanged = auto()
    changed = auto()


def catalogue(client: transport.SetupClient) -> list[str]:
    names = []
    for entry in client.catalogue():
        if not entry.valid:
            raise SyncError(f'{entry.name}: invalid pedal setup.')
        names.append(entry.name)
    return names


def song_changes(host: songs.Library, pedal: songs.Library) -> list[Change]:
    changes = []
    for field in (
        'songs',
        'setlists',
        'patches',
        'instruments',
        'fonts',
        'tag_styles',
        'values',
        'counters',
    ):
        local, remote = (
            getattr(library, field)
            if field in ('patches', 'instruments', 'fonts')
            else {
                name: definition.model_dump(
                    mode='json', exclude_none=True, exclude_defaults=True
                )
                for name, definition in getattr(library, field).items()
            }
            if field in ('tag_styles', 'values', 'counters')
            else {
                item.name: item.model_dump(
                    mode='json', exclude_none=True, exclude_defaults=True
                )
                for item in getattr(library, field)
            }
            for library in (host, pedal)
        )
        for name in dict.fromkeys([*remote, *local]):
            before = lookup(local, [name])
            after = lookup(remote, [name])
            if field == 'instruments' and (before.present or not after.present):
                continue
            if before != after:
                changes.append(
                    Change(
                        setup='Songs',
                        scope='song',
                        path=[field, name],
                        base=Value(),
                        host=before,
                        pedal=after,
                        choice=Choice.unresolved,
                    )
                )
    return changes


def preview(folder: Path, port: Path) -> Path:
    folder = folder.resolve()
    value = project.load(folder)
    files = {project.state_file(folder), folder / project.PROJECT_FILE}
    for layer in [value.instr, value.song, value.device, *value.setup.values()]:
        files.update((folder / p).resolve() for p in layer.configs)
    sources = [Source(file=p, before=digest(p.read_bytes())) for p in sorted(files)]
    target = controller_directory(value.controller) / 'target.toml'
    inputs, overrides = project.state_inputs(folder, value, target)
    with transport.SerialConnection(port) as connection:
        client = transport.SetupClient(connection)
        check_controller(value, client)
        names = catalogue(client)
        selected = client.current() if names else ''
        if selected and selected not in names:
            raise SyncError('The selected pedal setup is missing from its catalogue.')
        data = songs.download(client)
        host = project_songs.resolve(folder, value)
        if host.songs or host.setlists:
            host = songs.decode(
                project_songs.encode(folder, host, backups.read_target(target))
            )
        changes = song_changes(host, songs.decode(data))
        for name in names:
            if name not in value.setup:
                changes.append(
                    Change(
                        scope='membership',
                        setup=name,
                        path=['setup', name],
                        base=Value(),
                        host=Value(),
                        pedal=Value(present=True, value=name),
                        choice=Choice.unresolved,
                        note='Choose pedal to import the setup into the project.',
                    )
                )
        if selected and selected != value.current:
            changes.append(
                Change(
                    scope='selection',
                    setup='State',
                    path=['current'],
                    base=Value(),
                    host=Value(present=bool(value.current), value=value.current),
                    pedal=Value(present=True, value=selected),
                    choice=Choice.unresolved,
                )
            )
        context = setup_sync.ProjectReview(
            root=project.sync_root(folder),
            names=names,
            current=selected,
            sources=sources,
            preferences=tomlkit.dumps(project.device_document(folder, value)).encode(),
            changes=changes,
            song_snapshot=digest(data),
        )
        return setup_sync.preview(inputs, client, overrides=overrides, project=context)


def apply(folder: Path, report: Path, port: Path, choices: list[Choice]) -> list[Path]:
    folder = folder.resolve()
    original = read_review(report)
    if original.root != project.sync_root(folder) or project.state_file(folder) not in {
        s.file for s in original.sources
    }:
        raise SyncError('This review belongs to a different project.')
    review = original.model_copy(
        update={
            'changes': [
                change.model_copy(update={'choice': choice})
                for change, choice in zip(original.changes, choices, strict=True)
            ]
        }
    )
    with (
        writer_lock(folder / '.cntrl', operation='save pedal changes'),
        writer_lock(review.root, operation='setup sync operation'),
    ):
        setup_sync.validate_review(report, review)
        value = project.load(folder)
        from . import cli

        names = [
            c.setup
            for c in review.changes
            if c.scope == 'membership' and c.choice == Choice.pedal
        ]
        files: dict[Path, bytes] = {}
        song_files: dict[Path, bytes] = {}
        with transport.SerialConnection(port) as connection:
            client = transport.SetupClient(connection)
            check_pedal(value, review, report, client)
            if any(
                c.scope == 'song' and c.choice == Choice.pedal and c.pedal.present
                for c in review.changes
            ):
                data = songs.download(client)
                if digest(data) != review.song_snapshot:
                    raise SyncError(
                        'Songs changed on the pedal. Get pedal changes again.'
                    )
                song_files = recovered_song_files(folder, client, data)
            if names:
                downloads: dict[str, bytes] = {}
                files = cli.collect_setup_files(client, names, downloads)
                if any(
                    digest(data) != review.pedal.get(n) for n, data in downloads.items()
                ):
                    raise SyncError(
                        'Pedal setups changed during import. Get pedal changes again.'
                    )
        candidates = project_documents(
            folder, value, review, imports=names, files=files, song_files=song_files
        )
        for path in song_files:
            path.parent.mkdir(parents=True, exist_ok=True)
        publish(report, review, candidates)
        write_record(report, review.model_dump(mode='json', exclude_none=True))
    return [
        path.relative_to(folder) if path.is_relative_to(folder) else path
        for path in candidates
    ]


def recovered_song_files(
    folder: Path, client: transport.SetupClient, data: bytes
) -> dict[Path, bytes]:
    root = folder / project_songs.LIBRARY_FILE.parent
    files = songs.recovered_files(client, data, songs.decode(data))
    result: dict[Path, bytes] = {}
    for path, content in files.items():
        destination = root / path
        if not destination.resolve().is_relative_to(root) or destination.is_symlink():
            raise SyncError(f'{path}: invalid recovered song asset path.')
        if destination.exists() and destination.read_bytes() != content:
            raise SyncError(f'{destination}: conflicts with a recovered song asset.')
        result[destination] = content
    return result


def compiled_state(
    folder: Path, value: project.Project, target: Path
) -> dict[str, bytes]:
    inputs, overrides = project.state_inputs(folder, value, target)
    if not inputs.document:
        return {}
    return compile_inputs(inputs, overrides=overrides).setups


def project_documents(
    folder: Path,
    value: project.Project,
    review: Review,
    *,
    imports: list[str] | None = None,
    files: dict[Path, bytes] | None = None,
    song_files: dict[Path, bytes] | None = None,
) -> dict[Path, bytes]:
    target = controller_directory(value.controller) / 'target.toml'
    host = compiled_state(folder, value, target)
    if {n: digest(data) for n, data in host.items()} != review.host:
        raise SyncError('The computer setups changed. Get pedal changes again.')
    candidate = value
    selected = value.current
    groups: dict[str, list[Change]] = {}
    shared: dict[tuple[str | int, ...], Value] = {}
    for edit in review.changes:
        if edit.choice != Choice.pedal:
            continue
        if edit.scope == 'selection':
            selected = str(edit.pedal.value)
        if edit.scope != 'setup':
            continue
        if edit.path[:1] == ['instruments']:
            if shared.setdefault(tuple(edit.path), edit.pedal) != edit.pedal:
                raise SyncError(
                    f'Conflicting pedal edits for {edit.path}. Choose one shared value.'
                )
        groups.setdefault(edit.setup, []).append(edit)
    for name, edits in groups.items():
        if name not in value.setup:
            raise SyncError(f'Add {name} to the State before editing it.')
        candidate = apply_setup(folder, candidate, name, edits, target)
    if not imports:
        result = reviewed_state(folder, candidate, review, selected, target, song_files)
        return (song_files or {}) | {project.state_file(folder): result.encode(folder)}
    from . import cli

    assert files
    if not selected and not value.setup:
        selected = imports[0]
    with TemporaryDirectory(dir=folder / '.cntrl') as temporary:
        staging = Path(temporary)
        cli.publish_download(files, staging, quiet=True)
        relative = Path('setup/recovered') / staging.name
        destination = folder / relative
        if destination.exists() or not destination.resolve().is_relative_to(folder):
            raise SyncError(f'Cannot import setups into {destination}.')
        for name in imports:
            project.check_setup_name(name)
        staged = {n: Layer(configs=[staging / f'{n}.toml']) for n in imports}
        candidate = candidate.model_copy(update={'setup': candidate.setup | staged})
        updated = reviewed_state(
            folder, candidate, review, selected, target, song_files
        )
        layers = {n: Layer(configs=[relative / f'{n}.toml']) for n in imports}
        final = updated.model_copy(update={'setup': updated.setup | layers})
        documents = {destination / path: data for path, data in files.items()}
        for path in documents:
            path.parent.mkdir(parents=True, exist_ok=True)
        documents[project.state_file(folder)] = final.encode(folder)
        return (song_files or {}) | documents


def reviewed_state(
    folder: Path,
    value: project.Project,
    review: Review,
    selected: str,
    target: Path,
    song_files: dict[Path, bytes] | None = None,
) -> project.Project:
    if selected and selected not in value.setup:
        raise SyncError(
            f'Import {selected} before selecting it, or keep the computer selection.'
        )
    candidate = value.model_copy(update={'current': selected})
    compiled_state(folder, candidate, target)
    device = value.device
    song = value.song
    added_instruments: dict[str, JsonValue] = {}
    for edit in review.changes:
        if edit.choice != Choice.pedal or edit.scope not in ('song', 'device-global'):
            continue
        if edit.scope == 'song' and edit.path[0] == 'instruments':
            added_instruments[str(edit.path[1])] = cast(JsonValue, edit.pedal.value)
            continue
        if edit.scope == 'song' and edit.path[0] == 'patches':
            link = f'sounds.{edit.path[1]}'
            if link in song.edits:
                song = song.edit({}, [link])
        field = '.'.join(map(str, edit.path))
        layer = device if edit.scope == 'device-global' else song
        updated_layer = layer.edit(
            {field: cast(JsonValue, edit.pedal.value)} if edit.pedal.present else {},
            [] if edit.pedal.present else [field],
        )
        if edit.scope == 'device-global':
            device = updated_layer
        else:
            song = updated_layer
    candidate = candidate.model_copy(update={'device': device, 'song': song})
    if added_instruments:
        candidate = candidate.model_copy(
            update={'instr': candidate.instr.edit(added_instruments, [])}
        )
        compiled_state(folder, candidate, target)
    if song.edits or song.configs:
        project_songs.encode(
            folder,
            project_songs.resolve(folder, candidate),
            backups.read_target(target),
            trace=data_files.Trace(files=dict(song_files)) if song_files else None,
        )
    project.device_document(folder, candidate)
    return project.Project.model_validate(candidate.model_dump())


def apply_setup(
    folder: Path, value: project.Project, name: str, edits: list[Change], target: Path
) -> project.Project:
    selected = value.model_copy(update={'current': name})
    setup = selected.selected()
    inputs, overrides = project.source_inputs(folder, selected, target)
    expected = setup_sync.canonical(
        compile_inputs(inputs, overrides=overrides).setups[name]
    )
    settings = project.current_settings(folder, selected).model_dump(
        mode='json', exclude_unset=True
    )
    changes = dict(setup.edits)
    removed = set(setup.removed)
    reviewed = []
    for edit in edits:
        if not edit.path or not all(isinstance(part, str) for part in edit.path[:2]):
            raise SyncError(f'Edit {edit.path} requires placement in a setup source.')
        inherit = edit.setting_override == 'inherit'
        assign(settings, edit.path, Value() if inherit else edit.pedal)
        if not inherit:
            assign(expected, edit.path, edit.pedal)
        if edit.path[0] == 'instruments' and len(edit.path) == 3:
            key = '.'.join(map(str, edit.path[1:]))
            instrument = value.instr.edit(
                {key: cast(JsonValue, edit.pedal.value)} if edit.pedal.present else {},
                [] if edit.pedal.present else [key],
            )
            value = value.model_copy(update={'instr': instrument})
            continue
        section = edit.path[:2]
        field = '.'.join(str(part) for part in section)
        for key in list(changes):
            if len(section) == 1 and key.startswith(f'{field}.'):
                del changes[key]
        if len(section) == 1:
            removed = {key for key in removed if not key.startswith(f'{field}.')}
        updated = lookup(settings, section)
        if updated.present:
            changes[field] = cast(JsonValue, updated.value)
            removed.discard(field)
        else:
            changes.pop(field, None)
            removed.add(field)
        reviewed.append(edit)
    candidate = project.with_changes(
        folder, value, name, changes, removed=sorted(removed)
    )
    inputs, overrides = project.source_inputs(
        folder, candidate.model_copy(update={'current': name}), target
    )
    compiled = compile_inputs(inputs, overrides=overrides).setups[name]
    actual = setup_sync.canonical(compiled)
    mask = device_settings.override_mask(compiled)
    for edit in reviewed:
        if edit.setting_field is None:
            continue
        if bool(mask & (1 << edit.setting_field)) != (edit.setting_override == 'set'):
            raise SyncError('The computer could not reproduce setting inheritance.')
        if edit.setting_override == 'inherit':
            assign(expected, edit.path, lookup(actual, edit.path))
    if actual != expected:
        raise SyncError('The computer could not reproduce the selected pedal edits.')
    return candidate


def check_controller(value: project.Project, client: transport.SetupClient) -> str:
    status = client.request('CNTRL STATUS')
    live = zip_backup.controller(status)
    if live != value.controller:
        raise SyncError(f'This project is for {value.controller}. The pedal is {live}.')
    return status


def check_pedal(
    value: project.Project,
    review: Review,
    report: Path,
    client: transport.SetupClient,
) -> None:
    check_controller(value, client)
    names = catalogue(client)
    if set(names) != set(review.pedal):
        raise SyncError('The pedal setup catalogue changed. Get pedal changes again.')
    if (client.current() if names else '') != review.pedal_current:
        raise SyncError('The selected pedal setup changed. Get pedal changes again.')
    for name, checksum in review.pedal.items():
        if digest(client.download(name)) != checksum:
            raise SyncError(
                f'{name} has changed on the pedal. Get pedal changes again.'
            )
    if (
        review.song_snapshot is not None
        and digest(songs.download(client)) != review.song_snapshot
    ):
        raise SyncError('Songs changed on the pedal. Get pedal changes again.')
    if review.global_snapshot is not None:
        captured = device_globals.capture(client)
        if captured is None or device_globals.dump(captured) != read_sync_file(
            report.parent / 'device-globals.toml'
        ):
            raise SyncError('The pedal preferences changed. Get pedal changes again.')
