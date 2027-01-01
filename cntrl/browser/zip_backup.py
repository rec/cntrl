"""ZIP snapshots of user-managed settings and performance data."""

import os
from pathlib import Path, PurePosixPath
from shutil import copyfileobj
from tempfile import TemporaryDirectory
from typing import Annotated
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

import tyro
from pydantic import BaseModel

from ..firmware.distribution import controller_directory
from . import backups, devices, source_archive, transport
from .setup_sync_store import parse_record, read_sync_file


class BackupOptions(BaseModel, frozen=True):
    """Options shared by backup creation and factory archive."""

    file: Annotated[Path | None, tyro.conf.Positional] = None
    """ZIP file. Omit to open a file dialog."""
    port: Path | None = None
    """Select the pedal automatically unless a serial port is supplied."""
    include_sources: Annotated[bool, tyro.conf.arg(name='copy')] = False
    """Include original source files captured when copying setups."""


class ZipBackup(BackupOptions, frozen=True):
    """Save user settings and performance data to a new ZIP or restore a snapshot."""

    restore: bool = False
    """Restore the snapshot from an existing ZIP."""
    set_starts: bool = False
    """Restore the archived startup count explicitly."""


class Backup(ZipBackup, frozen=True):
    """Create, restore, verify or recover a pedal backup."""

    directory: Path | None = None
    """Create a directory backup instead of a ZIP archive."""
    command: Annotated[
        Annotated[
            backups.Restore, tyro.conf.subcommand(name='restore', prefix_name=False)
        ]
        | Annotated[
            backups.Verify, tyro.conf.subcommand(name='verify', prefix_name=False)
        ]
        | Annotated[
            backups.Convert, tyro.conf.subcommand(name='convert', prefix_name=False)
        ]
        | Annotated[
            backups.Recover, tyro.conf.subcommand(name='recover', prefix_name=False)
        ]
        | None,
        tyro.conf.DisallowNone,
    ] = None


class BackupContents(BaseModel, frozen=True):
    controller: str
    setups: list[str]
    device_preferences: bool


def run_backup(options: Backup) -> None:
    command = options.command
    if command is not None:
        if (
            options.file
            or options.restore
            or options.directory
            or options.include_sources
            or options.set_starts
            or options.port
        ):
            raise backups.BackupError(
                'Pass directory backup options after the subcommand.'
            )
        backups.run(command)
    elif options.directory is not None:
        if (
            options.file
            or options.restore
            or options.set_starts
            or options.include_sources
        ):
            raise backups.BackupError(
                '--directory cannot be combined with ZIP backup options'
            )
        backups.backup_pedal(options.directory, devices.select_port(options.port))
    else:
        run(options)


def run(command: ZipBackup) -> None:
    if command.include_sources and command.restore:
        raise backups.BackupError('--copy is only available when creating a backup')
    if command.set_starts and not command.restore:
        raise backups.BackupError('--set-starts requires --restore')
    path = command.file if command.file is not None else choose_file(command.restore)
    if path is None:
        return
    if path.suffix.lower() != '.zip':
        raise backups.BackupError(f'{path}: expected a .zip file')
    if not command.restore:
        save_backup(path, command.port, include_sources=command.include_sources)
        return
    try:
        with TemporaryDirectory(prefix='cntrl-backup-') as working:
            snapshot = Path(working) / 'snapshot'
            read_archive(path, snapshot)
            starts = backups.saved_starts(snapshot) if command.set_starts else None
            if starts == 0:
                raise backups.BackupError('the ZIP has no startup count to restore')
            saved_model = controller(read_sync_file(snapshot / 'status.txt').decode())
            port = devices.select_port(command.port)
            with transport.SerialConnection(port) as connection:
                live_model = controller(
                    transport.SetupClient(connection).request('CNTRL STATUS')
                )
                if live_model != saved_model:
                    raise backups.BackupError(
                        f'backup is for {saved_model}, pedal is {live_model}'
                    )
                target = backups.read_target(
                    controller_directory(live_model) / 'target.toml'
                )
                backups.restore_setups(
                    snapshot,
                    port,
                    target,
                    connection=connection,
                    snapshot=True,
                    starts=starts,
                )
            print(f'Restored {path}')
    except (OSError, BadZipFile) as error:
        raise backups.BackupError(str(error)) from error


def save_backup(
    path: Path,
    port: Path | None,
    *,
    include_sources: bool,
    connection: transport.SerialConnection | None = None,
) -> None:
    if path.suffix.lower() != '.zip':
        raise backups.BackupError(f'{path}: expected a .zip file')
    if path.exists():
        raise backups.BackupError(f'{path}: backup already exists')
    port = devices.select_port(port)
    try:
        with TemporaryDirectory(prefix='cntrl-backup-') as working:
            snapshot = Path(working) / 'snapshot'
            backups.backup_pedal(
                snapshot,
                port,
                connection,
                snapshot=True,
                include_sources=include_sources,
            )
            write_archive(path, snapshot)
    except (OSError, BadZipFile) as error:
        raise backups.BackupError(str(error)) from error
    print(f'Backup saved to {path}')


def verify_archive(path: Path) -> BackupContents:
    try:
        with TemporaryDirectory(prefix='cntrl-verify-backup-') as working:
            directory = Path(working)
            read_archive(path, directory)
            model = controller(read_sync_file(directory / 'status.txt').decode())
            target = backups.read_target(controller_directory(model) / 'target.toml')
            data = backups.load_restore_data(directory, target, zip_snapshot=True)
            return BackupContents(
                controller=model,
                setups=sorted(data.setups),
                device_preferences=data.preferences is not None,
            )
    except (OSError, BadZipFile) as error:
        raise backups.BackupError(str(error)) from error


def choose_file(restore: bool) -> Path | None:
    try:
        from PySide6.QtWidgets import QApplication, QFileDialog
    except ImportError as error:
        raise backups.BackupError(
            'the file dialog requires the emulator extra. '
            'Supply a ZIP path to use the CLI directly.'
        ) from error

    app = QApplication.instance() or QApplication([])
    if restore:
        name, _ = QFileDialog.getOpenFileName(
            None, 'Restore pedal backup', '', 'ZIP files (*.zip)'
        )
    else:
        name, _ = QFileDialog.getSaveFileName(
            None,
            'Save pedal backup',
            '',
            'ZIP files (*.zip)',
            options=QFileDialog.Option.DontConfirmOverwrite,
        )
        if name and not Path(name).suffix:
            name += '.zip'
    app.quit()
    return Path(name) if name else None


def controller(status: str) -> str:
    for field in status.split():
        if field.startswith('model='):
            return field.removeprefix('model=')
    raise backups.BackupError('device status does not identify a controller model')


def write_archive(path: Path, directory: Path) -> None:
    backups.validate_manifest(directory)
    with path.open('xb') as output:
        complete = False
        try:
            with ZipFile(output, 'w', compression=ZIP_DEFLATED) as archive:
                for file in sorted(directory.rglob('*')):
                    if file.is_file():
                        name = file.relative_to(directory).as_posix()
                        if not archive_member(name):
                            raise backups.BackupError(
                                f'{name}: unexpected snapshot file'
                            )
                        archive.write(file, name)
            output.flush()
            os.fsync(output.fileno())
            if os.name == 'posix':
                parent = os.open(path.parent, os.O_RDONLY)
                try:
                    os.fsync(parent)
                finally:
                    os.close(parent)
            complete = True
        finally:
            if not complete:
                output.close()
                path.unlink()


def read_archive(path: Path, directory: Path) -> None:
    with ZipFile(path) as archive:
        seen: set[str] = set()
        for member in archive.infolist():
            name = member.filename
            if not archive_member(name) or name.casefold() in seen:
                raise backups.BackupError(f'{name}: unexpected or duplicate ZIP entry')
            seen.add(name.casefold())
            output = directory.joinpath(*PurePosixPath(name).parts)
            output.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member) as source, output.open('xb') as destination:
                copyfileobj(source, destination)
            if name.startswith('raw/cntrl/source/'):
                manifest, _ = source_archive.read(read_sync_file(output))
                if any(Path(n).suffix.lower() == '.hex' for n in manifest.files):
                    raise backups.BackupError(
                        f'{name}: source archive contains a .hex file'
                    )
    # Empty setup collections have no file entries in the ZIP.
    (directory / 'setups').mkdir(exist_ok=True)
    if 'backup.toml' not in seen or not (directory / 'backup.toml').is_file():
        raise backups.BackupError('missing ZIP backup manifest')
    record = directory / 'backup.toml'
    manifest = backups.BackupManifest.model_validate(
        parse_record(record, read_sync_file(record)).unwrap()
    )
    if {r.path for r in manifest.files} != set(archive.namelist()) - {'backup.toml'}:
        raise backups.BackupError('ZIP contents differ from the backup manifest')
    backups.validate_manifest(directory)


def archive_member(name: str) -> bool:
    parts = name.split('/')
    extension = PurePosixPath(name).suffix.lower()
    if extension == '.hex' or any(
        p in ('', '.', '..') or '\\' in p or ':' in p for p in parts
    ):
        return False
    return (
        name in SNAPSHOT_FILES
        or (
            len(parts) == 4
            and parts[:3] == ['raw', 'cntrl', 'revisions']
            and extension == '.rev'
        )
        or (len(parts) == 2 and parts[0] == 'setups' and name.endswith('.bin'))
        or (len(parts) == 3 and parts[0] == 'history' and name.endswith('.bin'))
        or (len(parts) == 3 and parts[:2] == ['setups', 'midi'])
        or (len(parts) == 3 and (parts[0], parts[1], extension) in SETUP_ASSETS)
        or (
            len(parts) == 4
            and parts[:2] == ['raw', 'cntrl']
            and parts[2] in ('languages', 'source')
            and name.endswith('.bin')
        )
    )


SNAPSHOT_FILES = {
    'backup.toml',
    'bundle.bin',
    'device-globals.toml',
    'history.toml',
    'selected.txt',
    'songs.bin',
    'songs-undo.bin',
    'starts.toml',
    'status.txt',
    'storage.toml',
}
SETUP_ASSETS = {
    ('setups', 'fonts', '.cfont'),
    ('setups', 'movies', '.cnsa'),
}
