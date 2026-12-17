"""Read storage capacity, optional implementation details, and directory entries."""

import sys
from collections.abc import Callable
from pathlib import Path

import tomlkit
import tyro
from pydantic import BaseModel, Field

from . import devices
from .transport import SerialConnection, SetupClient, UsbReplyError


class Options(BaseModel, frozen=True):
    port: Path | None = None
    output: Path | None = None


class CardEntry(BaseModel, frozen=True):
    path: str
    directory: bool
    size_bytes: int
    estimated_allocation_bytes: int


class DirectoryTotal(BaseModel, frozen=True):
    path: str
    files: int
    size_bytes: int
    estimated_allocation_bytes: int


class StorageInfo(BaseModel, frozen=True):
    capacity_bytes: int
    allocation_unit_bytes: int
    usable_bytes: int
    free_bytes: int | None
    used_bytes: int | None
    details: dict[str, str] = Field(default_factory=dict)
    files_bytes: int = 0
    estimated_file_allocation_bytes: int = 0
    other_allocation_bytes: int = 0
    directories: list[DirectoryTotal] = Field(default_factory=list)
    entries: list[CardEntry] = Field(default_factory=list)


def parse_storage_info(response: str) -> StorageInfo:
    fields = response.split()
    if len(fields) != 6 or fields[:2] != ['CNTRL', 'STORAGE']:
        raise UsbReplyError(response)
    capacity, usable, free, unit = fields[2:]
    try:
        capacity, usable, unit = int(capacity), int(usable), int(unit)
        available = None if free == '-' else int(free)
    except ValueError as error:
        raise UsbReplyError(response) from error
    if not 0 <= usable <= capacity or unit <= 0:
        raise UsbReplyError('Invalid storage capacity or allocation unit')
    if available is not None and not 0 <= available <= usable:
        raise UsbReplyError('Invalid free byte count')
    return StorageInfo(
        capacity_bytes=capacity,
        allocation_unit_bytes=unit,
        usable_bytes=usable,
        free_bytes=available,
        used_bytes=None if available is None else usable - available,
    )


def read_storage_report(read_line: Callable[[], str]) -> StorageInfo:
    info = parse_storage_info(read_line())
    paths: dict[int, str] = {0: ''}
    totals: dict[str, list[int]] = {'/': [0, 0, 0]}
    entries: list[CardEntry] = []
    details: dict[str, str] = {}
    unit = info.allocation_unit_bytes
    while True:
        response = read_line()
        if response == f'CNTRL STORAGE END {len(entries)}':
            break
        fields = response.split()
        if len(fields) == 4 and fields[:2] == ['CNTRL', 'DETAIL']:
            try:
                key, value = (bytes.fromhex(x).decode('utf-8') for x in fields[2:])
            except ValueError as error:
                raise UsbReplyError('Invalid storage detail') from error
            if entries or not key or key in details:
                raise UsbReplyError('Invalid storage detail order or duplicate key')
            details[key] = value
            continue
        if len(fields) != 7 or fields[:2] != ['CNTRL', 'ENTRY']:
            raise UsbReplyError(response)
        identifier, parent, kind, size, encoded = fields[2:]
        try:
            index, parent_index = int(identifier), int(parent)
            length = int(size, 16)
            name = bytes.fromhex(encoded).decode('utf-8')
        except ValueError as error:
            raise UsbReplyError('Invalid directory entry') from error
        if index != len(entries) + 1 or parent_index not in paths:
            raise UsbReplyError('Invalid directory listing order')
        if not name or name in ('.', '..') or '/' in name or kind not in ('D', 'F'):
            raise UsbReplyError('Invalid directory entry')
        path = paths[parent_index] + '/' + name
        allocation = ((length + unit - 1) // unit) * unit
        entries.append(
            CardEntry(
                path=path,
                directory=kind == 'D',
                size_bytes=length,
                estimated_allocation_bytes=allocation,
            )
        )
        if kind == 'D':
            paths[index] = path
            totals[path] = [0, 0, 0]
        else:
            directory = paths[parent_index]
            while True:
                total = totals[directory or '/']
                total[0] += 1
                total[1] += length
                total[2] += allocation
                if not directory:
                    break
                directory = directory.rsplit('/', 1)[0]
    total = totals['/']
    return info.model_copy(
        update={
            'details': details,
            'entries': sorted(entries, key=lambda e: e.path),
            'directories': [
                DirectoryTotal(
                    path=p, files=t[0], size_bytes=t[1], estimated_allocation_bytes=t[2]
                )
                for p, t in sorted(totals.items(), key=lambda t: -t[1][2])
            ],
            'files_bytes': total[1],
            'estimated_file_allocation_bytes': total[2],
            'other_allocation_bytes': (info.used_bytes or 0) - total[2],
        }
    )


def scan(client: SetupClient) -> StorageInfo:
    command = 'CNTRL STORAGE SCAN'

    def next_line() -> str:
        nonlocal command
        response = client.request(command)
        command = 'CNTRL STORAGE NEXT'
        return response

    return read_storage_report(next_line)


def query_storage_info(port: Path) -> StorageInfo:
    with SerialConnection(port) as connection:
        return scan(SetupClient(connection))


def main() -> None:
    options = tyro.cli(Options, prog='python -m cntrl.browser.storage_info')
    try:
        result = query_storage_info(devices.select_port(options.port))
        report = tomlkit.dumps(result.model_dump(exclude_none=True))
        if options.output is None:
            print(report, end='')
        else:
            options.output.write_bytes(report.encode())
    except KeyboardInterrupt:
        sys.exit(130)
    except (OSError, ValueError) as error:
        sys.exit(str(error))


if __name__ == '__main__':
    main()
