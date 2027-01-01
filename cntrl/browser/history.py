"""State revisions and the pedal's independent per-setup snapshots."""

import struct
import sys
import time
from enum import StrEnum, auto
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated
from zipfile import BadZipFile
from zlib import crc32

import tomlkit
import tyro
from pydantic import BaseModel, Field, ValidationError

from . import (
    binary_format,
    data_files,
    device_globals,
    devices,
    display,
    resolved,
    setup_bundle,
    songs,
    storage_info,
    transport,
)
from .usb_frames import Kind


class HistoryError(ValueError):
    """A history action has an invalid input or inaccessible output."""


class Command(StrEnum):
    save = auto()
    download = auto()
    compare = auto()
    restore = auto()
    delete = auto()
    clear = auto()


class History(BaseModel, frozen=True):
    """Save, download, compare, restore or delete whole State revisions on the pedal."""

    port: Path | None = None
    action: Annotated[Command, tyro.conf.Positional]
    revision: int = 0
    label: str = ''
    output: Path | None = None
    yes: bool = False


class Revision(BaseModel, frozen=True):
    number: int = Field(gt=0, lt=2**64 - 1)
    modified: int = Field(ge=0, le=0xFFFFFFFF)
    length: int = Field(ge=116, le=0xFFFFFFFF)
    label: str = ''


def revisions(client: transport.SetupClient, name: str) -> list[Revision]:
    """Read every valid snapshot and its original number, time, and label."""
    encoded = data_files.validate_name(name).encode('ascii').hex()
    before = 2**64 - 1
    result = []
    while True:
        response = client.request(f'CNTRL HISTORY LIST {encoded} {before}')
        if response == 'CNTRL END':
            return result
        fields = response.split()
        if len(fields) != 6 or fields[:2] != ['CNTRL', 'REVISION']:
            raise transport.UsbReplyError(f'invalid revision response: {response}')
        try:
            number, modified, length = map(int, fields[2:5])
            label = '' if fields[5] == '-' else bytes.fromhex(fields[5]).decode('ascii')
        except ValueError as error:
            raise transport.UsbReplyError(
                f'invalid revision response: {response}'
            ) from error
        try:
            revision = Revision(
                number=number, modified=modified, length=length, label=label
            )
        except ValidationError as error:
            raise transport.UsbReplyError(
                f'invalid revision response: {response}'
            ) from error
        if revision.number >= before:
            raise transport.UsbReplyError('invalid revision order')
        result.append(revision)
        before = revision.number


def normalize_revision(name: str, data: bytes) -> tuple[list[str], bytes]:
    """Give a historical graph its own name table, independent of the live bundle."""
    names = {data_files.validate_name(name)}
    source = display.read_source(data, resolved.graph_offset(data))
    metadata = source.get('patch_metadata', {})
    if isinstance(metadata, dict):
        for value in metadata.values():
            if isinstance(value, dict) and isinstance(
                document := value.get('_document'), str
            ):
                names.add(data_files.validate_name(document))
    ordered = sorted(names, key=str.lower)
    return ordered, setup_bundle.reindex({n: data for n in ordered})[name]


def pack_revision(name: str, revision: Revision, data: bytes) -> bytes:
    names, normalized = normalize_revision(name, data)
    table = b''.join(n.encode('ascii').ljust(64, b'\0') for n in names)
    label = (
        data_files.validate_name(revision.label).encode('ascii')
        if revision.label
        else b''
    )
    payload = table + normalized
    header = struct.pack(
        '<4s4I64s',
        b'CREV',
        len(normalized),
        crc32(payload),
        revision.modified,
        len(names),
        label,
    )
    return header + struct.pack('<I', crc32(header)) + payload + b'DONE'


def import_revision(
    client: transport.SetupClient, name: str, revision: Revision, data: bytes
) -> bytes:
    record = pack_revision(name, revision, data)
    encoded = data_files.validate_name(name).encode('ascii').hex()
    response = client.request(
        f'CNTRL HISTORY IMPORT {encoded} {revision.number} '
        f'{len(record)} {crc32(record):08x}'
    )
    if response != 'CNTRL SEND':
        raise transport.UsbReplyError(f'unexpected history import response: {response}')
    for offset in range(0, len(record), client.connection.usb_block_size):
        client.send_data(
            Kind.history, record[offset : offset + client.connection.usb_block_size]
        )
    if (response := client.request('CNTRL HISTORY END')) not in (
        'CNTRL OK',
        'CNTRL EXISTS',
    ):
        raise transport.UsbReplyError(f'unexpected history import response: {response}')
    body = record[88 + struct.unpack_from('<I', record, 16)[0] * 64 : -4]
    if client.download(name, revision.number) != body:
        raise transport.UsbReplyError(
            f'{name}/{revision.number}: restored history differs'
        )
    return body


def reserved_numbers(directory: Path) -> list[tuple[str, int]]:
    """Recover empty and populated revision directories recorded by the card scan."""
    from .backups import persistent_prefix
    from .setup_sync_store import parse_record, read_sync_file, sync_files

    path = directory / 'storage.toml'
    status = directory / 'status.txt'
    with sync_files():
        if not path.exists():
            return []
        has_status = status.exists()
    report = parse_record(path, read_sync_file(path)).unwrap()
    try:
        prefix = (
            persistent_prefix(read_sync_file(status).decode()) if has_status else ''
        )
    except UnicodeDecodeError as error:
        raise HistoryError(f'{status}: {error}') from error
    result: set[tuple[str, int]] = set()
    for entry in report.get('entries', []):
        if not isinstance(entry, dict) or not entry.get('directory'):
            continue
        value = str(entry['path'])
        if prefix:
            if not value.startswith(prefix):
                continue
            value = '/cntrl/' + value[len(prefix) :]
        parts = value.split('/')
        if len(parts) != 5 or parts[:3] != ['', 'cntrl', 'history']:
            continue
        if len(parts[4]) != 16 or any(
            c not in '0123456789abcdefABCDEF' for c in parts[4]
        ):
            continue
        number = int(parts[4], 16)
        if 0 < number < 2**64 - 1:
            result.add((data_files.validate_name(parts[3]), number))
    return sorted(result, key=lambda r: (r[0].lower(), r[1]))


class Change(BaseModel, frozen=True):
    path: str
    before: object
    after: object


def setup_document(data: bytes) -> dict[str, object]:
    try:
        return tomlkit.parse(resolved.export(data)).unwrap()
    except binary_format.DocumentFormatError as error:
        raise HistoryError(f'cannot decode setup for comparison: {error}') from error


def differences(first: object, second: object) -> list[Change]:
    result: list[Change] = []

    def visit(path: str, old: object, new: object) -> None:
        if isinstance(old, dict) and isinstance(new, dict):
            for k in sorted(old.keys() | new.keys()):
                if k not in old or k not in new:
                    result.append(
                        Change(
                            path=f'{path}.{k}'.lstrip('.'),
                            before=old.get(k),
                            after=new.get(k),
                        )
                    )
                else:
                    visit(f'{path}.{k}', old[k], new[k])
        elif isinstance(old, list) and isinstance(new, list):
            for i in range(max(len(old), len(new))):
                if i >= len(old) or i >= len(new):
                    result.append(
                        Change(
                            path=f'{path}[{i}]'.lstrip('.'),
                            before=old[i] if i < len(old) else None,
                            after=new[i] if i < len(new) else None,
                        )
                    )
                else:
                    visit(f'{path}[{i}]', old[i], new[i])
        elif type(old) is not type(new) or old != new:
            result.append(Change(path=path.lstrip('.'), before=old, after=new))

    visit('', first, second)
    return result


def revision_number(path: Path) -> int:
    if (
        path.suffix != '.rev'
        or len(path.stem) != 16
        or any(c not in '0123456789abcdef' for c in path.stem)
    ):
        raise HistoryError(f'{path}: invalid State revision filename')
    number = int(path.stem, 16)
    if not 0 < number < 2**64 - 1:
        raise HistoryError('revision out of range')
    return number


def revision_files(report: storage_info.StorageInfo) -> list[storage_info.CardEntry]:
    return [
        e
        for e in report.entries
        if not e.directory
        and (path := Path(e.path)).parent.as_posix() == '/cntrl/revisions'
        and path.suffix == '.rev'
        and not path.name.startswith('.cntrl-')
    ]


def state_revisions(client: transport.SetupClient) -> list[Revision]:
    client.ok('CNTRL SOURCE REVISIONS')
    result = []
    for entry in revision_files(storage_info.scan(client)):
        path = Path(entry.path)
        number = revision_number(path)
        encoded = path.name.encode('ascii').hex()
        header = bytearray()
        while len(header) < HEADER.size:
            chunk = client.request_data(f'CNTRL SOURCE READ {encoded} {len(header)}')
            if not chunk:
                raise HistoryError(f'Truncated State revision {number}')
            header.extend(chunk)
        revision = metadata(number, header)
        if revision.length + HEADER.size + 32 != entry.size_bytes:
            raise HistoryError(f'State revision {number} has the wrong length')
        result.append(revision)
    return sorted(result, key=lambda r: r.number, reverse=True)


def metadata(number: int, data: bytes | bytearray) -> Revision:
    if len(data) < HEADER.size:
        raise HistoryError(f'Truncated State revision {number}')
    magic, saved, modified, length, label = HEADER.unpack_from(data)
    if magic != b'CST1' or saved != number:
        raise HistoryError(f'Invalid State revision {number}')
    try:
        text = label.rstrip(b'\0').decode('ascii')
        return Revision(
            number=number,
            modified=modified,
            length=length,
            label=data_files.validate_name(text) if text else '',
        )
    except ValueError as error:
        raise HistoryError(f'Invalid State revision {number}: {error}') from error


def unpack_state(number: int, data: bytes) -> bytes:
    revision = metadata(number, data)
    archive = data[HEADER.size : -32]
    if revision.length != len(archive) or sha256(data[:-32]).digest() != data[-32:]:
        raise HistoryError(f'State revision {number} failed verification')
    return archive


def save_state(
    client: transport.SetupClient, port: Path, folder: Path, label: str
) -> None:
    from . import backups, project_copy, zip_backup

    entries = state_revisions(client)
    number = entries[0].number + 1 if entries else 1
    snapshot = folder / 'snapshot'
    path = folder / 'state.zip'
    before = project_copy.Image.read(client)
    backups.backup_pedal(
        snapshot,
        port,
        client.connection,
        snapshot=True,
        include_sources=True,
        include_revisions=False,
    )
    zip_backup.write_archive(path, snapshot)
    zip_backup.verify_archive(path)
    if before != project_copy.Image.read(
        client
    ) or before != project_copy.Image.from_snapshot(snapshot):
        raise HistoryError('Pedal changed while saving the State. Try again.')
    archive = path.read_bytes()
    revision = Revision(
        number=number, modified=int(time.time()), length=len(archive), label=label
    )
    record = (
        HEADER.pack(
            b'CST1', number, revision.modified, revision.length, label.encode('ascii')
        )
        + archive
    )
    client.copy_revision(number, record + sha256(record).digest())
    print(f'Saved State revision {number} {label}'.rstrip())


def compare_state(client: transport.SetupClient, snapshot: Path) -> list[Change]:
    from . import project_copy

    current = project_copy.Image.read(client)
    saved = project_copy.Image.from_snapshot(snapshot)

    def document(image: project_copy.Image) -> dict[str, object]:
        return {
            'current': image.selected,
            'setup': {n: setup_document(d) for n, d in image.setups.items()},
            'song_library': songs.decode(image.library).model_dump(
                mode='json', exclude_none=True
            ),
            'device': tomlkit.parse(
                device_globals.dump(image.preferences).decode()
            ).unwrap(),
        }

    return differences(document(current), document(saved))


def run(command: History) -> None:
    from ..firmware.distribution import controller_directory
    from . import backups, zip_backup

    action = command.action
    number = command.revision
    if not 0 <= number < 2**64 - 1:
        raise HistoryError('revision out of range')
    if action not in ('save', 'clear') and not number:
        raise HistoryError('choose --revision')
    if action in ('save', 'clear') and number:
        raise HistoryError(f'{action} does not accept --revision')
    if command.yes and action not in ('delete', 'clear', 'restore'):
        raise HistoryError('--yes is only for restore, delete or clear')
    if command.label:
        if action != 'save':
            raise HistoryError('--label requires save')
        data_files.validate_name(command.label)
    if action == 'download' and command.output is None:
        raise HistoryError('download requires --output FILE.zip')
    if command.output and (
        action != 'download' or command.output.suffix.lower() != '.zip'
    ):
        raise HistoryError('Use --output FILE.zip with download')
    if action in ('restore', 'delete', 'clear') and not command.yes:
        operation = 'restore' if action == 'restore' else 'deletion'
        if not sys.stdin.isatty():
            raise HistoryError(f'{operation} requires confirmation or --yes')
        prompt = {
            'restore': f'Replace the entire pedal State with revision {number}?',
            'delete': f'Delete State revision {number}?',
            'clear': 'Delete all State revisions from the pedal?',
        }
        try:
            answer = input(prompt[action] + ' [y/N] ')
        except EOFError as error:
            raise HistoryError(
                f'Input ended; history {operation} cancelled.'
            ) from error
        if answer.lower() not in ('y', 'yes'):
            raise HistoryError(f'History {operation} cancelled.')
    port = devices.select_port(command.port)
    try:
        with (
            transport.SerialConnection(port) as connection,
            TemporaryDirectory() as working,
        ):
            client = transport.SetupClient(connection)
            folder = Path(working)
            if action == 'save':
                save_state(client, port, folder, command.label)
                return
            if action in ('delete', 'clear'):
                numbers = (
                    [number] if number else [r.number for r in state_revisions(client)]
                )
                for n in numbers:
                    encoded = f'{n:016x}.rev'.encode('ascii').hex()
                    client.ok(f'CNTRL SOURCE DELETE {encoded}')
                return
            path = folder / 'state.zip'
            archive = unpack_state(number, client.download_revision(number))
            path.write_bytes(archive)
            contents = zip_backup.verify_archive(path)
            if action == 'download':
                assert command.output is not None
                with command.output.open('xb') as file:
                    file.write(archive)
                return
            model = zip_backup.controller(client.request('CNTRL STATUS'))
            if model != contents.controller:
                raise HistoryError(
                    f'Revision is for {contents.controller}, pedal is {model}'
                )
            snapshot = folder / 'snapshot'
            zip_backup.read_archive(path, snapshot)
            if action == 'compare':
                for change in compare_state(client, snapshot):
                    print(f'{change.path}: {change.before!r} -> {change.after!r}')
                return
            target = backups.read_target(controller_directory(model) / 'target.toml')
            backups.restore_setups(
                snapshot, port, target, connection=connection, snapshot=True
            )
            if compare_state(client, snapshot):
                raise HistoryError('Restored State differs from the saved revision')
            print(f'Restored State revision {number}')
    except (OSError, BadZipFile) as error:
        raise HistoryError(str(error)) from error


HEADER = struct.Struct('<4sQII64s')
