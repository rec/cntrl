"""Validate and upload an MC6 Pro firmware image using the pinned updater."""

import hashlib
import os
import re
import stat
import struct
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4

from pydantic import BaseModel, Field, TypeAdapter
from serial import Serial
from serial.tools.list_ports import comports

from ....browser.devices import Device, connected
from ....firmware.distribution import cache_directory
from ....firmware.intel_hex import FirmwareImage, read_hex
from . import updater_provision


class FlashAttempt(BaseModel, frozen=True):
    id: UUID
    record: Path


class UploadResult(BaseModel, frozen=True):
    returncode: int
    output: str
    uploader: str = ''
    uploader_sha256: str = ''
    attempt: FlashAttempt | None = None
    retryable: bool = True


class Board(BaseModel, frozen=True):
    tag: str
    serial: str
    description: str
    model: str
    capabilities: list[str]


class Upload(BaseModel, frozen=True):
    image: Path
    sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    serial: str = Field(min_length=1)
    first_install: bool


def request_bootloader(
    serial: str, *, quiet: bool = False, port: Path | None = None
) -> None:
    """Select the Teensy USB core's special 134-baud bootloader request."""
    if port is None:
        ports = [d.port for d in connected() if d.serial == serial]
    else:
        ports = [
            Path(p.device)
            for p in comports()
            if Path(p.device) == port and p.serial_number == serial
        ]
    if len(ports) != 1:
        raise ValueError('the expected pedal is not uniquely present in serial mode')
    with Serial(str(ports[0]), baudrate=134, timeout=5, write_timeout=5):
        pass
    # Do not restore line coding: USB must receive the reboot request.
    if not quiet:
        print('Bootloader requested; verify HalfKay enumeration before uploading.')


def list_boards() -> list[Board]:
    result = subprocess.run(
        [str(updater_path()), 'list', '--verbose', '--output', 'json'],
        capture_output=True,
        text=True,
        check=True,
        timeout=BOARD_TIMEOUT,
    )
    return TypeAdapter(list[Board]).validate_json(result.stdout)


def stock_board(serial: str) -> Board:
    matches = [
        b
        for b in list_boards()
        if b.serial == serial and b.description == 'Morningstar MC6 Pro'
    ]
    if len(matches) != 1:
        raise ValueError(
            'the selected unit is not uniquely identified as Morningstar MC6 Pro'
        )
    return matches[0]


def request_stock_bootloader(board: Board, *, quiet: bool = False) -> bool:
    """Try the Teensy CDC request on the pinned stock USB identity."""
    ports = [p.port for p in stock_devices() if p.serial == board.serial]
    if len(ports) == 1:
        with Serial(str(ports[0]), baudrate=134, timeout=5, write_timeout=5):
            pass
        return True
    if 'reboot' in board.capabilities:
        subprocess.run(
            [str(updater_path()), 'reset', '--bootloader', '--board', board.tag],
            check=True,
            capture_output=quiet,
            timeout=BOARD_TIMEOUT,
        )
        return True
    return False


def stock_devices() -> list[Device]:
    return [
        Device(port=Path(p.device), name=p.product, serial=p.serial_number)
        for p in comports()
        if p.vid == 0x331B
        and p.pid == 7
        and p.product == 'Morningstar MC6 Pro'
        and p.serial_number
    ]


def validate_firmware(
    image: FirmwareImage, *, origin: int = 0x60000000, end: int = 0x607C0000
) -> None:
    """Check the target's boot-image envelope, not the safety of its instructions."""
    if (
        image.origin != origin
        or image.entry != origin + 0x1000
        or len(image.regions) != 1
        or not 0x2000 <= len(image.data) <= end - origin
        or len(image.data) % 1024
    ):
        raise ValueError('expected a contiguous Teensy 4.1 application flash image')
    if hashlib.sha256(image.data[:512]).hexdigest() != FLASH_CONFIG_SHA256:
        raise ValueError('flash configuration does not match the verified MC6 Pro')
    header, reset, reserved, dcd, boot, self_address, csf, reserved2 = (
        struct.unpack_from('<8I', image.data, 0x1000)
    )
    if (
        header != 0x432000D1
        or reserved != 0
        or reserved2 != 0
        or dcd != 0
        or boot != origin + 0x1020
        or self_address != origin + 0x1000
        or not reset & 1
        or not origin + 0x1400 <= reset - 1 < csf
        or csf != image.origin + len(image.data) - 3072
        or image.data[-3072:] != bytes(3072)
        or struct.unpack_from('<3I', image.data, 0x1020)
        # The Teensy SDK's BootData names the physical flash base even when
        # the boot selector jumps to an independently linked reset handler.
        != (0x60000000, len(image.data), 0)
    ):
        raise ValueError('unexpected boot header, reset entry, boot data or CSF')


def updater_path(*, provision_missing: bool = False) -> Path:
    """Use the explicit updater, or the checksum-pinned private installation."""
    if executable := os.environ.get('CNTRL_TYCMD'):
        return Path(executable)
    bundled = Path(__file__).with_name('updater') / 'tycmd'
    if bundled.is_file():
        expected = bundled.with_suffix('.sha256').read_text().strip()
        if hashlib.sha256(bundled.read_bytes()).hexdigest() != expected:
            raise ValueError('bundled TyTools executable checksum mismatch')
        return bundled
    directory = CACHE_DIRECTORY / 'tytools-0.9.9'
    try:
        return updater_provision.installed(directory)
    except updater_provision.MissingUpdater:
        if not provision_missing:
            raise
        return updater_provision.provision(directory)


def flash_record_path() -> Path:
    """Use the checkout's record when flashing from that checkout."""
    cwd = Path.cwd()
    for directory in (cwd, *cwd.parents):
        record = directory / 'doc' / 'flash-record.md'
        if record.is_file() and (directory / 'cntrl' / 'flash.py').is_file():
            return record
    return Path.home() / '.cntrl' / 'doc' / 'flash-record.md'


def record_reconnect(result: UploadResult, expected: str, outcome: str) -> None:
    """Append the installer's boot observation to the matching upload record."""
    if result.attempt is None:
        return
    attempt = result.attempt
    checked = datetime.now(UTC).isoformat(timespec='seconds')
    # A different upload may already have appended an entry. Link by attempt
    # ID instead of editing the file or assuming this upload is still last.
    _record_outcome(
        attempt.record,
        f'\n### Reconnect {checked}\n\n'
        f'- [Upload attempt](#attempt-{attempt.id.hex}), '
        f'uploader exit {result.returncode}\n'
        f'- Expected build `{expected}`\n'
        f'- {outcome}\n',
    )


def upload_image(request: Upload) -> UploadResult:
    """Snapshot an owned image, validate it, then upload to the selected target."""
    try:
        return _upload_image(request)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        return UploadResult(
            returncode=1, output=f'Firmware upload: {error}\n', retryable=False
        )


def _upload_image(request: Upload) -> UploadResult:
    from .boot_switch import STOCK_SHA256

    if not request.image.is_absolute():
        raise ValueError('firmware image path must be absolute')
    source = request.image
    metadata = source.lstat()
    if source.suffix != '.hex' or not stat.S_ISREG(metadata.st_mode):
        raise ValueError('expected a regular, non-symlink HEX file')
    if os.name != 'nt' and (metadata.st_uid != os.getuid() or metadata.st_mode & 0o022):
        raise ValueError(
            'firmware must be owned by the current user and not publicly writable'
        )
    CACHE_DIRECTORY.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='upload-', dir=CACHE_DIRECTORY) as directory:
        snapshot = Path(directory) / 'browser.hex'
        snapshot.write_bytes(source.read_bytes())
        image = read_hex(snapshot)
        if image.sha256 != request.sha256:
            raise ValueError('firmware SHA-256 changed; no upload was attempted')
        if not (request.first_install and image.sha256 == STOCK_SHA256):
            validate_firmware(image)
        updater = str(updater_path())
        updater_sha256 = hashlib.sha256(Path(updater).read_bytes()).hexdigest()
        try:
            boards = list_boards()
        except (subprocess.SubprocessError, OSError, ValueError) as error:
            return UploadResult(returncode=1, output=f'Board enumeration: {error}')
        matches = [
            b
            for b in boards
            if b.serial == request.serial
            and b.description == 'HalfKay'
            and b.model == 'Teensy 4.1'
            and 'upload' in b.capabilities
        ]
        if len(matches) != 1:
            return UploadResult(
                returncode=1,
                output='The expected pedal is not uniquely present in HalfKay mode.',
            )
        board = matches[0]
        attempt = FlashAttempt(id=uuid4(), record=flash_record_path())
        record = attempt.record
        started = datetime.now(UTC).isoformat(timespec='seconds')
        _append_flash_record(
            record,
            f'\n## {started}\n\n<a id="attempt-{attempt.id.hex}"></a>\n\n'
            f'- Image SHA-256 `{image.sha256}`\n',
        )
        try:
            result = subprocess.run(
                [updater, 'upload', '--board', board.tag, str(snapshot)],
                capture_output=True,
                text=True,
                check=False,
                timeout=UPLOAD_TIMEOUT,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            message = (
                f'Uploader timed out after {UPLOAD_TIMEOUT} seconds'
                if isinstance(error, subprocess.TimeoutExpired)
                else f'Failed to start uploader: {error.strerror}'
            )
            _record_upload_outcome(attempt, message)
            return UploadResult(
                returncode=1,
                output=message,
                uploader=updater,
                uploader_sha256=updater_sha256,
                attempt=attempt,
            )
        output = result.stdout + result.stderr
        if result.returncode:
            diagnostic = '\n'.join((result.stdout.rstrip(), result.stderr.rstrip()))
            diagnostic = (
                diagnostic.replace(board.serial, '<serial>')
                .replace(str(snapshot), snapshot.name)
                .replace(updater, Path(updater).name)
            )
            diagnostic = re.sub(r"""IOService:/[^'"\n]*""", 'IOService:/…', diagnostic)
            details = ''.join(
                f'      {line}\n' for line in diagnostic.strip().splitlines()
            )
            _record_upload_outcome(
                attempt, f'Failed (uploader exit {result.returncode})\n\n{details}'
            )
        else:
            _record_upload_outcome(attempt, 'Succeeded (uploader exit 0)')
        return UploadResult(
            returncode=result.returncode,
            output=output,
            uploader=updater,
            uploader_sha256=updater_sha256,
            attempt=attempt,
        )


def _record_upload_outcome(attempt: FlashAttempt, outcome: str) -> None:
    _record_outcome(
        attempt.record,
        f'\n### Upload result\n\n'
        f'- [Upload attempt](#attempt-{attempt.id.hex})\n'
        f'- {outcome.rstrip()}\n',
    )


def _append_flash_record(path: Path, entry: str) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with path.open('a', encoding='utf-8') as stream:
        if stream.tell() == 0:
            stream.write('# Flash record\n')
        stream.write(entry)
        stream.flush()
        os.fsync(stream.fileno())


def _record_outcome(path: Path, entry: str) -> None:
    try:
        _append_flash_record(path, entry)
    except OSError as error:
        # A logging failure must not turn a successful upload into a failed one.
        print(
            f'Could not finish the flash record: {error}', file=sys.stderr, flush=True
        )


BOARD_TIMEOUT = 5
UPLOAD_TIMEOUT = 120
CACHE_DIRECTORY = cache_directory() / 'cntrl-upload'
FLASH_CONFIG_SHA256 = '65b509525e8b0e6e92e4e6bc8fa39575399b27532e04a55f7a7883212042fe7a'
