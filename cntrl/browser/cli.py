"""Compile data files and manage named performance setups on the pedal."""

import subprocess
import sys
import time
from contextlib import ExitStack, nullcontext
from importlib.metadata import version
from pathlib import Path
from typing import Annotated

import tomlkit
import tyro
from pydantic import BaseModel, Field, ValidationError
from tomlkit.exceptions import ParseError
from tyro import _errors, _fmtlib

from .. import build, crashes, entrypoint, flash, importing, qualify, target_process
from ..animation.asset import AnimationFormatError
from ..emulator import native_revision
from ..emulator.cli import Emulate, emulate
from ..emulator.errors import EmulatorError, EmulatorFileError
from ..file_lock import WriterLockError, WriterLockHeld, writer_lock
from ..firmware.distribution import controller_directory
from ..fonts.assets import FontDecodeError
from ..localization import catalogue
from ..maker.morningstar.mc import factory, font_coverage
from . import (
    assignment,
    automatic_patch_lists,
    backups,
    binary_format,
    compiler_errors,
    compiler_inputs,
    compiler_wire,
    data_files,
    device_globals,
    device_settings,
    devices,
    disk_speed,
    font_book,
    global_config,
    history,
    languages,
    layout,
    midi_assets,
    models,
    project,
    project_cli,
    properties,
    resolved,
    setup_bundle,
    setup_create,
    setup_sync,
    setup_sync_store,
    songs,
    source_archive,
    transport,
    usb_frames,
    zip_backup,
)
from .setup_compiler import (
    SetupInputs,
    compile_inputs,
    compile_loaded,
    document_references,
)


class Compile(data_files.Sources, frozen=True):
    """Compile a setup and sync saved owner contact details if a pedal is connected."""

    output: Path
    port: Path | None = None


class CompileOutputError(ValueError):
    """The compiled setup or an asset could not be published."""


class DownloadOutputError(OSError):
    """A downloaded file could not be published to its host destination."""


class SetupCopy(data_files.Sources, frozen=True):
    """Copy setups using the connected pedal's controller as the default target."""

    port: Path | None = None
    overwrite: Annotated[bool, tyro.conf.arg(aliases=['-o'])] = False


class SetupAddDoom(BaseModel, frozen=True):
    """Insert Doom into one live setup without recompiling its patches or fonts."""

    name: Annotated[str, tyro.conf.Positional]
    port: Path | None = None
    target: Path
    region: str
    before: str
    backup: Path
    """New file for the original compiled setup."""


class SetupDelete(BaseModel, frozen=True):
    """Delete named setups after confirmation."""

    names: Annotated[list[str], tyro.conf.Positional]
    port: Path | None = None
    yes: Annotated[bool, tyro.conf.arg(aliases=['-y'])] = False


class SetupRotate(BaseModel, frozen=True):
    """Select the next setup, wrapping alphabetically."""

    port: Path | None = None
    backward: Annotated[bool, tyro.conf.arg(aliases=['-b'])] = False


class SetupDownload(BaseModel, frozen=True):
    """Download editable setups and their files; omit names to download all setups."""

    names: Annotated[list[str], tyro.conf.Positional] = Field(default_factory=list)
    port: Path | None = None
    output: Annotated[Path, tyro.conf.arg(aliases=['-o'])] = Path('.')
    force: Annotated[bool, tyro.conf.arg(aliases=['-f'])] = False


class SetupCLI(BaseModel, frozen=True):
    command: (
        Annotated[setup_create.Create, tyro.conf.subcommand(name='create')]
        | Annotated[
            automatic_patch_lists.AddPatchList,
            tyro.conf.subcommand(name='add-patch-list'),
        ]
        | Annotated[setup_sync.Sync, tyro.conf.subcommand(name='sync')]
        | Annotated[history.History, tyro.conf.subcommand(name='history')]
        | Annotated[SetupCopy, tyro.conf.subcommand(name='copy')]
        | Annotated[SetupAddDoom, tyro.conf.subcommand(name='add-doom')]
        | Annotated[SetupDelete, tyro.conf.subcommand(name='del')]
        | Annotated[SetupRotate, tyro.conf.subcommand(name='rotate')]
        | Annotated[SetupDownload, tyro.conf.subcommand(name='download')]
        | Annotated[backups.Backup, tyro.conf.subcommand(name='backup')]
        | Annotated[backups.Restore, tyro.conf.subcommand(name='restore')]
        | Annotated[backups.Verify, tyro.conf.subcommand(name='verify')]
        | Annotated[backups.Convert, tyro.conf.subcommand(name='convert')]
        | Annotated[backups.Recover, tyro.conf.subcommand(name='recover')]
    )


class Songs(BaseModel, frozen=True):
    command: (
        Annotated[songs.New, tyro.conf.subcommand(name='new')]
        | Annotated[songs.Copy, tyro.conf.subcommand(name='copy')]
        | Annotated[songs.Download, tyro.conf.subcommand(name='download')]
    )


class Version(BaseModel, frozen=True):
    """Report local versions and check connected pedals for State transfers."""

    local: bool = False
    """Skip USB discovery and read only local revisions."""

    def report(self) -> str:
        installed = crashes.installed_ref()
        lines = [f'cntrl {version("cntrl")}', f'Installed: {installed}']
        lines.append(
            f'Host: USB {usb_frames.VERSION}, setup {compiler_wire.DOCUMENT_VERSION}, '
            f'storage {binary_format.format_name(binary_format.DEVELOPMENT_FORMAT)}'
        )
        if (root := entrypoint.checkout()) is None:
            lines.append('Checkout: none')
        else:
            current = crashes.checkout_ref(root)
            lines.append(f'Checkout: {current} ({root})')
            if 'unknown' not in (installed, current) and installed != current:
                lines.append('Installed revision differs from checkout HEAD.')
            lines.append(native_revision.report(root, current))
        if self.local:
            return '\n'.join(lines)
        attached = devices.connected()
        if not attached:
            lines.append('Pedal: none connected')
        for device in attached:
            label = f'Pedal {device.label} [{device.port}]'
            try:
                with transport.SerialConnection(device.port, timeout=3) as connection:
                    check = transport.SetupClient(connection).compatibility()
            except transport.USB_ERRORS as error:
                lines.append(f'{label}: unavailable ({error})')
                continue
            lines.append(f'{label}: {check.summary()}')
        return '\n'.join(lines)


class DiskSpeed(BaseModel, frozen=True):
    """Measure USB disk throughput in bytes/second with live byte progress.

    Upload, sync, download and verify a 1,000,000-byte scratch file. Report
    upload, download and round-trip throughput, then remove the scratch file.
    """


@tyro.conf.configure(tyro.conf.CascadeSubcommandArgs)
class Status(BaseModel, frozen=True):
    """Reset the startup count or measure USB disk throughput."""

    port: Path | None = None
    """Select automatically unless a serial endpoint is explicitly supplied."""
    reset_starts: bool = False
    """Reset the saved startup counter to 1 before reporting status."""
    command: Annotated[
        Annotated[DiskSpeed, tyro.conf.subcommand(name='disk-speed', prefix_name=False)]
        | None,
        tyro.conf.DisallowNone,
    ] = None


class CommandLine(BaseModel, frozen=True):
    """Read PATH or set PATH = VALUE. Try instr.keys.controllers,
    setup.current=Live or device.language=fr. Roots: setup, instr, patch,
    song, setlist, device, project. Use --folder PATH to choose a project,
    --port PORT to choose a pedal or --offline for local changes only.
    Use PATH --help for examples and project.configs.setup.NAME += FILE
    to add a setup file.
    """

    verbose: bool = False
    """Request verbose output."""

    command: (
        Annotated[Compile, tyro.conf.subcommand(name='compile')]
        | Annotated[Version, tyro.conf.subcommand(name='version')]
        | Annotated[SetupCLI, tyro.conf.subcommand(name='setup')]
        | Annotated[zip_backup.ZipBackup, tyro.conf.subcommand(name='backup')]
        | Annotated[factory.Factory, tyro.conf.subcommand(name='factory')]
        | Annotated[Status, tyro.conf.subcommand(name='status')]
        | Annotated[device_globals.GlobalCLI, tyro.conf.subcommand(name='global')]
        | Annotated[languages.LanguageCLI, tyro.conf.subcommand(name='language')]
        | Annotated[Songs, tyro.conf.subcommand(name='songs')]
        | Annotated[build.Build, tyro.conf.subcommand(name='build')]
        | Annotated[font_book.FontBook, tyro.conf.subcommand(name='font-book')]
        | Annotated[font_coverage.Report, tyro.conf.subcommand(name='font-coverage')]
        | Annotated[flash.Flash, tyro.conf.subcommand(name='flash')]
        | Annotated[qualify.Qualify, tyro.conf.subcommand(name='qualify')]
        | Annotated[Emulate, tyro.conf.subcommand(name='emulate')]
        | Annotated[project_cli.ProjectCLI, tyro.conf.subcommand(name='project')]
        | Annotated[importing.Import, tyro.conf.subcommand(name='import')]
    )


def run_setup(
    command: SetupCopy
    | SetupAddDoom
    | SetupDelete
    | SetupRotate
    | SetupDownload
    | history.History
    | backups.Backup
    | backups.Restore
    | backups.Verify
    | backups.Convert
    | backups.Recover
    | setup_sync.Sync
    | automatic_patch_lists.AddPatchList
    | setup_create.Create,
    *,
    connection: transport.SerialConnection | None = None,
) -> None:
    if connection is not None and not isinstance(command, SetupCopy):
        raise ValueError('a supplied setup connection is supported for setup copy only')
    if isinstance(command, setup_create.Create):
        setup_create.run(command)
        return
    if isinstance(command, automatic_patch_lists.AddPatchList):
        automatic_patch_lists.run(command)
        return
    if isinstance(command, SetupAddDoom):
        if 'doom' not in backups.read_target(command.target).functions:
            raise compiler_errors.CompilationError(
                ['Doom is unavailable on this target']
            )
        with transport.SerialConnection(devices.select_port(command.port)) as serial:
            client = transport.SetupClient(serial)
            original = client.download(command.name)
            updated = resolved.insert_doom_page(
                original, command.region, command.before
            )
            if updated != original:
                try:
                    with command.backup.open('xb') as backup:
                        backup.write(original)
                except OSError as error:
                    raise DownloadOutputError(str(error)) from error
                client.copy(command.name, updated, overwrite=True)
            print(
                f'{command.name}: Doom before {command.before}, verified on the pedal'
            )
        return
    if isinstance(command, setup_sync.Sync):
        setup_sync.run(command)
        return
    if isinstance(command, backups.Backup):
        backups.backup_pedal(command.directory, devices.select_port(command.port))
        return
    if isinstance(command, backups.Convert):
        backups.prepare_restore(
            command.directory,
            command.destination,
            backups.read_target(command.target),
        )
        print(f'Converted backup: {command.destination}')
        return
    if isinstance(command, backups.Recover):
        if not 0 <= command.root <= 0xFFFFFFFF:
            raise compiler_errors.CompilationError(
                ['root must be between 0 and 4294967295']
            )
        with transport.SerialConnection(
            devices.select_port(command.port)
        ) as connection:
            client = transport.SetupClient(connection)
            client.ok(f'CNTRL DEPLOY RECOVER {command.root:08x}')
            print(client.request('CNTRL STATUS'))
        return
    if isinstance(command, backups.Restore):
        backups.restore_setups(
            command.directory,
            devices.select_port(command.port),
            backups.read_target(command.target),
            preserve_memory_estimates=command.preserve_memory_estimates,
        )
        return
    if isinstance(command, backups.Verify):
        backups.verify_after_flashing(
            command.directory,
            devices.select_port(command.port),
            backups.read_target(command.target),
            preserve_memory_estimates=command.preserve_memory_estimates,
        )
        return
    if isinstance(command, history.History):
        history.run(command)
        return
    overrides = None
    expected_controller = None
    project_root = None
    if isinstance(command, SetupCopy) and len(command.document) == 1:
        manifest = Path(command.document[0])
        if manifest.name == project.PROJECT_FILE:
            if command.target:
                raise project.ProjectError('The project specifies its own controller.')
            folder = manifest.resolve().parent
            value = project.load(folder)
            project.current_settings(folder, value)
            expected_controller = value.controller
            project_root = project.sync_root(folder)
            target = controller_directory(value.controller) / 'target.toml'
            sources, overrides = project.source_inputs(folder, value, target)
            command = command.model_copy(
                update={'document': sources.document, 'target': sources.target}
            )
    lock = (
        writer_lock(
            project_root or setup_sync.store(command), operation='setup sync operation'
        )
        if isinstance(command, SetupCopy)
        else nullcontext()
    )
    with lock, ExitStack() as stack:
        if (
            isinstance(command, SetupCopy)
            and not command.target
            and not global_config.resolve_inputs(command).target
        ):
            if connection is None:
                connection = stack.enter_context(
                    transport.SerialConnection(devices.select_port(command.port))
                )
            client = transport.SetupClient(connection)
            try:
                controller = zip_backup.controller(client.request('CNTRL STATUS'))
                target = controller_directory(controller) / 'target.toml'
            except (backups.BackupError, target_process.TargetAdapterError) as error:
                raise compiler_errors.CompilationError(
                    [f'Cannot infer the target: {error}. Specify --target explicitly.']
                ) from error
            command = command.model_copy(update={'target': [str(target)]})
        setup_transfer(
            command,
            connection,
            overrides=overrides,
            controller=expected_controller,
            project_root=project_root,
        )


def setup_transfer(
    command: SetupRotate | SetupCopy | SetupDownload | SetupDelete,
    connection: transport.SerialConnection | None,
    *,
    overrides: dict[Path, bytes] | None = None,
    controller: str | None = None,
    project_root: Path | None = None,
) -> None:
    if isinstance(command, SetupDelete):
        if not command.names:
            raise compiler_errors.CompilationError(
                ['at least one setup name is required']
            )
        if not command.yes and not sys.stdin.isatty():
            raise compiler_errors.CompilationError(
                ['deletion requires an interactive confirmation or --yes/-y']
            )
    assets: dict[str, dict[int, bytes]] = {}
    movies: dict[int, bytes] = {}
    trace = data_files.Trace()
    bundle = (
        compile_inputs(command, assets, movies, trace=trace, overrides=overrides)
        if isinstance(command, SetupCopy)
        else None
    )
    midi = midi_assets.collect(bundle.setups, trace.files) if bundle is not None else {}
    with (
        nullcontext(connection)
        if connection is not None
        else transport.SerialConnection(devices.select_port(command.port)) as connection
    ):
        client = transport.SetupClient(connection)
        if isinstance(command, SetupRotate):
            client.ok(
                'CNTRL SETUP BACKWARD' if command.backward else 'CNTRL SETUP FORWARD'
            )
        elif isinstance(command, SetupCopy):
            assert bundle is not None
            status = client.request('CNTRL STATUS')
            if controller is not None:
                live = zip_backup.controller(status)
                if live != controller:
                    raise project.ProjectError(
                        f'This project is for {controller}. '
                        f'The connected pedal is {live}.'
                    )
            client.require_transfer(
                binary_format.Kind.setup, binary_format.Kind.bundle, status=status
            )
            compiled = bundle.setups
            existing = {e.name.lower(): e.name for e in client.catalogue()}
            errors = [
                f'{n}: setup exists; use --overwrite/-o'
                for n in compiled
                if n.lower() in existing and not command.overwrite
            ]
            errors += [
                f'{n}: differs only in case from {existing[n.lower()]}'
                for n in compiled
                if n.lower() in existing and existing[n.lower()] != n
            ]
            if errors:
                raise compiler_errors.CompilationError(errors)
            uploaded_names = bundle.names
            bundle, upload_snapshot = setup_sync.prepare_upload(
                command, bundle, trace, client, root=project_root
            )
            archive = source_archive.create(
                command, trace, {n: bundle.setups[n] for n in uploaded_names}
            )
            bundle = setup_bundle.SetupBundle(
                setups={
                    n: source_archive.attach(d, archive) if n in uploaded_names else d
                    for n, d in bundle.setups.items()
                },
                page_ram2=bundle.page_ram2,
                memory=bundle.memory,
                memory_margin=bundle.memory_margin,
                metadata=bundle.metadata,
            )
            client.ok(f'CNTRL TIME {int(time.time())}')
            failures: list[str] = []
            unexpected: BaseException | None = None
            try:
                source_archive.upload(client, archive)
                for name in bundle.names:
                    for key, font in assets.get(name, {}).items():
                        client.copy_font(key, font)
                for data in movies.values():
                    client.copy_movie(data)
                for name, data in midi.items():
                    client.copy_midi(name, data, command.overwrite)
                setup_sync.check_upload(client, upload_snapshot.parent)
                payload = bundle.pack()
                client.copy_bundle(payload, command.overwrite or bool(existing))
                report_bundle(bundle)
            except (
                *transport.USB_ERRORS,
                transport.UsbTransferInputError,
                setup_sync_store.SyncError,
                setup_sync_store.SyncFileError,
            ) as error:
                failures.append(str(error))
            except BaseException as error:
                unexpected = error
                raise
            finally:
                # Cancellation uses the serial connection's release path.
                if unexpected is None or isinstance(unexpected, Exception):
                    try:
                        client.ok('CNTRL SETUP FINISH')
                    except transport.USB_ERRORS as error:
                        message = f'batch completion: {error}'
                        if unexpected is None:
                            failures.append(message)
                        else:
                            unexpected.add_note(message)
            if failures:
                raise compiler_errors.CompilationError(failures)
            setup_sync.finish_upload(client, upload_snapshot, uploaded_names)
        else:
            entries = {e.name.lower(): e.name for e in client.catalogue()}
            errors: list[str] = []
            names: list[str] = []
            requested = command.names
            if isinstance(command, SetupDownload) and not requested:
                requested = list(entries.values())
            for n in requested:
                try:
                    data_files.validate_name(n)
                except data_files.InvalidSetupName as error:
                    errors.append(str(error))
                if n.lower() not in entries:
                    errors.append(f'{n}: no such setup')
                elif entries[n.lower()] in names:
                    errors.append(f'{n}: duplicate requested setup')
                else:
                    names.append(entries[n.lower()])
            if not names:
                errors.append('at least one setup name is required')
            if errors:
                raise compiler_errors.CompilationError(errors)
            if isinstance(command, SetupDelete):
                if not command.yes:
                    print('Delete: ' + ', '.join(names))
                    try:
                        answer = input('Are you sure? [y/N] ')
                    except EOFError:
                        sys.exit('Input ended; setup deletion cancelled.')
                    if answer.strip().lower() not in ('y', 'yes'):
                        return
                try:
                    client.delete(names)
                except transport.USB_ERRORS:
                    try:
                        remaining = {e.name.lower() for e in client.catalogue()}
                        for n in names:
                            if n.lower() not in remaining:
                                print(
                                    f'{n}: deleted before batch failure',
                                    file=sys.stderr,
                                )
                    except transport.USB_ERRORS as error:
                        print(
                            f'Unable to verify partial deletion results: {error}',
                            file=sys.stderr,
                        )
                    raise
                print('Deleted: ' + ', '.join(names))
            else:
                files = download_files(client, names)
                publish_download(files, command.output, command.force)


def download_files(
    client: transport.SetupClient, names: list[str]
) -> dict[Path, bytes]:
    """Collect a complete setup/dependency batch without writing host files."""
    setups: dict[str, bytes] = {}
    files = collect_setup_files(client, names, setups)
    live_globals = device_globals.capture(client)
    if live_globals is not None:
        files[Path('device-globals.toml')] = device_globals.dump(live_globals)
        if live_globals.language:
            try:
                files[Path('languages') / f'{live_globals.language}.bin'] = (
                    client.download_language(live_globals.language)
                )
            except transport.UsbFileMissing:
                pass  # Keep the saved preference; the device uses English recovery UI.
    files.update(source_archive.download(client, setups, live_globals=live_globals))
    return files


def collect_setup_files(
    client: transport.SetupClient, names: list[str], setups: dict[str, bytes]
) -> dict[Path, bytes]:
    """Collect resolved setups, their dependencies and referenced assets."""
    entries = {e.name.lower(): e.name for e in client.catalogue()}
    pending = list(names)
    sources: dict[str, object] = {}
    files: dict[Path, bytes] = {}
    for name in pending:
        data_files.validate_name(name)
        if name.lower() not in entries:
            raise transport.UsbReplyError(f'{name}: no such setup')
        name = entries[name.lower()]
        if name in setups:
            continue
        data = client.download(name)
        try:
            text = resolved.export(data)
        except binary_format.DocumentFormatError as error:
            raise transport.UsbReplyError(
                f'{name}: cannot decode setup: {error}'
            ) from error
        source = tomlkit.parse(text).unwrap()
        image_paths, artwork = resolved.artwork_files(data)
        if image_paths:
            from .display import remap_artwork

            remap_artwork(source, image_paths)
            text = tomlkit.dumps(source)
            files.update(artwork)
        setups[name] = data
        sources[name] = source
        files[Path(f'{name}.toml')] = text.encode()
        pending.extend(document_references(source))
    for name, source in sources.items():
        try:
            settings = models.Setup.model_validate(source)
        except ValidationError as error:
            raise transport.UsbReplyError(f'{name}: invalid setup: {error}') from error
        for value in settings.fonts.values():
            path = Path(value)
            if path not in files:
                try:
                    key = int(path.stem, 16)
                except ValueError as error:
                    raise transport.UsbReplyError(
                        f'{name}: invalid font reference {value}'
                    ) from error
                files[path] = client.download_font(key)
        for value in settings.splash_movie + settings.idle_movie:
            path = Path(value)
            if path not in files:
                try:
                    key = int(path.stem, 16)
                except ValueError as error:
                    raise transport.UsbReplyError(
                        f'{name}: invalid movie reference {value}'
                    ) from error
                files[path] = client.download_movie(key)
    for name in sorted({n for s in sources.values() for n in midi_assets.filenames(s)}):
        path = Path(name)
        data = client.download_midi(name)
        if path in files and files[path] != data:
            raise transport.UsbReplyError(
                f'{name}: MIDI file conflicts with another downloaded file'
            )
        files[path] = data
    return files


def publish_download(
    files: dict[Path, bytes], output: Path, force: bool = False, *, quiet: bool = False
) -> None:
    """Preflight every destination before creating directories or writing files."""
    paths = {str(p).casefold(): p for p in files}
    errors: list[str] = []
    if len(paths) != len(files):
        errors.append('downloaded filenames differ only in case')
    for relative in files:
        if relative.is_absolute() or relative.drive or '..' in relative.parts:
            errors.append(f'{relative}: invalid downloaded asset path')
            continue
        destination = output / relative
        try:
            if destination.is_dir():
                errors.append(f'{destination}: is a directory')
            elif not force and (destination.exists() or destination.is_symlink()):
                errors.append(f'{destination}: exists; use --force/-f')
            for parent in destination.parents:
                if (parent.exists() or parent.is_symlink()) and not parent.is_dir():
                    errors.append(f'{parent}: not a directory')
        except OSError as error:
            raise DownloadOutputError(f'{destination}: {error}') from error
        for parent in relative.parents:
            if str(parent).casefold() in paths:
                errors.append(f'{parent}: required as both a file and a directory')
    if errors:
        raise compiler_errors.CompilationError(errors)
    for relative, data in files.items():
        destination = output / relative
        try:
            destination.parent.mkdir(parents=True, exist_ok=True)
            with setup_sync_store.atomic_output(
                destination, exclusive=not force
            ) as temporary:
                temporary.write_bytes(data)
        except OSError as error:
            raise DownloadOutputError(f'{destination}: {error}') from error
        if not quiet:
            print(destination)


def report_bundle(bundle: setup_bundle.SetupBundle) -> None:
    for i, (name, size) in enumerate(
        zip(bundle.names, bundle.setup_sizes, strict=True)
    ):
        data = bundle.setups[name]
        data = binary_format.core(data)
        ni, nc, np = compiler_wire.HEADER.unpack_from(data)[4:7]
        print(
            f'{i}: {name}: {size} RAM bytes; {ni} instruments, '
            f'{nc} patch lists, {np} patches'
        )
        for category, needed in resolved.arm_memory(data).items():
            if needed:
                print(
                    f'  {category}: {needed} additional arm RAM bytes estimated '
                    '(USB input cable limit; retained takes and current '
                    'playback excluded)'
                )
        for j in range(ni):
            offset = 76 + j * 68
            alias = data[offset : offset + 32].split(b'\0')[0].decode('ascii')
            route = data[offset + 32 : offset + 64].split(b'\0')[0].decode('ascii')
            print(f'  {alias}: channel {data[offset + 64] + 1} to {route}')
    print(f'total_setup_ram = {bundle.total_setup_ram}')
    print(
        f'total_ram2_needs() = {bundle.total_ram2_needs()} '
        '(prefill estimate, not the linked allocation budget)'
    )
    print(f'total_free_ram2() = {bundle.total_free_ram2()}')
    print(
        'static_setups'
        if bundle.total_setup_ram <= bundle.total_free_ram2()
        else 'LRU cache'
    )


def compile_to_file(
    command: data_files.Sources,
    output: Path,
    *,
    loaded: tuple[SetupInputs, data_files.Trace] | None = None,
) -> setup_bundle.SetupBundle:
    assets: dict[str, dict[int, bytes]] = {}
    movies: dict[int, bytes] = {}
    if loaded is None:
        bundle = compile_inputs(command, assets, movies)
    else:
        bundle = compile_loaded(*loaded, assets, movies)
    data = bundle.pack()
    try:
        for fonts in assets.values():
            for key, font in fonts.items():
                path = output.parent / 'fonts' / f'{key:08x}.cfont'
                if loaded is not None and path.is_file() and path.read_bytes() != font:
                    setup_sync_store.replace(path, font)
                else:
                    setup_sync_store.save_asset(path, font)
        for key, movie in movies.items():
            path = output.parent / 'movies' / f'{key:08x}.cnsa'
            if loaded is not None and path.is_file() and path.read_bytes() != movie:
                setup_sync_store.replace(path, movie)
            else:
                setup_sync_store.save_asset(path, movie)
        setup_sync_store.replace(output, data)
    except OSError as error:
        raise CompileOutputError(f'{output}: {error}') from error
    return bundle


def main() -> None:
    arguments = sys.argv[1:]
    if all(a in ('--verbose', '--no-verbose') for a in arguments):
        try:
            from ..emulator.desktop import main as desktop_main
        except ModuleNotFoundError as error:
            if error.name != 'PySide6':
                raise
            sys.exit('Install the emulator extra to open the project window.')
        desktop_main(from_cli=True)
        return
    verbose = False
    for argument in arguments:
        if not argument.startswith('-'):
            break
        match argument.replace('_', '-'):
            case '--verbose':
                verbose = True
            case '--no-verbose':
                verbose = False
    token = compiler_errors.verbose_validation.set(verbose)
    try:
        request = assignment.parse(arguments)
        if request is not None:
            verbose = request.verbose
            compiler_errors.verbose_validation.set(verbose)
            properties.run(request)
            if not (request.help and request.path in (['setup'], ['project'])):
                return
            arguments = [request.path[0], '--help']
        with (
            nullcontext() if verbose else _errors.on_parse_error(_show_parse_validation)
        ):
            options = tyro.cli(
                CommandLine,
                prog='cntrl',
                config=(tyro.conf.OmitSubcommandPrefixes,),
                args=arguments,
            )
        command = options.command
        if isinstance(command, Version):
            print(command.report())
        elif isinstance(command, importing.Import):
            importing.run(command)
        elif isinstance(command, Emulate):
            emulate(command, compile_to_file)
        elif isinstance(command, project_cli.ProjectCLI):
            project_cli.run(command.command)
        elif isinstance(command, qualify.Qualify):
            qualify.run(command)
        elif isinstance(command, flash.Flash):
            flash.run(command)
        elif isinstance(command, build.Build):
            build.run(command)
        elif isinstance(command, font_book.FontBook):
            font_book.run(command)
        elif isinstance(command, font_coverage.Report):
            font_coverage.run(command)
        elif isinstance(command, Compile):
            report_bundle(compile_to_file(command, command.output))
            if (contact := device_globals.saved_contact()) is not None:
                device_globals.sync_contact(contact, port=command.port)
        elif isinstance(command, Songs):
            songs.run(command.command)
        elif isinstance(command, SetupCLI):
            run_setup(command.command)
        elif isinstance(command, zip_backup.ZipBackup):
            zip_backup.run(command)
        elif isinstance(command, factory.Factory):
            factory.run(command.command)
        elif isinstance(command, device_globals.GlobalCLI):
            device_globals.run(command)
        elif isinstance(command, languages.LanguageCLI):
            languages.run(command.command)
        elif command.command is not None:
            if command.reset_starts:
                sys.exit('--reset-starts cannot be combined with disk-speed')
            rates = disk_speed.measure(devices.select_port(command.port))
            print(f'Upload: {rates.upload_bytes_per_second:,.0f} bytes/second')
            print(f'Download: {rates.download_bytes_per_second:,.0f} bytes/second')
            print(f'Round trip: {rates.round_trip_bytes_per_second:,.0f} bytes/second')
        elif not command.reset_starts:
            sys.exit('Use cntrl device.status for the status report.')
        else:
            print(
                transport.device_status(
                    devices.select_port(command.port), command.reset_starts
                )
            )
    except KeyboardInterrupt:
        sys.exit(130)
    except (
        AnimationFormatError,
        ParseError,
        backups.BackupDirectoryExists,
        backups.BackupError,
        binary_format.DocumentFormatError,
        catalogue.CatalogueError,
        compiler_errors.CompilationError,
        compiler_inputs.DocumentSourceError,
        CompileOutputError,
        data_files.InvalidSetupName,
        device_globals.GlobalRestoreError,
        device_settings.DeviceSettingError,
        devices.DeviceSelectionError,
        DownloadOutputError,
        EmulatorError,
        EmulatorFileError,
        factory.FactoryError,
        font_book.FontBookError,
        FontDecodeError,
        font_coverage.ReportError,
        history.HistoryError,
        layout.LayoutError,
        midi_assets.MidiAssetMissingError,
        models.MidiFilenameError,
        project.ProjectError,
        setup_create.SetupCreationCancelled,
        setup_sync_store.SyncError,
        setup_sync_store.SyncFileError,
        songs.SongLibraryError,
        source_archive.RecoveredSourceError,
        subprocess.CalledProcessError,
        target_process.TargetAdapterError,
        *transport.USB_ERRORS,
        transport.UsbTransferInputError,
        ValidationError,
        WriterLockError,
        WriterLockHeld,
    ) as error:
        message = str(error)
        if not verbose:
            # Domain errors can include the original diagnostics alongside a filename
            # or other context. Keep that context when replacing the Pydantic text.
            cause: BaseException | None = error
            while cause is not None:
                if isinstance(cause, ValidationError):
                    message = message.replace(
                        str(cause), compiler_errors.validation_message(cause)
                    )
                cause = cause.__cause__
        sys.exit(message)
    finally:
        compiler_errors.verbose_validation.reset(token)


def _show_parse_validation(event: _errors.ParseErrorEvent) -> None:
    if not isinstance(event, _errors.InstantiationFailure):
        return
    # Tyro retains the original exception as context when wrapping a model failure.
    cause = sys.exception()
    while cause is not None and not isinstance(cause, ValidationError):
        cause = cause.__cause__ or cause.__context__
    if cause is None:
        return
    token = compiler_errors.verbose_validation.set(False)
    try:
        rows = compiler_errors.validation_errors('', cause)
    finally:
        compiler_errors.verbose_validation.reset(token)
    print(
        _fmtlib.box['red'](
            'error', _fmtlib.rows(*rows, 'For full helptext, see cntrl --help')
        ),
        file=sys.stderr,
    )
    sys.exit(2)


if __name__ == '__main__':
    entrypoint.main()
