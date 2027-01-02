"""Whole-State revision commands and the firmware snapshot format."""

import re
import struct
import sys
import time
from enum import StrEnum, auto
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated
from zlib import crc32

import tomlkit
import tyro
from pydantic import BaseModel, Field, ValidationError

from . import (
    binary_format,
    data_files,
    device_globals,
    device_settings,
    devices,
    global_overlay,
    resolved,
    setup_bundle,
    songs,
    source_archive,
    storage_info,
    transport,
)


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
    length: int = Field(ge=0, le=0xFFFFFFFF)
    label: str = ''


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
        and (path := Path(e.path)).parent.as_posix() == '/cntrl/states'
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
        if revision.length + HEADER.size + FOOTER.size != entry.size_bytes:
            raise HistoryError(f'State revision {number} has the wrong length')
        result.append(revision)
    return sorted(result, key=lambda r: r.number, reverse=True)


def metadata(number: int, data: bytes | bytearray) -> Revision:
    if len(data) < HEADER.size:
        raise HistoryError(f'Truncated State revision {number}')
    magic, saved, modified, length, label = HEADER.unpack_from(data)
    if magic != b'CST2' or saved != number:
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


def run(command: History) -> None:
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
        with transport.SerialConnection(port) as connection:
            client = transport.SetupClient(connection)
            if action == 'save':
                label = command.label.encode('ascii').hex() or '-'
                response = client.request(
                    f'CNTRL HISTORY SAVE {int(time.time())} {label}'
                )
                parts = response.split()
                try:
                    if parts[:2] != ['CNTRL', 'SAVED'] or len(parts) != 3:
                        raise ValueError(response)
                    saved = int(parts[2])
                    if not 0 < saved < 2**64 - 1:
                        raise ValueError(response)
                except ValueError as error:
                    raise transport.UsbReplyError(
                        f'invalid State revision response: {response}'
                    ) from error
                print(f'Saved State revision {saved} {command.label}'.rstrip())
                return
            if action == 'restore':
                client.ok(f'CNTRL HISTORY RESTORE {number}')
                print(f'Restored State revision {number}')
                return
            if action in ('delete', 'clear'):
                client.ok(f'CNTRL HISTORY DELETE {number}')
                return
            snapshot = captured_state(number, client.download_revision(number))
            if action == 'compare':
                for change in compare_state(client, snapshot):
                    print(f'{change.path}: {change.before!r} -> {change.after!r}')
                return
            assert command.output is not None
            download_archive(client, snapshot, command.output)
    except OSError as error:
        raise HistoryError(str(error)) from error


def unpack_state(number: int, data: bytes) -> dict[str, bytes]:
    revision = metadata(number, data)
    end = len(data) - FOOTER.size
    if end - HEADER.size != revision.length:
        raise HistoryError(f'State revision {number} failed verification')
    checksum, marker = FOOTER.unpack_from(data, end)
    if marker != b'DONE' or crc32(memoryview(data)[:end]) != checksum:
        raise HistoryError(f'State revision {number} failed verification')
    entries = {}
    offset = HEADER.size
    while offset < end:
        if end - offset < ENTRY.size:
            raise HistoryError(f'Truncated file header in State revision {number}')
        name, length = ENTRY.unpack_from(data, offset)
        offset += ENTRY.size
        path = zero_terminated(name, 'ascii')
        if (
            path not in STATE_JOURNALS
            and (not LANGUAGE_PATH.fullmatch(path) or len(Path(path).stem) > 15)
            or path in entries
            or not 0 < length <= end - offset
        ):
            raise HistoryError(f'{path!r}: invalid file in State revision {number}')
        entries[path] = data[offset : offset + length]
        offset += length
    return entries


class CapturedState(BaseModel, frozen=True):
    """The logical State recovered from a firmware revision."""

    bundle: bytes
    setups: dict[str, bytes]
    selected: str
    library: bytes
    undo: bytes
    preferences: global_overlay.Overlay
    languages: dict[str, bytes]

    def source_snapshots(self) -> set[str]:
        sources = {
            snapshot
            for data in self.setups.values()
            if (snapshot := source_archive.identifier(data)) is not None
        }
        for library in (self.library, self.undo):
            if library:
                sources.update(songs.source_snapshots(library))
        return sources


def captured_state(number: int, data: bytes) -> CapturedState:
    files = unpack_state(number, data)
    bundle_record = latest_record(files, '/cntrl/setups/bundle', 2, b'CNST', 96)
    bundle = bundle_record[96:-4] if bundle_record else b''
    setups = setup_bundle.unpack(bundle) if bundle else {}
    selection = latest_record(files, '/cntrl/selection', 2, b'CSEL', 84)
    selected = zero_terminated(selection[8:72], 'ascii') if selection else ''
    if selected and selected not in setups:
        raise HistoryError(
            f'Selected setup {selected!r} is absent from revision {number}'
        )
    if not selection and setups:
        selected = min(setups, key=str.casefold)
    library_record = latest_record(files, '/cntrl/songs', 3, b'CSG8', 24)
    library = library_record[24:-4] if library_record else songs.encode(songs.Library())
    undo = b''
    if library_record and (previous := struct.unpack_from('<I', library_record, 16)[0]):
        for i in range(3):
            candidate = files.get(f'/cntrl/songs/{i}.bin', b'')
            if (
                valid_record(candidate, b'CSG8', 24)
                and generation(candidate) == previous
            ):
                undo = candidate[24:-4]
                break
    preferences = global_preferences(files)
    # A power interruption can leave a valid startup-set rename in the journal
    # without its corresponding global settings commit.
    if preferences.startup_set and library_record:
        library_crc = struct.unpack_from('<I', library_record, 12)[0]
        names = {s.name for s in songs.decode(library).setlists}
        for i in range(2):
            rename = files.get(f'/cntrl/global/startup-rename-{i}.bin', b'')
            if (
                preferences.startup_set in names
                or len(rename) != 144
                or rename[:4] != b'CSR1'
                or crc32(rename[:140]) != struct.unpack_from('<I', rename, 140)[0]
            ):
                continue
            sequence, checksum = struct.unpack_from('<II', rename, 4)
            old = zero_terminated(rename[12:76], 'ascii')
            new = zero_terminated(rename[76:140], 'ascii')
            if (
                generation(library_record) > sequence
                and preferences.startup_set == old
                and new in names
            ):
                preferences = preferences.model_copy(update={'startup_set': new})
            elif (
                library_crc == checksum
                and preferences.startup_set == new
                and old in names
            ):
                preferences = preferences.model_copy(update={'startup_set': old})
    languages = {
        Path(path).stem: pack
        for path, pack in files.items()
        if path.startswith('/cntrl/languages/')
    }
    return CapturedState(
        bundle=bundle,
        setups=setups,
        selected=selected,
        library=library,
        undo=undo,
        preferences=preferences,
        languages=languages,
    )


def zero_terminated(data: bytes, encoding: str) -> str:
    text, separator, rest = data.partition(b'\0')
    try:
        if not separator or any(rest):
            raise ValueError('invalid padding')
        return text.decode(encoding)
    except ValueError as error:
        raise HistoryError(f'Invalid text in State revision: {error}') from error


def generation(record: bytes) -> int:
    return struct.unpack_from('<I', record, 4)[0]


def valid_record(record: bytes, magic: bytes, header_size: int) -> bool:
    if len(record) < header_size or record[:4] != magic or record[-4:] != b'DONE':
        return False
    if magic == b'CSEL':
        return (
            len(record) == header_size
            and record[72:76] == bytes(4)
            and crc32(record[:76]) == struct.unpack_from('<I', record, 76)[0]
        )
    length, checksum = struct.unpack_from('<II', record, 8)
    return (
        len(record) == header_size + length + 4
        and crc32(record[: header_size - 4])
        == struct.unpack_from('<I', record, header_size - 4)[0]
        and crc32(record[header_size:-4]) == checksum
    )


def latest_record(
    files: dict[str, bytes], directory: str, slots: int, magic: bytes, header_size: int
) -> bytes:
    latest = b''
    present = False
    for i in range(slots):
        path = f'{directory}/{i}.bin'
        if path not in files:
            continue
        present = True
        record = files[path]
        if valid_record(record, magic, header_size) and (
            not latest or 0 < (generation(record) - generation(latest)) % 2**32 < 2**31
        ):
            latest = record
    if present and not latest:
        raise HistoryError(f'{directory}: no valid record in State revision')
    return latest


def global_preferences(files: dict[str, bytes]) -> global_overlay.Overlay:
    values_count = len(device_settings.SETTINGS)
    prefix = struct.Struct(f'<4sIIQ{values_count}I')
    latest = 0
    values = None
    present = False
    for i in range(2):
        record = files.get(f'/cntrl/global/{i}.bin')
        if record is None:
            continue
        present = True
        if (
            len(record) < prefix.size + FOOTER.size
            or record[:4] != b'CGLO'
            or record[-4:] != b'DONE'
            or crc32(record[: -FOOTER.size])
            != struct.unpack_from('<I', record, len(record) - FOOTER.size)[0]
        ):
            continue
        _, version, sequence, known, *settings = prefix.unpack_from(record)
        extensions = {1: 0, 2: 16, 3: 80, 4: 208}.get(version)
        if (
            extensions is None
            or len(record) != prefix.size + extensions + FOOTER.size
            or sequence <= latest
            or known >> values_count
            or any(
                raw for field, raw in enumerate(settings) if not known & (1 << field)
            )
        ):
            continue
        start = prefix.size
        try:
            values = global_overlay.Overlay(
                values={
                    field: raw
                    for field, raw in enumerate(settings)
                    if known & (1 << field)
                },
                language=(zero_terminated(record[start : start + 16], 'ascii') or None)
                if version >= 2
                else None,
                startup_set=(
                    zero_terminated(record[start + 16 : start + 80], 'ascii') or None
                )
                if version >= 3
                else None,
                name_and_contact=(
                    zero_terminated(record[start + 80 : start + 208], 'utf-8') or None
                )
                if version >= 4
                else None,
            )
        except (HistoryError, ValidationError):
            continue
        latest = sequence
    if present and values is None:
        raise HistoryError('No valid device settings record in State revision')
    return values or global_overlay.Overlay()


def compare_state(
    client: transport.SetupClient, snapshot: CapturedState
) -> list[Change]:
    from . import project_copy

    current = project_copy.Image.read(client)

    def document(image: project_copy.Image | CapturedState) -> dict[str, object]:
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

    return differences(document(current), document(snapshot))


def download_archive(
    client: transport.SetupClient, snapshot: CapturedState, output: Path
) -> None:
    from ..firmware.distribution import controller_directory
    from . import backups, zip_backup

    status = client.request('CNTRL STATUS')
    model = zip_backup.controller(status)
    target = backups.read_target(controller_directory(model) / 'target.toml')
    with TemporaryDirectory() as working:
        folder = Path(working)
        backups.write_revision_snapshot(client, snapshot, status, folder)
        backups.load_restore_data(folder, target, zip_snapshot=True)
        zip_backup.write_archive(output, folder)


HEADER = struct.Struct('<4sQII64s')
ENTRY = struct.Struct('<64sI')
FOOTER = struct.Struct('<I4s')
STATE_JOURNALS = {
    f'/cntrl/{directory}/{slot}.bin'
    for directory, count in (
        ('setups/bundle', 2),
        ('selection', 2),
        ('songs', 3),
        ('global', 2),
    )
    for slot in range(count)
} | {f'/cntrl/global/startup-rename-{i}.bin' for i in range(2)}
LANGUAGE_PATH = re.compile(r'/cntrl/languages/[a-z]{2,3}(?:-[a-zA-Z0-9]{2,8})*\.bin')
