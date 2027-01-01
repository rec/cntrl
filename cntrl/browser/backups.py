"""Back up pedal data and upgrade supported setup formats without recompiling."""

from __future__ import annotations

import shutil
import struct
import sys
from contextlib import nullcontext
from hashlib import sha256
from json import JSONDecodeError
from pathlib import Path
from typing import Annotated
from uuid import uuid4

import tomlkit
import tyro
from pydantic import BaseModel, Field, ValidationError
from reccy.checks import Outcome, Result
from tomlkit.exceptions import ParseError

from ..localization import catalogue
from ..source_files import file_sha256
from . import (
    binary_format,
    compiler_inputs,
    compiler_wire,
    data_files,
    device_globals,
    devices,
    global_overlay,
    history,
    midi_assets,
    models,
    resolved,
    setup_bundle,
    songs,
    source_archive,
    storage_info,
    transport,
)
from .setup_sync_store import (
    SyncFileError,
    read_sync_file,
    save_asset,
    sync_files,
    write_record,
)


class BackupError(ValueError):
    """A backup operation could not proceed with the available data."""


class BackupDirectoryExists(FileExistsError):
    """A new backup could not be started because its directory already exists."""


class Restore(BaseModel, frozen=True):
    """Restore the backup, including songs and history; keep unrelated setups."""

    directory: Annotated[Path, tyro.conf.Positional]
    port: Path | None = None
    target: Path
    """Current target description, used to refresh RAM estimates."""
    preserve_memory_estimates: bool = False
    """Keep recorded RAM estimates for the same firmware and current data format."""


class Verify(BaseModel, frozen=True):
    """Compare the flashed pedal with a backup without changing saved data."""

    directory: Annotated[Path, tyro.conf.Positional]
    port: Path | None = None
    target: Path
    preserve_memory_estimates: bool = False
    """Compare recorded RAM estimates when verifying a same-firmware restore."""


class Convert(BaseModel, frozen=True):
    """Convert a backup offline into a new directory, preserving the original."""

    directory: Annotated[Path, tyro.conf.Positional]
    destination: Path
    target: Path


class Recover(BaseModel, frozen=True):
    """Select a retained, firmware-compatible storage root after a failed update."""

    port: Path | None = None
    root: int = Field(ge=0, le=0xFFFFFFFF)


def run(command: Restore | Verify | Convert | Recover) -> None:
    if isinstance(command, Convert):
        prepare_restore(
            command.directory,
            command.destination,
            read_target(command.target),
        )
        print(f'Converted backup: {command.destination}')
        return
    port = devices.select_port(command.port)
    if isinstance(command, Recover):
        with transport.SerialConnection(port) as connection:
            client = transport.SetupClient(connection)
            client.ok(f'CNTRL DEPLOY RECOVER {command.root:08x}')
            print(client.request('CNTRL STATUS'))
        return
    operation = (
        restore_setups if isinstance(command, Restore) else verify_after_flashing
    )
    operation(
        command.directory,
        port,
        read_target(command.target),
        preserve_memory_estimates=command.preserve_memory_estimates,
    )


class ConvertedFile(BaseModel, frozen=True):
    path: str
    source_format: str
    destination_format: str
    source_sha256: str
    destination_sha256: str


class Conversion(BaseModel, frozen=True):
    format: str
    complete: bool
    files: list[ConvertedFile]


class SavedFile(BaseModel, frozen=True):
    path: str
    sha256: str


class BackupManifest(BaseModel, frozen=True):
    complete: bool
    raw_state: bool
    files: list[SavedFile]


def _checksum(path: Path) -> str:
    with sync_files():
        return file_sha256(path)


def validate_manifest(directory: Path, *, raw_recovery: bool = False) -> None:
    if _exists(directory / 'backup-pending.toml'):
        raise BackupError(f'{directory}: interrupted backup')
    if _exists(directory / 'conversion-pending.toml'):
        raise BackupError(
            f'{directory}: interrupted conversion; retain the original backup'
        )
    with sync_files():
        root = directory.resolve()
    report = directory / 'conversion.toml'
    if not _exists(report):
        report = directory / 'backup.toml'
        present = _exists(report)
        if raw_recovery and not present:
            raise BackupError(f'{directory}: missing raw recovery backup manifest')
        if present:
            backup = _read_model(report, BackupManifest)
            if not backup.complete and not (raw_recovery and backup.raw_state):
                raise BackupError(
                    f'{directory}: incomplete backup; retain raw files for recovery'
                )
            for record in backup.files:
                with sync_files():
                    path = (root / record.path).resolve()
                if (
                    not path.is_relative_to(root)
                    or not _is_file(path)
                    or _checksum(path) != record.sha256
                ):
                    raise BackupError(f'{record.path}: backup file checksum differs')
        return
    conversion = _read_model(report, Conversion)
    if not conversion.complete:
        raise BackupError(f'{directory}: incomplete conversion')
    for record in conversion.files:
        with sync_files():
            path = (root / record.path).resolve()
        if not path.is_relative_to(root) or not _is_file(path):
            raise BackupError(
                f'{record.path}: converted file missing or outside backup'
            )
        if _checksum(path) != record.destination_sha256:
            raise BackupError(f'{record.path}: converted file checksum differs')


def saved_starts(directory: Path) -> int:
    counter = directory / 'starts.toml'
    if not _exists(counter):
        return 0
    data = read_sync_file(counter)
    latest = 0
    for i in range(2):
        record = data[i * 512 : (i + 1) * 512]
        if len(record) != 512:
            continue
        try:
            values = tomlkit.parse(record.decode('ascii')).unwrap()
        except (UnicodeDecodeError, ParseError):
            continue
        value = values.get(f'slot{i}')
        if not isinstance(value, dict):
            continue
        count, check = value.get('starts'), value.get('check')
        if (
            type(count) is int
            and 0 < count <= 0x7FFFFFFFFFFFFFFF
            and isinstance(check, str)
            and check.lower() == f'{count ^ 0xFFFFFFFFFFFFFFFF:016x}'
        ):
            latest = max(latest, count)
    if not latest:
        raise BackupError(f'{counter}: no valid startup counter record')
    return latest


def recording_high_water(directory: Path) -> int:
    """Retain recording-name uniqueness without restoring a stale counter sector."""
    minimum = saved_starts(directory)
    for path in _glob(directory / 'setups/midi', '*.mid'):
        parts = path.stem.split('-')
        if len(parts) == 2 and all(p.isascii() and p.isdigit() for p in parts):
            count = int(parts[0])
            if 0 < count <= 0x7FFFFFFFFFFFFFFF:
                minimum = max(minimum, count)
    return minimum


def artifact_format(path: Path) -> str:
    if path.suffix == '.toml':
        return 'TOML'
    if path.suffix == '.txt':
        return 'text'
    with sync_files(), path.open('rb') as source:
        header = source.read(binary_format.HEADER.size)
    return binary_format.identify(header)


def backup_pedal(
    directory: Path,
    port: Path,
    connection: transport.SerialConnection | None = None,
    *,
    snapshot: bool = False,
    include_sources: bool = True,
    include_revisions: bool = True,
) -> None:
    _create_directory(directory)
    write_record(directory / 'backup-pending.toml', {'complete': False})
    setups = directory / 'setups'
    with sync_files():
        setups.mkdir()
    if not snapshot:
        print(f'Backup: {directory}', flush=True)
    with (
        nullcontext(connection)
        if connection is not None
        else transport.SerialConnection(port, timeout=5) as connection
    ):
        client = transport.SetupClient(connection)
        try:
            status = client.request('CNTRL STATUS')
        except transport.UsbReplyError as error:
            status = str(error)
            if not status.startswith('CNTRL ERROR '):
                raise
        recovery_only = status.startswith('CNTRL ERROR')
        if recovery_only:
            deployment = client.request('CNTRL DEPLOY STATUS').split()
            if len(deployment) != 5 or deployment[:2] != ['CNTRL', 'DEPLOY']:
                raise transport.UsbReplyError(
                    f'{status}; raw recovery protocol is unavailable'
                )
            try:
                root = int(deployment[2])
            except ValueError as error:
                raise transport.UsbReplyError(
                    'invalid persistent root in deployment status'
                ) from error
            status += f' persistent_format=unknown persistent_root={root}'
        _write_file(directory / 'status.txt', status.encode())
        if ' starts=' in status:
            _write_file(directory / 'starts.toml', client.download_starts())
        report = backup_stored_assets(client, directory)
        if include_revisions:
            for entry in history.revision_files(report):
                path = Path(entry.path)
                number = history.revision_number(path)
                content = client.download_revision(number)
                history.unpack_state(number, content)
                destination = directory / 'raw/cntrl/revisions' / path.name
                with sync_files():
                    destination.parent.mkdir(parents=True, exist_ok=True)
                _write_file(destination, content)
        languages_valid = True
        archived_languages: list[Path] = []
        if 'language=1' in status.split():
            language_root = (persistent_prefix(status) or '/cntrl/') + 'languages'
            for entry in report.entries:
                stored = Path(entry.path)
                if (
                    entry.directory
                    or stored.parent.as_posix() != language_root
                    or stored.suffix != '.bin'
                ):
                    continue
                tag = stored.stem
                try:
                    pack = client.download_language(tag)
                except catalogue.IncompatibleCatalogueError as error:
                    archived_languages.append(
                        directory / 'raw' / entry.path.lstrip('/')
                    )
                    print(f'Archiving language pack {tag}: {error}', file=sys.stderr)
                    continue
                except (*transport.USB_ERRORS, catalogue.CatalogueError) as error:
                    languages_valid = False
                    print(f'Retained raw language pack {tag}: {error}', file=sys.stderr)
                    continue
                path = directory / 'raw/cntrl/languages' / f'{tag}.bin'
                with sync_files():
                    path.parent.mkdir(parents=True, exist_ok=True)
                _write_file(path, pack)
        raw_state = not snapshot and backup_state(client, directory, status)
        languages_valid = languages_valid and all(
            _is_file(p) for p in archived_languages
        )
        if recovery_only:
            write_backup_manifest(directory, complete=False, raw_state=raw_state)
            print(
                'Raw recovery backup retained; active data is unreadable.', flush=True
            )
            return
        if device_globals.supported(status):
            _write_file(
                directory / 'device-globals.toml',
                device_globals.dump(client.global_settings()),
            )
        selected = client.current()
        entries = client.catalogue()
        _write_file(directory / 'selected.txt', selected.encode())
        if not snapshot:
            _write_file(
                directory / 'catalogue.txt',
                '\n'.join(f'{e.name} {e.valid}' for e in entries).encode(),
            )
        with sync_files():
            fonts = {int(p.stem, 16) for p in (setups / 'fonts').glob('*.cfont')}
            movies = {int(p.stem, 16) for p in (setups / 'movies').glob('*.cnsa')}
        healthy = languages_valid and all(e.valid for e in entries)
        if snapshot and _exists(directory / 'unavailable-assets.txt'):
            healthy = False
        revision_records: list[dict[str, object]] = []
        source_snapshots: set[str] = set()
        current_entries = {e.name: e for e in entries}
        history_names = {n for n, _ in history.reserved_numbers(directory)}
        for name in sorted(current_entries.keys() | history_names, key=str.lower):
            entry = current_entries.get(name)
            if entry is not None and entry.valid:
                data = client.download(name)
                if (source := source_archive.identifier(data)) is not None:
                    source_snapshots.add(source)
                _write_file(setups / f'{name}.bin', data)
                try:
                    readable = resolved.upgrade(data, migrate_retired_pages=True)
                    if not snapshot:
                        _write_file(
                            setups / f'{name}.toml', resolved.export(readable).encode()
                        )
                    backup_assets(client, readable, setups, fonts, movies)
                except (
                    binary_format.DocumentFormatError,
                    transport.UsbReplyError,
                    transport.UsbTransferInputError,
                ) as error:
                    healthy = False
                    print(f'{name}: retained raw setup: {error}', file=sys.stderr)
                print(f'Saved {name}: {len(data)} bytes', flush=True)
            elif entry is not None:
                print(f'Skipped invalid setup: {name}', flush=True)
            for revision in history.revisions(client, name):
                data = client.download(name, revision.number)
                if (source := source_archive.identifier(data)) is not None:
                    source_snapshots.add(source)
                if len(data) != revision.length:
                    raise transport.UsbReplyError(
                        f'{name}/{revision.number}: history length differs'
                    )
                folder = directory / 'history' / name
                with sync_files():
                    folder.mkdir(parents=True, exist_ok=True)
                _write_file(folder / f'{revision.number}.bin', data)
                try:
                    version = struct.unpack_from(
                        '<H',
                        binary_format.core(data),
                        4,
                    )[0]
                except binary_format.DocumentFormatError:
                    version = struct.unpack_from('<H', data, 4)[0]
                    healthy = False
                revision_records.append(
                    revision.model_dump()
                    | {
                        'name': name,
                        'number': str(revision.number),
                        'version': version,
                    }
                )
                if not snapshot:
                    _write_file(
                        directory / 'history.toml',
                        tomlkit.dumps({'revisions': revision_records}).encode(),
                    )
                if version in binary_format.SETUP_VERSIONS:
                    readable = resolved.upgrade(data, migrate_retired_pages=True)
                    if not snapshot:
                        _write_file(
                            folder / f'{revision.number}.toml',
                            resolved.export(readable).encode(),
                        )
                    backup_assets(client, readable, setups, fonts, movies)
                print(
                    f'Saved {name} revision {revision.number}: {len(data)} bytes',
                    flush=True,
                )
        _write_file(
            directory / 'history.toml',
            tomlkit.dumps({'revisions': revision_records}).encode(),
        )
        library = songs.download(client)
        undo = songs.download(client, undo=True) if raw_state or snapshot else b''
        _write_file(directory / 'songs.bin', library)
        if undo:
            _write_file(directory / 'songs-undo.bin', undo)
        for saved_library in (library, undo):
            if not saved_library:
                continue
            try:
                source_snapshots.update(songs.source_snapshots(saved_library))
                for asset in songs.asset_references(saved_library)['midi']:
                    if not _is_file(setups / asset):
                        save_asset(
                            setups / asset, client.download_midi(Path(asset).name)
                        )
            except (binary_format.DocumentFormatError, songs.SongLibraryError) as error:
                healthy = False
                print(f'Retained raw song library: {error}', file=sys.stderr)
        for source in sorted(source_snapshots) if include_sources else ():
            path = directory / 'raw/cntrl/source' / f'{source}.bin'
            with sync_files():
                present = path.exists()
                if not present:
                    path.parent.mkdir(parents=True, exist_ok=True)
            if not present:
                _write_file(path, client.download_source(source))
            content = read_sync_file(path)
            if sha256(content).hexdigest() != source:
                raise BackupError(f'{source}: source archive checksum mismatch')
            manifest, _ = source_archive.read(content)
            if snapshot and any(
                Path(n).suffix.lower() == '.hex' for n in manifest.files
            ):
                raise BackupError(f'{source}: source archive contains a .hex file')
        if (raw_state or snapshot) and (bundle := client.download_bundle()):
            _write_file(directory / 'bundle.bin', bundle)
        write_backup_manifest(directory, complete=healthy, raw_state=raw_state)
    result = 'complete' if healthy else 'incomplete; raw recovery data retained'
    if not snapshot:
        print(f'Selected: {selected}\n{status}\nBackup {result}.', flush=True)


def write_backup_manifest(directory: Path, *, complete: bool, raw_state: bool) -> None:
    with sync_files():
        files = [p for p in sorted(directory.rglob('*')) if p.is_file()]
    manifest = BackupManifest(
        complete=complete,
        raw_state=raw_state,
        files=[
            SavedFile(
                path=p.relative_to(directory).as_posix(),
                sha256=_checksum(p),
            )
            for p in files
            if p.name not in ('backup-pending.toml', 'backup.toml')
        ],
    )
    write_record(directory / 'backup.toml', manifest.model_dump())
    with sync_files():
        (directory / 'backup-pending.toml').unlink()


def persistent_prefix(status: str) -> str:
    try:
        root = next(
            (
                int(v.split('=', 1)[1])
                for v in status.split()
                if v.startswith('persistent_root=')
            ),
            0,
        )
    except ValueError as error:
        raise transport.UsbReplyError(
            'invalid persistent root in pedal status'
        ) from error
    return f'/cntrl/generations/{root:08x}/' if root else ''


def backup_state(client: transport.SetupClient, directory: Path, status: str) -> bool:
    """Preserve active journals and adapter files without interpreting their bytes."""
    if ' persistent_format=' not in status:
        return False
    report = _read_model(directory / 'storage.toml', storage_info.StorageInfo)
    prefix = persistent_prefix(status)
    for entry in report.entries:
        if entry.directory or not entry.path.startswith('/cntrl/'):
            continue
        if '/generations/' in entry.path and not entry.path.startswith(prefix):
            continue
        logical = (
            '/cntrl/' + entry.path[len(prefix) :]
            if prefix and entry.path.startswith(prefix)
            else entry.path
        )
        if (
            prefix
            and logical == entry.path
            and logical.startswith(
                (
                    '/cntrl/setups/',
                    '/cntrl/history/',
                    '/cntrl/songs/',
                    '/cntrl/selection/',
                    '/cntrl/global/',
                    '/cntrl/languages/',
                )
            )
        ):
            continue
        if logical.startswith('/cntrl/revisions/'):
            continue
        asset = Path(logical)
        with sync_files():
            if (
                asset.parent.as_posix() == '/cntrl/languages'
                and (directory / 'raw/cntrl/languages' / asset.name).exists()
            ):
                continue
            if (
                asset.parent.as_posix() == '/cntrl/fonts'
                and (directory / 'setups/fonts' / asset.name).exists()
            ):
                continue
            if (
                asset.parent.as_posix() == '/cntrl/movies'
                and (directory / 'setups/movies' / f'{asset.stem}.cnsa').exists()
            ):
                continue
            if (
                asset.parent.as_posix() == '/cntrl/midi'
                and (directory / 'setups/midi' / asset.name).exists()
            ):
                continue
            path = directory / 'raw' / entry.path.lstrip('/')
            path.parent.mkdir(parents=True, exist_ok=True)
        _write_file(path, client.download_state(entry.path))
    return True


def backup_assets(
    client: transport.SetupClient,
    data: bytes,
    folder: Path,
    fonts: set[int],
    movies: set[int],
) -> None:

    source = tomlkit.parse(resolved.export(data)).unwrap()
    try:
        settings = models.Setup.model_validate(source)
    except ValidationError as error:
        raise binary_format.DocumentFormatError(
            f'invalid compiled setup asset references: {error}'
        ) from error
    for value in settings.fonts.values():
        try:
            key = int(Path(value).stem, 16)
        except ValueError as error:
            raise binary_format.DocumentFormatError(
                f'invalid font reference: {value}'
            ) from error
        if key not in fonts:
            save_asset(folder / 'fonts' / f'{key:08x}.cfont', client.download_font(key))
            fonts.add(key)
    for value in settings.splash_movie + settings.idle_movie:
        try:
            key = int(Path(value).stem, 16)
        except ValueError as error:
            raise binary_format.DocumentFormatError(
                f'invalid movie reference: {value}'
            ) from error
        if key not in movies:
            save_asset(folder / value, client.download_movie(key))
            movies.add(key)
    for name in midi_assets.filenames(source):
        destination = folder / 'midi' / name
        with sync_files():
            present = destination.exists()
        if not present:
            save_asset(destination, client.download_midi(name))


def backup_stored_assets(
    client: transport.SetupClient, directory: Path
) -> storage_info.StorageInfo:
    """Save readable stored assets, including those used only by older snapshots."""

    report = storage_info.scan(client)
    _write_file(
        directory / 'storage.toml',
        tomlkit.dumps(report.model_dump(exclude_none=True)).encode(),
    )
    unavailable: list[str] = []
    for entry in report.entries:
        path = Path(entry.path)
        if (
            not entry.directory
            and path.parent.as_posix().lower() == '/cntrl/midi'
            and path.suffix.lower() == '.mid'
        ):
            try:
                data = client.download_midi(path.name)
            except (*transport.USB_ERRORS, transport.UsbTransferInputError) as error:
                unavailable.append(entry.path)
                print(f'Not backed up: {entry.path}: {error}', file=sys.stderr)
                continue
            save_asset(directory / 'setups/midi' / path.name, data)
            continue
        if (
            entry.directory
            or len(path.stem) != 8
            or any(c not in '0123456789abcdefABCDEF' for c in path.stem)
        ):
            continue
        key = int(path.stem, 16)
        if (
            path.parent.as_posix().lower() == '/cntrl/fonts'
            and path.suffix.lower() == '.cfont'
        ):
            try:
                data = client.download_font(key)
            except transport.USB_ERRORS as error:
                unavailable.append(entry.path)
                print(f'Not backed up: {entry.path}: {error}', file=sys.stderr)
                continue
            save_asset(directory / 'setups/fonts' / f'{key:08x}.cfont', data)
        elif (
            path.parent.as_posix().lower() == '/cntrl/movies'
            and path.suffix.lower() == '.bin'
        ):
            try:
                data = client.download_movie(key)
            except transport.USB_ERRORS as error:
                unavailable.append(entry.path)
                print(f'Not backed up: {entry.path}: {error}', file=sys.stderr)
                continue
            save_asset(
                directory / 'setups/movies' / f'{key:08x}.cnsa',
                data,
            )
    if unavailable:
        _write_file(
            directory / 'unavailable-assets.txt',
            ('\n'.join(unavailable) + '\n').encode(),
        )

    return report


def _write_file(path: Path, data: bytes) -> None:
    with sync_files():
        path.write_bytes(data)


def _create_directory(path: Path) -> None:
    try:
        path.mkdir(parents=True)
    except FileExistsError as error:
        raise BackupDirectoryExists(
            error.errno, error.strerror, error.filename
        ) from error
    except OSError as error:
        raise SyncFileError(str(error)) from error


def _exists(path: Path) -> bool:
    with sync_files():
        return path.exists()


def _is_file(path: Path) -> bool:
    with sync_files():
        return path.is_file()


def _glob(path: Path, pattern: str) -> list[Path]:
    with sync_files():
        return sorted(path.glob(pattern))


def _read_text(path: Path) -> str:
    data = read_sync_file(path)
    try:
        return data.decode()
    except UnicodeDecodeError as error:
        raise BackupError(f'{path}: {error}') from error


def _read_model[Document: BaseModel](path: Path, model: type[Document]) -> Document:
    try:
        return model.model_validate(tomlkit.parse(_read_text(path)).unwrap())
    except (ParseError, ValidationError) as error:
        raise BackupError(f'{path}: {error}') from error


def _asset_key(path: Path) -> int:
    try:
        return int(path.stem, 16)
    except ValueError as error:
        raise BackupError(f'{path}: invalid asset checksum in filename') from error


def _read_fonts(directory: Path) -> dict[int, bytes]:
    return {
        _asset_key(p): read_sync_file(p)
        for p in _glob(directory / 'setups/fonts', '*.cfont')
    }


def read_target(path: Path) -> models.Target:
    try:
        document = compiler_inputs.read_document(path)
    except (OSError, UnicodeDecodeError, JSONDecodeError, ParseError) as error:
        raise BackupError(f'{path}: {error}') from error
    try:
        return models.Target.model_validate(document)
    except ValidationError as error:
        raise BackupError(f'{path}: {error}') from error


class SavedRevision(BaseModel, frozen=True):
    name: str
    revision: history.Revision
    data: bytes


class RestoreData(BaseModel, frozen=True):
    selected: str
    fonts: dict[int, bytes]
    setups: dict[str, bytes]
    revisions: list[SavedRevision]
    languages: dict[str, bytes]
    template: bytes | None
    library: bytes
    undo: bytes
    preferences: global_overlay.Overlay | None


def read_language_packs(directory: Path) -> dict[str, bytes]:
    from ..localization.catalogue import inspect

    packs = {}
    for path in _glob(directory / 'raw/cntrl/languages', '*.bin'):
        pack = read_sync_file(path)
        if inspect(pack).language != path.stem:
            raise BackupError(f'{path.stem}: language pack tag differs from filename')
        packs[path.stem] = pack
    return packs


def load_restore_data(
    directory: Path,
    target: models.Target,
    *,
    zip_snapshot: bool,
    preserve_memory_estimates: bool = False,
) -> RestoreData:
    validate_manifest(directory)
    overlay = directory / 'device-globals.toml'
    restored_globals = (
        device_globals.load_saved(overlay, read_sync_file(overlay))
        if _exists(overlay)
        else None
    )
    selected = _read_text(directory / 'selected.txt')
    fonts = _read_fonts(directory)
    strip_sources = zip_snapshot and not _exists(directory / 'raw/cntrl/source')
    setups = {
        n: resolved.prepare_restore(
            source_archive.detach(d) if strip_sources else d,
            fonts,
            target=target,
            preserve_memory_estimates=preserve_memory_estimates,
        )
        for n, d in read_setup_binaries(directory).items()
    }
    revisions = [
        SavedRevision(
            name=n,
            revision=r,
            data=resolved.prepare_restore(
                source_archive.detach(d) if strip_sources else d,
                fonts,
                target=target,
                preserve_memory_estimates=preserve_memory_estimates,
            ),
        )
        for n, r, d in read_history_binaries(directory)
    ]
    library = songs.upgrade(
        read_sync_file(directory / 'songs.bin'),
        fonts,
        target=target,
        preserve_memory_estimates=preserve_memory_estimates,
        strip_sources=strip_sources,
    )
    undo_path = directory / 'songs-undo.bin'
    undo = (
        songs.upgrade(
            read_sync_file(undo_path),
            fonts,
            target=target,
            preserve_memory_estimates=preserve_memory_estimates,
            strip_sources=strip_sources,
        )
        if _exists(undo_path)
        else b''
    )
    validate_assets(
        directory,
        [*setups.values(), *(r.data for r in revisions)],
        [library, undo],
    )
    if selected and selected not in setups:
        raise BackupError(f'{selected}: saved selection is absent from the backup')
    bundle_path = directory / 'bundle.bin'
    template = read_sync_file(bundle_path) if _exists(bundle_path) else None
    if zip_snapshot and template is not None:
        if setup_bundle.unpack(template).keys() != setups.keys():
            raise BackupError('backup bundle and setup files disagree')
    return RestoreData(
        template=template,
        languages=read_language_packs(directory),
        selected=selected,
        fonts=fonts,
        setups=setups,
        revisions=revisions,
        library=library,
        undo=undo,
        preferences=restored_globals,
    )


def restore_setups(
    directory: Path,
    port: Path,
    target: models.Target,
    *,
    preserve_memory_estimates: bool = False,
    connection: transport.SerialConnection | None = None,
    snapshot: bool = False,
    starts: int | None = None,
) -> None:
    data = load_restore_data(
        directory,
        target,
        zip_snapshot=snapshot,
        preserve_memory_estimates=preserve_memory_estimates,
    )
    selected, fonts, setups = data.selected, data.fonts, data.setups
    library, undo = data.library, data.undo
    restored_globals = data.preferences
    minimum_starts = 0 if snapshot else recording_high_water(directory)
    folder = directory / 'setups'
    with (
        nullcontext(connection)
        if connection is not None
        else transport.SerialConnection(port) as connection
    ):
        client = transport.SetupClient(connection)
        if starts is not None:
            client.ok('CNTRL STARTS SET')
        active_ready = client.recover_deployment()
        recovery = (
            directory.parent / f'{directory.name}-before-restore-{uuid4().hex[:12]}'
        )
        if snapshot:
            backup_pedal(
                recovery, port, connection, snapshot=True, include_sources=False
            )
        else:
            backup_pedal(recovery, port, connection)
        current_overlay = recovery / 'device-globals.toml'
        if _exists(current_overlay):
            current_settings = device_globals.load_saved(
                current_overlay, read_sync_file(current_overlay)
            )
            if not snapshot and restored_globals is None:
                restored_globals = current_settings
            if (
                snapshot
                and restored_globals
                and restored_globals.name_and_contact is None
                and current_settings.name_and_contact
            ):
                # GLOBAL PUT retains the existing contact when omitted.
                restored_globals = restored_globals.model_copy(
                    update={'name_and_contact': ''}
                )
        language_packs = {} if snapshot else read_language_packs(recovery)
        language_packs.update(data.languages)
        recovery_manifest = _read_model(recovery / 'backup.toml', BackupManifest)
        active_ready = active_ready and recovery_manifest.complete
        if not active_ready and not _exists(directory / 'conversion.toml'):
            raise BackupError(
                'recovery installation requires an offline converted backup'
            )
        validate_manifest(recovery, raw_recovery=not active_ready)
        previous = {
            (n, r.number): (n, r, binary_format.wrap(resolved.upgrade(d)))
            for n, r, d in (
                read_history_binaries(recovery) if active_ready and not snapshot else []
            )
        }
        for saved in data.revisions:
            name, revision = saved.name, saved.revision
            key = (name, revision.number)
            if key in previous:
                _, old, original = previous[key]
                if (
                    old.label != revision.label
                    or old.modified != revision.modified
                    or resolved.export(original) != resolved.export(saved.data)
                ):
                    raise BackupError(
                        f'{name}/{revision.number}: history conflicts with device; '
                        f'backup: {recovery}'
                    )
            previous[key] = (name, revision, saved.data)
        revisions = list(previous.values())
        current_bundle = client.download_bundle() if active_ready else b''
        existing = (
            setup_bundle.unpack(current_bundle)
            if current_bundle and not snapshot
            else {}
        )
        combined = setup_bundle.reindex(existing | setups)
        has_template = data.template is not None
        template = data.template if data.template is not None else current_bundle
        if current_bundle and has_template and existing.keys() - setups.keys():
            old_metadata = (
                binary_format.unpack(current_bundle, binary_format.Kind.bundle).records[
                    1:
                ]
                if current_bundle.startswith(binary_format.MAGIC)
                else []
            )
            new_metadata = (
                binary_format.unpack(template, binary_format.Kind.bundle).records[1:]
                if template.startswith(binary_format.MAGIC)
                else []
            )
            if old_metadata != new_metadata:
                raise BackupError(
                    'cannot merge different opaque bundle metadata; '
                    f'original retained in {recovery}'
                )
        library = songs.reindex(library, list(combined))
        if undo:
            undo = songs.reindex(undo, list(combined))
        bundle_data = b''
        if not combined and has_template:
            bundle_data = template
            if setup_bundle.unpack(bundle_data):
                raise BackupError(
                    'backup bundle contains setups absent from its setup files'
                )
        if combined:
            source: dict[str, object] = {
                n: tomlkit.parse(resolved.export(d)).unwrap()
                for n, d in combined.items()
            }
            margin = (
                setup_bundle.HEADER.unpack_from(
                    binary_format.core(current_bundle, binary_format.Kind.bundle)
                )[5]
                if current_bundle
                else 16192
            )
            bundle = setup_bundle.build(
                combined,
                source,
                setup_bundle.memory_from_bundle(current_bundle)
                if current_bundle
                else client.memory(),
                margin,
                previous=template or None,
            )
            bundle_data = bundle.pack()
        reservations = sorted(
            set(history.reserved_numbers(directory))
            | (set(history.reserved_numbers(recovery)) if not snapshot else set())
        )
        state_revisions = _glob(directory / 'raw/cntrl/revisions', '*.rev')
        for path in state_revisions:
            number = history.revision_number(path)
            content = read_sync_file(path)
            history.unpack_state(number, content)
            existing = recovery / 'raw/cntrl/revisions' / path.name
            if _exists(existing) and read_sync_file(existing) != content:
                raise BackupError(f'State revision {number} conflicts with the pedal')
        report_path = recovery / 'storage.toml'
        if _exists(report_path):
            report = _read_model(report_path, storage_info.StorageInfo)
            lengths = [len(bundle_data) + 100] * 2
            lengths.extend([len(library) + 28, len(library) + 28, len(undo) + 28])
            lengths.extend(len(history.pack_revision(n, r, d)) for n, r, d in revisions)
            stored = {e.path for e in report.entries if not e.directory}
            for path in state_revisions:
                if f'/cntrl/revisions/{path.name}' not in stored:
                    lengths.append(len(read_sync_file(path)))
            for path in _glob(directory / 'raw/cntrl/source', '*.bin'):
                if f'/cntrl/source/{path.name}' not in stored:
                    with sync_files():
                        lengths.append(path.stat().st_size)
            lengths.extend(len(p) for p in language_packs.values())
            for kind, pattern in (
                ('fonts', '*.cfont'),
                ('movies', '*.cnsa'),
                ('midi', '*'),
            ):
                for path in _glob(folder / kind, pattern):
                    name = f'{path.stem}.bin' if kind == 'movies' else path.name
                    if f'/cntrl/{kind}/{name}' not in stored:
                        with sync_files():
                            lengths.append(path.stat().st_size)
            # Includes both activation slots, selection journals, directory
            # clusters, and a replacement/upload slot while journals advance.
            directories = 16 + len(combined) * 2 + len(reservations) + len(revisions)
            directories += bool(language_packs)
            if restored_globals is not None:
                lengths.extend([len(device_globals.journal(restored_globals))] * 2)
                directories += 1
            check_deployment_space(report, lengths + [96, 96, 24, 24], directories)
        features = []
        if restored_globals is not None:
            features.append('device_globals')
            if restored_globals.name_and_contact is not None:
                features.append('name_and_contact')
        if language_packs or (restored_globals and restored_globals.language):
            features.append('language')
        kinds = list(binary_format.Kind) if bundle_data else [binary_format.Kind.songs]
        client.require_transfer(
            *kinds, features=tuple(features), recovery=not active_ready
        )
        for key, data in fonts.items():
            client.copy_font(key, data)
        for p in _glob(folder / 'movies', '*.cnsa'):
            client.copy_movie(read_sync_file(p))
        for p in _glob(folder / 'midi', '*'):
            client.copy_midi(p.name, read_sync_file(p), overwrite=False)
        for p in _glob(directory / 'raw/cntrl/source', '*.bin'):
            content = read_sync_file(p)
            source_archive.read(content)
            client.copy_source(p.stem, content)
        for path in state_revisions:
            client.copy_revision(history.revision_number(path), read_sync_file(path))
        if minimum_starts:
            client.ok(f'CNTRL STARTS ENSURE {minimum_starts}')
        if active_ready:
            client.begin_deployment()
        else:
            print(
                'Installing converted collection; original collection retained in '
                f'{recovery} and its device root.',
                flush=True,
            )
            client.begin_deployment(recovery=True)
        stage_collection(
            client,
            bundle_data,
            setups,
            selected,
            library,
            undo,
            restored_globals,
            language_packs,
            revisions,
            reservations,
        )
        client.commit_deployment(bundle_data, library)
        if starts is not None:
            client.ok(f'CNTRL STARTS SET {starts}')
        if not snapshot:
            print(f'Deployment committed. Recovery backup: {recovery}', flush=True)


def stage_collection(
    client: transport.SetupClient,
    bundle_data: bytes,
    setups: dict[str, bytes],
    selected: str,
    library: bytes,
    undo: bytes,
    restored_globals: global_overlay.Overlay | None,
    language_packs: dict[str, bytes],
    revisions: list[tuple[str, history.Revision, bytes]],
    reservations: list[tuple[str, int]],
) -> None:
    """Populate the inactive deployment before the caller commits it."""
    for tag, pack in language_packs.items():
        client.copy_language(tag, pack)
    if bundle_data:
        client.copy_bundle(bundle_data, overwrite=True)
    for name, revision, data in revisions:
        history.import_revision(client, name, revision, data)
        print(
            f'{name} revision {revision.number}: restored and read-back verified',
            flush=True,
        )
    for name, number in reservations:
        encoded = data_files.validate_name(name).encode('ascii').hex()
        response = client.request(f'CNTRL HISTORY RESERVE {encoded} {number}')
        if response not in ('CNTRL OK', 'CNTRL EXISTS'):
            raise BackupError(f'{name}/{number}: could not restore history reservation')
    if undo:
        songs.upload(client, undo, overwrite=True)
    songs.upload(client, library, overwrite=True)
    if setups:
        client.ok('CNTRL SETUP FINISH')
    if selected:
        client.select(selected)
        if client.current() != selected:
            raise BackupError('staged setup selection differs')
        print(f'Selected: {selected}', flush=True)
    if restored_globals is not None:
        client.replace_globals(restored_globals)


def verify_after_flashing(
    directory: Path,
    port: Path,
    target: models.Target,
    *,
    preserve_memory_estimates: bool = False,
    connection: transport.SerialConnection | None = None,
) -> None:
    validate_manifest(directory)
    selected = _read_text(directory / 'selected.txt')
    expected_catalogue = _read_text(directory / 'catalogue.txt')
    fonts = _read_fonts(directory)
    setups = {
        n: resolved.prepare_restore(
            d,
            fonts,
            target=target,
            preserve_memory_estimates=preserve_memory_estimates,
        )
        for n, d in read_setup_binaries(directory).items()
    }
    library = songs.upgrade(
        read_sync_file(directory / 'songs.bin'),
        fonts,
        target=target,
        preserve_memory_estimates=preserve_memory_estimates,
    )
    with (
        nullcontext(connection)
        if connection is not None
        else transport.SerialConnection(port) as connection
    ):
        client = transport.SetupClient(connection)
        status = client.request('CNTRL STATUS')
        overlay = directory / 'device-globals.toml'
        if _exists(overlay):
            expected = device_globals.load_saved(overlay, read_sync_file(overlay))
            actual = client.global_settings()
            if expected.name_and_contact is None:
                actual = actual.model_copy(update={'name_and_contact': None})
            if actual != expected:
                raise BackupError('device-global settings differ from the backup')
        parts = status.split()
        if len(parts) < 5 or parts[:3] != [
            'CNTRL',
            'READY',
            str(compiler_wire.DOCUMENT_VERSION),
        ]:
            raise BackupError(
                f'expected READY format {compiler_wire.DOCUMENT_VERSION}; '
                f'received {status}'
            )
        actual = client.current()
        if actual != selected:
            raise BackupError(
                f'selection differs: expected {selected!r}, received {actual!r}'
            )
        actual_catalogue = '\n'.join(f'{e.name} {e.valid}' for e in client.catalogue())
        if actual_catalogue != expected_catalogue:
            raise BackupError(
                f'setup catalogue differs:\nExpected:\n{expected_catalogue}\n'
                f'Received:\n{actual_catalogue}'
            )
        for name, data in setups.items():
            if binary_format.wrap(client.download(name)) != binary_format.wrap(data):
                raise BackupError(f'{name}: setup binary differs from the backup')
            print(f'{name}: verified identical', flush=True)
        for key, data in fonts.items():
            if client.download_font(key) != data:
                raise BackupError(f'{key:08x}: font differs from the backup')
        for p in _glob(directory / 'setups/movies', '*.cnsa'):
            if client.download_movie(_asset_key(p)) != read_sync_file(p):
                raise BackupError(f'{p.name}: movie differs from the backup')
        for p in _glob(directory / 'setups/midi', '*'):
            if client.download_midi(p.name) != read_sync_file(p):
                raise BackupError(f'{p.name}: MIDI file differs from the backup')
        for p in _glob(directory / 'raw/cntrl/source', '*.bin'):
            if client.download_source(p.stem) != read_sync_file(p):
                raise BackupError(f'{p.name}: source archive differs from the backup')
        for p in _glob(directory / 'raw/cntrl/languages', '*.bin'):
            if client.download_language(p.stem) != read_sync_file(p):
                raise BackupError(f'{p.name}: language pack differs from the backup')
        for path in _glob(directory / 'raw/cntrl/revisions', '*.rev'):
            if client.download_revision(
                history.revision_number(path)
            ) != read_sync_file(path):
                raise BackupError(
                    f'{path.name}: State revision differs from the backup'
                )
        listed: dict[str, list[history.Revision]] = {}
        for name, revision, data in read_history_binaries(directory):
            _, expected = history.normalize_revision(
                name,
                resolved.prepare_restore(
                    data,
                    fonts,
                    target=target,
                    preserve_memory_estimates=preserve_memory_estimates,
                ),
            )
            if name not in listed:
                listed[name] = history.revisions(client, name)
            actual_revision = next(
                (r for r in listed[name] if r.number == revision.number), None
            )
            actual_data = client.download(name, revision.number)
            if binary_format.wrap(actual_data) != binary_format.wrap(expected):
                raise BackupError(
                    f'{name}/{revision.number}: history differs from the backup'
                )
            if actual_revision != revision.model_copy(
                update={'length': len(actual_data)}
            ):
                raise BackupError(
                    f'{name}/{revision.number}: '
                    'history metadata differs from the backup'
                )
        if songs.download(client) != library:
            raise BackupError('song library differs from the backup')
    print(
        f'{status}\nSelection, setups, history, assets and songs verified unchanged.',
        flush=True,
    )


def read_setup_binaries(directory: Path) -> dict[str, bytes]:
    folder = directory / 'setups'
    with sync_files():
        if not folder.is_dir():
            raise BackupError(f'{folder}: missing backup setup directory')
    setups = {s.stem: read_sync_file(s) for s in _glob(folder, '*.bin')}
    for name, data in setups.items():
        try:
            resolved.graph_offset(resolved.upgrade(data, migrate_retired_pages=True))
        except binary_format.DocumentFormatError as error:
            raise BackupError(f'{folder / name}: {error}') from error
    return setups


def validate_assets(
    directory: Path,
    setups: list[bytes],
    libraries: list[bytes],
    *,
    language_replacements: dict[str, bytes] | None = None,
) -> None:
    """Require every executable document's assets before deployment or conversion."""
    needed: set[str] = set()
    overlay_path = directory / 'device-globals.toml'
    language = (
        device_globals.load_saved(overlay_path, read_sync_file(overlay_path)).language
        if _exists(overlay_path)
        else None
    )
    if language is not None and language != 'en':
        from ..localization.catalogue import inspect

        pack = directory / 'raw/cntrl/languages' / f'{language}.bin'
        replacement = (language_replacements or {}).get(language)
        if replacement is None and _is_file(pack):
            replacement = read_sync_file(pack)
        if replacement is None or inspect(replacement).language != language:
            raise BackupError(
                f'{language}: language pack is absent or invalid in the backup'
            )
    sources: set[str] = set()
    for library in libraries:
        if library:
            sources.update(songs.source_snapshots(library))
            needed.update(
                p for v in songs.asset_references(library).values() for p in v
            )
    for data in setups:
        if (source := source_archive.identifier(data)) is not None:
            sources.add(source)
        source_data = tomlkit.parse(resolved.export(data)).unwrap()
        try:
            settings = models.Setup.model_validate(source_data)
        except ValidationError as error:
            raise binary_format.DocumentFormatError(
                f'invalid compiled setup asset references: {error}'
            ) from error
        needed.update(settings.fonts.values())
        needed.update(settings.splash_movie + settings.idle_movie)
        needed.update(f'midi/{n}' for n in midi_assets.filenames(source_data))
    for source in sources:
        archive = directory / 'raw/cntrl/source' / f'{source}.bin'
        if not _is_file(archive):
            raise BackupError(
                f'{source}: required source archive is absent from the backup'
            )
        content = read_sync_file(archive)
        if sha256(content).hexdigest() != source:
            raise BackupError(f'{source}: source archive checksum mismatch')
        source_archive.read(content)
    with sync_files():
        asset_root = (directory / 'setups').resolve()
    for name in sorted(needed):
        with sync_files():
            path = (asset_root / name).resolve()
        if not path.is_relative_to(asset_root) or not _is_file(path):
            raise BackupError(f'{name}: required asset is absent from the backup')


def check_deployment_space(
    report: storage_info.StorageInfo, lengths: list[int], directories: int
) -> None:
    """Budget staging without counting retained committed files as reclaimable."""
    result = deployment_space_result(report, lengths, directories)
    if result.outcome != Outcome.passed:
        raise BackupError(result.detail)


def deployment_space_result(
    report: storage_info.StorageInfo, lengths: list[int], directories: int
) -> Result:
    key = 'deployment.fits'
    if report.free_bytes is None:
        return Result(
            key=key,
            outcome=Outcome.unknown,
            detail='deployment requires a storage scan with free space',
        )
    unit = report.allocation_unit_bytes
    required = (directories + sum((n + unit - 1) // unit for n in lengths)) * unit
    fits = required <= report.free_bytes
    return Result(
        key=key,
        outcome=Outcome.passed if fits else Outcome.failed,
        detail=f'deployment needs {required} free bytes including staging; '
        + ('' if fits else 'only ')
        + f'{report.free_bytes} are available',
    )


def replacement_languages(directory: Path, packaged: Path) -> dict[str, bytes]:
    """Resolve archived language packs against the destination firmware catalogue."""
    canonical = directory / 'raw/cntrl/languages'
    prefix = persistent_prefix(_read_text(directory / 'status.txt')) or '/cntrl/'
    archived = directory / 'raw' / prefix.lstrip('/') / 'languages'
    installed = {p.stem: p for p in _glob(archived, '*.bin')}
    installed.update({p.stem: p for p in _glob(canonical, '*.bin')})
    replacements: dict[str, bytes] = {}
    for tag, path in installed.items():
        data = read_sync_file(path)
        try:
            pack = catalogue.inspect(data)
        except catalogue.IncompatibleCatalogueError:
            replacement = packaged / path.name
            if not _is_file(replacement):
                raise BackupError(
                    f'{tag}: the firmware export lacks a matching language pack'
                ) from None
            data = read_sync_file(replacement)
            pack = catalogue.inspect(data)
            replacements[tag] = data
        if pack.language != tag:
            raise BackupError(f'{path}: language pack tag differs from filename')
        if path.parent != canonical:
            replacements[tag] = data
    return replacements


def prepare_restore(
    directory: Path,
    destination: Path,
    target: models.Target,
    *,
    packaged_languages: Path | None = None,
) -> Path:
    """Validate a backup and prepare current-format copies, retaining originals."""
    validate_manifest(directory)
    recording_high_water(directory)
    with sync_files():
        source_root = directory.resolve()
        if destination.resolve().is_relative_to(source_root):
            raise BackupError(
                'conversion destination must be outside the original backup'
            )
    setups = read_setup_binaries(directory)
    revisions = read_history_binaries(directory)
    fonts = _read_fonts(directory)
    library = songs.upgrade(
        read_sync_file(directory / 'songs.bin'),
        fonts,
        target=target,
    )
    undo_path = directory / 'songs-undo.bin'
    undo = (
        songs.upgrade(read_sync_file(undo_path), fonts, target=target)
        if _exists(undo_path)
        else b''
    )
    selected = _read_text(directory / 'selected.txt')
    if selected and selected not in setups:
        raise BackupError(f'{selected}: saved selection is absent from the backup')
    upgraded = {
        n: binary_format.wrap(resolved.prepare_restore(d, fonts, target=target))
        for n, d in setups.items()
    }
    revisions = [
        (
            n,
            r,
            binary_format.wrap(resolved.prepare_restore(d, fonts, target=target)),
        )
        for n, r, d in revisions
    ]
    replacements = (
        replacement_languages(directory, packaged_languages)
        if packaged_languages is not None
        else {}
    )
    validate_assets(
        directory,
        [*upgraded.values(), *(d for _, _, d in revisions)],
        [library, undo],
        language_replacements=replacements,
    )
    bundle = b''
    bundle_path = directory / 'bundle.bin'
    if _exists(bundle_path):
        original_bundle = read_sync_file(bundle_path)
        if setup_bundle.unpack(original_bundle) != setups:
            raise BackupError(f'{bundle_path}: bundle and authoritative setups differ')
        core = binary_format.core(original_bundle, binary_format.Kind.bundle)
        if upgraded:
            bundle = setup_bundle.build(
                upgraded,
                {
                    n: tomlkit.parse(resolved.export(d)).unwrap()
                    for n, d in upgraded.items()
                },
                target.memory,
                setup_bundle.HEADER.unpack_from(core)[5],
                previous=original_bundle,
            ).pack()
        else:
            count = setup_bundle.HEADER.unpack_from(core)[2]
            names = [
                setup_bundle.ENTRY.unpack_from(
                    core, setup_bundle.HEADER.size + i * setup_bundle.ENTRY.size
                )[0]
                .split(b'\0')[0]
                .decode('ascii')
                for i in range(count)
            ]
            metadata = (
                binary_format.unpack(
                    original_bundle, binary_format.Kind.bundle
                ).records[1:]
                if original_bundle.startswith(binary_format.MAGIC)
                else []
            )
            bundle = setup_bundle.SetupBundle(
                setups={n: b'' for n in names},
                page_ram2=[0] * count,
                memory=target.memory,
                memory_margin=setup_bundle.HEADER.unpack_from(core)[5],
                metadata=metadata,
            ).pack()
        library = songs.reindex(library, list(upgraded))
        if undo:
            undo = songs.reindex(undo, list(upgraded))
    with sync_files():
        original_paths = [
            p
            for p in sorted(directory.rglob('*'))
            if p.is_file()
            and p.name not in ('conversion.toml', 'conversion-pending.toml')
        ]
    originals = {
        p.relative_to(directory).as_posix(): _checksum(p) for p in original_paths
    }
    _create_directory(destination)
    write_record(destination / 'conversion-pending.toml', {'source': str(source_root)})
    with sync_files():
        shutil.copytree(directory, destination, dirs_exist_ok=True)
    if replacements:
        languages = destination / 'raw/cntrl/languages'
        with sync_files():
            languages.mkdir(parents=True, exist_ok=True)
        for tag, data in replacements.items():
            _write_file(languages / f'{tag}.bin', data)
    _write_file(destination / 'songs.bin', library)
    if bundle:
        _write_file(destination / 'bundle.bin', bundle)
    if undo:
        _write_file(destination / 'songs-undo.bin', undo)
    for name, data in upgraded.items():
        _write_file(destination / 'setups' / f'{name}.bin', data)
        _write_file(
            destination / 'setups' / f'{name}.toml', resolved.export(data).encode()
        )
    manifest: list[dict[str, object]] = []
    for name, revision, data in revisions:
        folder = destination / 'history' / name
        _write_file(folder / f'{revision.number}.bin', data)
        _write_file(folder / f'{revision.number}.toml', resolved.export(data).encode())
        manifest.append(
            revision.model_dump()
            | {
                'name': name,
                'number': str(revision.number),
                'length': len(data),
                'version': compiler_wire.DOCUMENT_VERSION,
            }
        )
    _write_file(
        destination / 'history.toml', tomlkit.dumps({'revisions': manifest}).encode()
    )
    with sync_files():
        converted_paths = [
            p
            for p in sorted(destination.rglob('*'))
            if p.is_file()
            and p.name not in ('conversion.toml', 'conversion-pending.toml')
        ]
    report = Conversion(
        format=binary_format.format_name(binary_format.DEVELOPMENT_FORMAT),
        complete=True,
        files=[
            ConvertedFile(
                path=p.relative_to(destination).as_posix(),
                source_format=artifact_format(directory / p.relative_to(destination))
                if p.relative_to(destination).as_posix() in originals
                else 'generated',
                destination_format=artifact_format(p),
                source_sha256=originals.get(p.relative_to(destination).as_posix(), ''),
                destination_sha256=_checksum(p),
            )
            for p in converted_paths
        ],
    )
    write_record(destination / 'conversion.toml', report.model_dump())
    with sync_files():
        (destination / 'conversion-pending.toml').unlink()
    validate_manifest(destination)
    return destination


def read_history_binaries(directory: Path) -> list[tuple[str, history.Revision, bytes]]:
    path = directory / 'history.toml'
    if not _exists(path):
        return []
    try:
        document = tomlkit.parse(_read_text(path)).unwrap()
    except ParseError as error:
        raise BackupError(f'{path}: {error}') from error
    revisions = document.get('revisions', [])
    if not isinstance(revisions, list):
        raise BackupError('invalid history backup manifest')
    result = []
    for entry in revisions:
        if not isinstance(entry, dict) or 'name' not in entry:
            raise BackupError('invalid history backup entry')
        name = data_files.validate_name(str(entry['name']))
        try:
            revision = history.Revision.model_validate(entry)
        except ValidationError as error:
            raise BackupError(f'{path}: {error}') from error
        data = read_sync_file(directory / 'history' / name / f'{revision.number}.bin')
        if len(data) != revision.length:
            raise BackupError(
                f'{name}/{revision.number}: history backup length differs'
            )
        resolved.graph_offset(resolved.upgrade(data, migrate_retired_pages=True))
        result.append((name, revision, data))
    return result
