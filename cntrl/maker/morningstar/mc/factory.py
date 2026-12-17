"""Reset a supported MC6 Pro to Morningstar firmware and storage."""

import subprocess
from pathlib import Path
from time import monotonic, sleep
from typing import Annotated

import tyro
from pydantic import BaseModel
from serial import Serial
from serial.tools.list_ports import comports

from ....browser import devices, transport, zip_backup
from ....file_lock import writer_lock
from . import firmware_upload


class FactoryError(ValueError):
    """The selected pedal could not complete a factory operation."""


class PortOptions(BaseModel, frozen=True):
    port: Path | None = None


class Info(PortOptions, frozen=True):
    """Show whether CNTRL is installed and which firmware boots by default."""


class Enable(PortOptions, frozen=True):
    """Boot Morningstar firmware by default."""


class Disable(PortOptions, frozen=True):
    """Boot CNTRL by default."""


class Reset(PortOptions, frozen=True):
    """Remove CNTRL data and reinstall the pinned Morningstar firmware."""


class Archive(zip_backup.BackupOptions, frozen=True):
    """Create and verify a ZIP backup, then remove CNTRL."""


class Factory(BaseModel, frozen=True):
    """Manage factory firmware on the MC6 Pro."""

    command: (
        Annotated[Info, tyro.conf.subcommand(name='info')]
        | Annotated[Enable, tyro.conf.subcommand(name='enable')]
        | Annotated[Disable, tyro.conf.subcommand(name='disable')]
        | Annotated[Reset, tyro.conf.subcommand(name='reset')]
        | Annotated[Archive, tyro.conf.subcommand(name='archive')]
    )


class Pedal(BaseModel, frozen=True):
    port: Path
    serial: str
    stock: bool


def run(command: PortOptions | Archive) -> None:
    from .flash_target import FLASH_LOCK_DIRECTORY

    archive_path = None
    if isinstance(command, Archive):
        archive_path = command.file or zip_backup.choose_file(restore=False)
        if archive_path is None:
            raise FactoryError('backup cancelled')
        if archive_path.suffix.lower() != '.zip':
            raise FactoryError(f'{archive_path}: expected a .zip file')
        if archive_path.exists():
            raise FactoryError(f'{archive_path}: backup already exists')
    try:
        with writer_lock(FLASH_LOCK_DIRECTORY, operation='CNTRL factory'):
            pedal = select_pedal(command.port)
            if pedal.stock:
                running = enter_cntrl(pedal)
                if running is None:
                    if isinstance(command, Info):
                        print('cntrl_installed = unknown\ndefault_firmware = unknown')
                        return
                    raise FactoryError(
                        'stock firmware did not enter CNTRL over USB. '
                        'CNTRL may be absent or predate automatic factory commands.'
                    )
                pedal = running
            with transport.SerialConnection(pedal.port, timeout=120) as connection:
                client = transport.SetupClient(connection)
                if isinstance(command, (Reset, Archive)):
                    status = client.request('CNTRL FACTORY STATUS').split()
                    if (
                        len(status) != 5
                        or status[:2] != ['CNTRL', 'FACTORY']
                        or status[2] not in ('READY', 'CLEANING')
                        or status[3] != 'model=mc6-pro'
                        or not status[4].isdecimal()
                    ):
                        raise FactoryError(
                            'factory commands require updated MC6 Pro firmware'
                        )
                    cleanup = 'CNTRL FACTORY CLEAN'
                    if isinstance(command, Archive):
                        if status[2] != 'READY':
                            raise FactoryError(
                                'cleanup has started. Keep your archive '
                                'and retry factory reset'
                            )
                        cleanup += ' ' + status[4]
                    image = prepare_reset(pedal.serial)
                    if isinstance(command, Archive):
                        assert archive_path is not None
                        zip_backup.save_backup(
                            archive_path,
                            pedal.port,
                            include_sources=command.include_sources,
                            connection=connection,
                        )
                        zip_backup.verify_archive(archive_path)
                        print(f'Backup verified: {archive_path}', flush=True)
                    client.ok(cleanup)
                else:
                    if (
                        zip_backup.controller(client.request('CNTRL STATUS'))
                        != 'mc6-pro'
                    ):
                        raise FactoryError('factory commands require an MC6 Pro')
                    boot_default(command, client)
                    return
            restore_stock(image, pedal.port)
    except (OSError, subprocess.SubprocessError) as error:
        raise FactoryError(str(error)) from error


def boot_default(command: PortOptions, client: transport.SetupClient) -> None:
    reply = client.request('CNTRL BOOT DEFAULT')
    if reply not in ('CNTRL BOOT DEFAULT stock', 'CNTRL BOOT DEFAULT cntrl'):
        raise FactoryError(f'unexpected boot default: {reply}')
    value = reply.rsplit(' ', 1)[1]
    if isinstance(command, Info):
        print(f'cntrl_installed = true\ndefault_firmware = {value}')
        return
    requested = 'stock' if isinstance(command, Enable) else 'cntrl'
    if value == requested:
        raise FactoryError(f'default_firmware is already {value}')
    client.ok(f'CNTRL BOOT DEFAULT {requested}')
    if client.request('CNTRL BOOT DEFAULT') != f'CNTRL BOOT DEFAULT {requested}':
        raise FactoryError('boot default read-back verification failed')
    print(f'default_firmware = {requested}')


def prepare_reset(serial: str) -> firmware_upload.Upload:
    from . import release

    try:
        firmware_upload.updater_path(provision_missing=True)
        stock = release.stock_image().resolve()
    except ValueError as error:
        raise FactoryError(str(error)) from error
    return firmware_upload.Upload(
        image=stock,
        sha256=release.STOCK.sha256,
        serial=serial,
        first_install=True,
    )


def restore_stock(image: firmware_upload.Upload, port: Path) -> None:
    from . import flash_target, release

    firmware_upload.request_bootloader(image.serial, port=port, quiet=True)
    if not flash_target.wait_halfkay(image.serial):
        raise FactoryError('the selected MC6 Pro did not enter its USB bootloader')
    result = firmware_upload.upload_image(image)
    if result.returncode:
        raise FactoryError(f'stock firmware upload failed: {result.output.strip()}')
    deadline = monotonic() + 30
    while monotonic() < deadline:
        if any(p.serial == image.serial and p.stock for p in connected()):
            firmware_upload.record_reconnect(
                result, release.STOCK.version, 'Morningstar stock running'
            )
            print('Factory reset complete. Morningstar firmware is running.')
            return
        sleep(0.1)
    raise FactoryError(
        'stock upload completed but the selected pedal did not reconnect'
    )


def enter_cntrl(pedal: Pedal) -> Pedal | None:
    with Serial(str(pedal.port), baudrate=115200, timeout=1, write_timeout=1) as serial:
        sleep(0.2)
        serial.baudrate = 500000
        sleep(0.2)
        serial.baudrate = 576000
        sleep(0.2)
    deadline = monotonic() + 8
    while monotonic() < deadline:
        matches = [p for p in connected() if p.serial == pedal.serial and not p.stock]
        if len(matches) == 1:
            return matches[0]
        sleep(0.1)
    return None


def select_pedal(port: Path | None) -> Pedal:
    matches = [p for p in connected() if port is None or p.port == port]
    if not matches:
        raise FactoryError('connect one MC6 Pro by USB or select it with --port')
    choice = devices.choose_device(
        [
            devices.Device(
                port=p.port,
                name='Morningstar MC6 Pro' if p.stock else 'CNTRL',
                serial=p.serial,
            )
            for p in matches
        ]
    )
    return next(p for p in matches if p.port == choice.port)


def connected() -> list[Pedal]:
    result: list[Pedal] = []
    for port in comports():
        if not port.serial_number:
            continue
        product = port.product or port.description or ''
        # Windows can label both CDC interfaces simply "USB Serial Device".
        ids = port.vid, port.pid
        stock = ids == (0x331B, 7)
        if (
            stock
            or ids == (0x16C0, 0x0489)
            or devices.is_cntrl(product, port.manufacturer or '')
        ):
            result.append(
                Pedal(port=Path(port.device), serial=port.serial_number, stock=stock)
            )
    return result
