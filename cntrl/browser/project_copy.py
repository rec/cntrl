"""Copy a reviewed project State into a fresh pedal deployment."""

from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import BadZipFile

import tomlkit
from pydantic import BaseModel

from ..file_lock import writer_lock
from ..firmware.distribution import controller_directory
from . import (
    backups,
    binary_format,
    compatibility,
    data_files,
    device_globals,
    device_settings,
    global_overlay,
    history,
    midi_assets,
    project,
    project_songs,
    project_sync,
    setup_compiler,
    setup_sync,
    songs,
    source_archive,
    storage_info,
    transport,
    zip_backup,
)
from .setup_sync_store import (
    SyncError,
    Value,
    advance,
    baseline,
    check_pending,
    digest,
    sync_files,
    write_record,
)


class Image(BaseModel, frozen=True):
    setups: dict[str, bytes]
    selected: str
    library: bytes
    preferences: global_overlay.Overlay

    @classmethod
    def read(cls, client: transport.SetupClient) -> 'Image':
        return cls(
            setups={n: client.download(n) for n in project_sync.catalogue(client)},
            selected=client.current(),
            library=songs.download(client),
            preferences=client.global_settings(),
        )

    @classmethod
    def from_snapshot(cls, folder: Path) -> 'Image':
        return cls(
            setups=backups.read_setup_binaries(folder),
            selected=(folder / 'selected.txt').read_text(),
            preferences=device_globals.load(
                (folder / 'device-globals.toml').read_bytes()
            ),
            library=(folder / 'songs.bin').read_bytes(),
        )

    def checksum(self) -> str:
        items = [
            digest(self.library),
            digest(device_globals.dump(self.preferences)),
            digest(self.selected.encode()),
        ]
        for name, data in sorted(self.setups.items()):
            items.extend([digest(name.encode()), digest(data)])
        return digest(''.join(items).encode())

    def record(self, root: Path, folder: Path) -> None:
        for name, data in self.setups.items():
            setup_sync.save_setup(folder, name, data)
        (folder / 'device-globals.toml').write_bytes(
            device_globals.dump(self.preferences)
        )
        advance(root, folder, list(self.setups), exact=True)


class PendingCopy(BaseModel, frozen=True):
    controller: str
    backup: Path
    before: str
    after: str

    def check(self, client: transport.SetupClient) -> project_sync.UploadState:
        root = self.backup.parent.parent
        with writer_lock(root, operation='verify State copy'):
            if zip_backup.controller(client.request('CNTRL STATUS')) != self.controller:
                raise SyncError('This is a different pedal model.')
            pending = root / 'copy-pending.toml'
            if (
                not pending.exists()
                or PendingCopy.model_validate(
                    tomlkit.parse(pending.read_text()).unwrap()
                )
                != self
            ):
                return project_sync.UploadState.changed
            return self.finish(client)

    def finish(self, client: transport.SetupClient) -> project_sync.UploadState:
        if not client.recover_deployment():
            raise SyncError(f'Pedal recovery required. Backup at {self.backup}')
        current = Image.read(client)
        checksum = current.checksum()
        if checksum == self.after:
            current.record(self.backup.parent.parent, self.backup.parent)
            state = project_sync.UploadState.verified
        elif checksum == self.before:
            state = project_sync.UploadState.unchanged
        else:
            state = project_sync.UploadState.changed
        (self.backup.parent.parent / 'copy-pending.toml').unlink(missing_ok=True)
        return state


class Prepared(BaseModel, frozen=True):
    inputs: data_files.Sources
    trace: data_files.Trace
    image: Image
    bundle: bytes
    fonts: dict[int, bytes]
    movies: dict[int, bytes]
    midi: dict[str, bytes]
    archive: bytes


def prepare(
    folder: Path, value: project.Project, target: Path, *, include_sources: bool = True
) -> Prepared:
    inputs, overrides = project.state_inputs(folder, value, target)
    trace = data_files.Trace()
    fonts: dict[int, bytes] = {}
    movies: dict[int, bytes] = {}
    archive = payload = b''
    bundle = None
    setups: dict[str, bytes] = {}
    documents: dict[str, object] = {}
    if inputs.document:
        loaded = setup_compiler.load_inputs(inputs, trace, overrides)
        documents = loaded.sources
        assets: dict[str, dict[int, bytes]] = {}
        bundle = setup_compiler.compile_loaded(loaded, trace, assets, movies)
        for group in assets.values():
            fonts.update(group)
        setups = bundle.setups
    library = project_songs.resolve(folder, value)
    path = folder / project_songs.LIBRARY_FILE
    song_trace = data_files.Trace()
    song_trace.files[path] = tomlkit.dumps(
        library.model_dump(mode='json', exclude_none=True, exclude_unset=True)
    ).encode()
    data = songs.encode(
        library,
        backups.read_target(target),
        documents,
        fonts,
        authoring=data_files.DataFile(name='Songs', paths=[path]),
        trace=song_trace,
        movie_assets=movies,
    )
    data = songs.reindex(data, sorted(setups, key=str.lower))
    sources = trace.files | song_trace.files
    for p in value.song.configs:
        sources[folder / p] = (folder / p).read_bytes()
    midi = midi_assets.collect(
        setups | {f'@{i}': d for i, d in enumerate(songs.captured_setups(data))},
        sources,
    )
    if bundle is not None and include_sources:
        for path, content in sources.items():
            if path.name in midi:
                trace.files[path] = content
        archive = source_archive.create(inputs, trace, bundle.setups)
        setups = {
            n: source_archive.attach(d, archive) for n, d in bundle.setups.items()
        }
    if bundle is not None:
        payload = bundle.model_copy(update={'setups': setups}).pack()
    image = Image(
        setups=setups,
        selected=value.current,
        library=data,
        preferences=device_globals.load(
            tomlkit.dumps(project.device_document(folder, value)).encode()
        ),
    )
    return Prepared(
        inputs=inputs,
        trace=trace,
        image=image,
        bundle=payload,
        fonts=fonts,
        movies=movies,
        midi=midi,
        archive=archive,
    )


def removals(label: str, previous: Value, updated: Value) -> list[str]:
    result = []
    for change in setup_sync.merge_changes(label, previous, previous, updated):
        field = ' / '.join([label, *map(str, change.path)])
        if not change.pedal.present:
            result.append(field)
        elif isinstance(change.host.value, list) and isinstance(
            change.pedal.value, list
        ):
            old = len(change.host.value)
            new = len(change.pedal.value)
            if old > new:
                result.append(f'{field} ({old} to {new})')
    return result


def confirmation(
    before: Image, after: Image, root: Path, *, clear_undo: bool, matched: bool = False
) -> str:
    bases = baseline(root)
    removed = []
    replaced = []
    if clear_undo:
        removed.append('Song undo history (it references a removed setup)')
    for name, old in before.setups.items():
        new = after.setups.get(name)
        if new is None:
            removed.append(f'Setup {name}')
        elif binary_format.has_opaque(old):
            raise SyncError(
                f'{name} contains unsupported metadata. Cannot replace it safely.'
            )
        elif not setup_sync.same_saved_setup(old, new):
            if not matched and (
                name not in bases or not setup_sync.same_saved_setup(old, bases[name])
            ):
                raise setup_sync.UploadReviewRequired(
                    f'{name} has unreviewed pedal edits. Run cntrl project sync first.'
                )
            replaced.append(f'Setup {name}')
            removed.extend(
                removals(
                    name,
                    Value(present=True, value=setup_sync.canonical(old)),
                    Value(present=True, value=setup_sync.canonical(new)),
                )
            )
    old_library, new_library = songs.decode(before.library), songs.decode(after.library)
    for change in project_sync.song_changes(old_library, new_library):
        if change.host.present:
            label = ' / '.join(map(str, change.path))
            if change.pedal.present:
                replaced.append(label)
            removed.extend(removals(label, change.host, change.pedal))
    for key in old_library.instruments.keys() - new_library.instruments.keys():
        removed.append(f'Song instrument / {key}')
    for field in ('language', 'startup_set', 'name_and_contact'):
        old_value = getattr(before.preferences, field)
        new_value = getattr(after.preferences, field)
        if old_value and old_value != new_value:
            (replaced if new_value else removed).append(f'Device / {field}')
    for key, raw in before.preferences.values.items():
        current = after.preferences.values.get(key)
        if current != raw:
            (removed if current is None else replaced).append(
                f'Device / {device_settings.definition(key).name}'
            )
    lines = [
        f'Copy {len(after.setups)} setups, {len(new_library.songs)} songs, '
        f'{len(new_library.setlists)} setlists and all device preferences?',
        f'Selected setup will be {after.selected or "none"}.',
        f'A ZIP backup will be saved under {root}.',
    ]
    if replaced:
        lines.extend(['Replace on the pedal', *sorted(replaced)])
    if removed:
        lines.extend(['Remove from the pedal', *sorted(removed)])
    return '\n'.join(lines)


def copy(
    folder: Path,
    port: Path,
    confirm: Callable[[str], bool],
    remember: Callable[[PendingCopy], None] | None = None,
    *,
    assignment: tuple[project.Project, project.Project] | None = None,
    on_saved: Callable[[], None] | None = None,
    confirm_changes: bool = False,
) -> str:
    folder = folder.resolve()
    root = project.sync_root(folder)
    with (
        writer_lock(folder / '.cntrl', operation='copy State'),
        writer_lock(root, operation='setup sync operation'),
        sync_files(),
    ):
        value = project.load(folder)
        target = controller_directory(value.controller) / 'target.toml'
        pending = root / 'copy-pending.toml'
        if assignment:
            if pending.exists():
                raise SyncError(
                    'Check the interrupted copy with cntrl project copy first.'
                )
            if assignment[0] != value:
                raise SyncError(
                    'The project changed. Review it before assigning again.'
                )
            value = assignment[1]
        with transport.SerialConnection(port) as connection:
            client = transport.SetupClient(connection)
            status = project_sync.check_controller(value, client)
            if pending.exists():
                previous = PendingCopy.model_validate(
                    tomlkit.parse(pending.read_text()).unwrap()
                )
                if (
                    previous.controller != value.controller
                    or previous.backup.resolve().parent.parent != root
                ):
                    raise SyncError(
                        'Pending copy belongs to another project or controller.'
                    )
                result = previous.finish(client)
                return verified_message(result, previous.backup)
            check_pending(root)
            client.require_transfer(
                *binary_format.Kind,
                features=compatibility.STATE_FEATURES,
                status=status,
            )
            prepared = prepare(folder, value, target)
            before = Image.read(client)
            undo = songs.download(client, undo=True)
            names = list(prepared.image.setups)
            clear_undo = bool(
                undo and set(songs.references(songs.decode(undo))) - set(names)
            )
            staged_undo = songs.reindex(undo, names) if undo and not clear_undo else b''
            matched = (
                assignment is not None
                and before == prepare(folder, assignment[0], target).image
            )
            review = confirmation(
                before, prepared.image, root, clear_undo=clear_undo, matched=matched
            )
            if (confirm_changes or not matched or clear_undo) and not confirm(review):
                if assignment:
                    raise SyncError(
                        'Assignment cancelled. Project and pedal '
                        'unchanged. Use cntrl project sync to review differences.'
                    )
                return 'Copy cancelled. The pedal is unchanged.'
            backup = (
                setup_sync.snapshot(root, 'copy-', {}, prepared.trace, prepared.inputs)
                / 'before.zip'
            )
            zip_backup.save_backup(
                backup, port, include_sources=True, connection=connection
            )
            with TemporaryDirectory() as working:
                saved = Path(working)
                try:
                    zip_backup.read_archive(backup, saved)
                except BadZipFile as error:
                    raise SyncError(f'Cannot verify {backup}.') from error
                original = backups.load_restore_data(
                    saved, backups.read_target(target), zip_snapshot=True
                )
                if (
                    Image.from_snapshot(saved) != before
                    or (
                        (saved / 'songs-undo.bin').read_bytes()
                        if (saved / 'songs-undo.bin').exists()
                        else b''
                    )
                    != undo
                ):
                    raise SyncError(
                        'The pedal changed during backup. Review the copy again.'
                    )
                client.require_deployment_ready()
                upload_assets(client, prepared, saved, original)
                if (
                    Image.read(client) != before
                    or songs.download(client, undo=True) != undo
                ):
                    raise SyncError(
                        'The pedal changed after confirmation. Review the copy again.'
                    )
                job = PendingCopy(
                    controller=value.controller,
                    backup=backup,
                    before=before.checksum(),
                    after=prepared.image.checksum(),
                )
                if assignment:
                    value.save(folder)
                    if on_saved:
                        on_saved()
                write_record(pending, job.model_dump(mode='json'))
                if remember:
                    remember(job)
                deploy(client, prepared, saved, original, staged_undo)
                result = job.finish(client)
                return verified_message(result, backup)


def verified_message(state: project_sync.UploadState, backup: Path) -> str:
    message = outcome(state, backup)
    if state != project_sync.UploadState.verified:
        raise SyncError(message)
    return message


def outcome(state: project_sync.UploadState, backup: Path) -> str:
    message = {
        project_sync.UploadState.verified: 'Copied and verified the whole State.',
        project_sync.UploadState.unchanged: 'Previous State active. Retry the copy.',
        project_sync.UploadState.changed: 'Review pedal changes before copying.',
    }[state]
    return f'{message} Backup at {backup}'


def upload_assets(
    client: transport.SetupClient,
    prepared: Prepared,
    saved: Path,
    original: backups.RestoreData,
) -> None:
    report = storage_info.StorageInfo.model_validate(
        tomlkit.parse((saved / 'storage.toml').read_text()).unwrap()
    )
    sizes = [len(prepared.bundle) + 100] * 2 + [len(prepared.image.library) + 28] * 2
    sizes.extend(
        len(history.pack_revision(r.name, r.revision, r.data))
        for r in original.revisions
    )
    sizes.extend(len(p) for p in original.languages.values())
    sizes.append(len(original.undo) + 28)
    sizes.extend([len(device_globals.journal(prepared.image.preferences))] * 2)
    sizes.extend(
        len(p)
        for p in [
            prepared.archive,
            *prepared.fonts.values(),
            *prepared.movies.values(),
            *prepared.midi.values(),
        ]
    )
    directories = (
        18
        + len(prepared.image.setups) * 2
        + len(history.reserved_numbers(saved))
        + len(original.revisions)
    )
    backups.check_deployment_space(report, sizes + [96, 96, 24, 24], directories)
    for key, font in prepared.fonts.items():
        client.copy_font(key, font)
    for movie in prepared.movies.values():
        client.copy_movie(movie)
    for name, data in prepared.midi.items():
        client.copy_midi(name, data, overwrite=False)
    if prepared.archive:
        source_archive.upload(client, prepared.archive)


def deploy(
    client: transport.SetupClient,
    prepared: Prepared,
    saved: Path,
    original: backups.RestoreData,
    undo: bytes,
) -> None:
    image = prepared.image
    client.begin_deployment()
    try:
        backups.stage_collection(
            client,
            prepared.bundle,
            image.setups,
            image.selected,
            image.library,
            undo,
            # GLOBAL PUT retains the existing contact when this field is omitted.
            image.preferences.model_copy(
                update={'name_and_contact': image.preferences.name_and_contact or ''}
            ),
            original.languages,
            [(r.name, r.revision, r.data) for r in original.revisions],
            history.reserved_numbers(saved),
        )
        client.commit_deployment(prepared.bundle, image.library)
    except (ValueError, OSError):
        client.recover_deployment()
        raise
