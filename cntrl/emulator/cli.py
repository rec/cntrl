"""Launch or replay a controller against the production native runtime."""

from contextlib import nullcontext
from functools import cached_property
from hashlib import sha256
from importlib import import_module
from pathlib import Path
from shutil import copyfile
from typing import Annotated, Protocol, Self

import pint
import tomlkit
import tyro
from PIL import Image
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator
from tomlkit.exceptions import ParseError

from .. import crashes
from ..browser import (
    data_files,
    device_globals,
    devices,
    languages,
    midi_assets,
    project,
    project_songs,
    setup_compiler,
)
from ..browser.models import Target
from ..browser.setup_bundle import SetupBundle, unpack
from ..browser.setup_sync_store import atomic_output
from ..file_lock import writer_lock
from ..firmware.capabilities import header
from ..fonts.assets import FontDecodeError
from ..localization import catalogue
from ..maker.morningstar.mc.emulator.profiles import built_doom_host
from . import native_revision
from .backend import Session, bind_target, build, swap_rgb565
from .errors import EmulatorError, emulator_files
from .layout import EmulatorLayout
from .mirror import download
from .preview_cache import PreviewRecord, key_for, output_digests, read_record
from .replay import Scenario, write_event


class CompileSetup(Protocol):
    def __call__(
        self,
        command: data_files.Sources,
        output: Path,
        /,
        *,
        loaded: tuple[setup_compiler.SetupInputs, data_files.Trace] | None = None,
    ) -> SetupBundle: ...


class Emulate(BaseModel, frozen=True):
    """Preview a setup, or omit it to mirror a connected pedal."""

    setup: Annotated[Path | None, tyro.conf.Positional] = Field(
        default=None, description='Setup source file or compiled setup bundle'
    )
    port: Path | None = Field(
        default=None,
        description='Serial endpoint override when mirroring a pedal',
    )
    controller: str | None = Field(
        default=None, description='Built-in controller profile (setup default: mc6-pro)'
    )
    layout: Path | None = None
    target: Path | None = None
    storage: Path | None = Field(
        default=None,
        description='Session directory; defaults to .cntrl-emulator/<controller>',
    )
    source_root: Path = Field(default_factory=native_revision.source_root)
    scenario: Path | None = None
    output: Path | None = None
    doom_host: Path | None = Field(
        default=None,
        description='Built MC6 Pro doom-host executable next to e1m1.img',
    )
    compare_status_fonts: bool = Field(
        default=False,
        description='Preview native-size Status fonts; F cycles samples',
    )
    interactive: bool = Field(
        default=False,
        description='Open the window after replaying the optional startup scenario',
    )
    caret_blink_period: str = Field(
        default='1 second',
        description='Full correction caret blink cycle with units, e.g. "750 ms"',
    )

    @field_validator('caret_blink_period')
    @classmethod
    def valid_caret_blink_period(cls, value: str) -> str:
        caret_blink_interval_ms(value)
        return value

    @cached_property
    def playable_doom_host(self) -> Path | None:
        return self.doom_host or built_doom_host(self.source_root)

    @cached_property
    def caret_blink_interval(self) -> int:
        return caret_blink_interval_ms(self.caret_blink_period)

    @cached_property
    def preview_controller(self) -> str | None:
        if self.controller is not None or self.setup is None or self.layout is not None:
            return self.controller
        if self.setup.name == project.PROJECT_FILE:
            return project.load(self.setup.resolve().parent).controller
        return self.controller

    @model_validator(mode='after')
    def profile_selection(self) -> Self:
        if self.setup is not None and self.port is not None:
            raise ValueError('supply a setup file or --port, not both')
        if self.setup is None and (self.layout is not None or self.target is not None):
            raise ValueError('pedal mirroring uses the connected controller profile')
        if self.controller is not None:
            if self.layout is not None or self.target is not None:
                raise ValueError('use --controller or --layout and --target, not both')
        elif self.setup is not None:
            if (self.layout is None) != (self.target is None):
                raise ValueError('supply both --layout and --target')
            if self.layout is None and (
                self.setup is None or self.setup.name != project.PROJECT_FILE
            ):
                object.__setattr__(self, 'controller', 'mc6-pro')
        return self


def caret_blink_interval_ms(period: str) -> int:
    try:
        duration = pint.get_application_registry().Quantity(period)
        milliseconds = float(duration.to('millisecond').magnitude)
    except (pint.PintError, TypeError, ValueError) as error:
        raise ValueError('caret blink period must be a duration with units') from error
    if not 2 <= milliseconds <= 2 * (2**31 - 1):
        raise ValueError('caret blink period is outside the timer range')
    return round(milliseconds / 2)


def prepare(
    command: Emulate, compile_setup: CompileSetup, *, saved_mirror: bool = False
) -> tuple[EmulatorLayout, Target, Path, Path]:
    """Resolve a profile and compile source inputs without starting the runtime."""
    mirroring = command.setup is None or saved_mirror
    if command.setup is None:
        controller, setup, storage = download(
            devices.select_port(command.port), command.storage, command.controller
        )
        command = command.model_copy(
            update=dict(controller=controller, setup=setup, storage=storage)
        )
    assert command.setup is not None
    storage = preview_storage(command)
    if (controller := command.preview_controller) is not None:
        layout, target_path = resolve_profile(
            controller,
            storage / '.emulator-build' / 'profile',
            mirror=mirroring,
            doom_host=command.playable_doom_host,
        )
    else:
        assert command.layout is not None and command.target is not None
        layout = EmulatorLayout.load(command.layout)
        target_path = command.target
    target = load_target(target_path)
    bind_target(layout, target)
    with emulator_files():
        storage.mkdir(parents=True, exist_ok=True)
        setup_parent = command.setup.resolve().parent
    if not mirroring:
        language_folder = storage / 'cntrl' / 'languages'
        with emulator_files():
            language_folder.mkdir(parents=True, exist_ok=True)
        recovered_languages = setup_parent / 'languages'
        for tag in catalogue.locales():
            destination = language_folder / f'{tag}.bin'
            recovered = recovered_languages / f'{tag}.bin'
            with emulator_files():
                if _compatible_language_pack(destination, tag) is not None:
                    continue
                data = _compatible_language_pack(recovered, tag)
            if data is None:
                data = languages.pack(tag)
            with emulator_files(), atomic_output(destination) as temporary:
                temporary.write_bytes(data)
    value = (
        project.load(setup_parent)
        if not mirroring and command.setup.name == project.PROJECT_FILE
        else None
    )
    overlay = setup_parent / 'device-globals.toml'
    global_folder = storage / 'cntrl' / 'global'
    with emulator_files():
        needs_globals = (
            not mirroring
            and (value is not None or overlay.is_file())
            and not any((global_folder / f'{i}.bin').exists() for i in range(2))
        )
    if needs_globals:
        with emulator_files():
            data = (
                tomlkit.dumps(project.device_document(setup_parent, value)).encode()
                if value is not None
                else overlay.read_bytes()
            )
        try:
            preference = device_globals.load(data)
        except (UnicodeDecodeError, ParseError, ValidationError) as error:
            raise EmulatorError(f'{overlay}: {error}') from error
        journal = device_globals.journal(preference)
        with emulator_files():
            global_folder.mkdir(parents=True, exist_ok=True)
            (global_folder / '0.bin').write_bytes(journal)
    setup = command.setup
    with emulator_files(), setup.open('rb') as source:
        compiled = source.read(4) in (b'CSTB', b'CNBF')
    if mirroring and not compiled:
        raise EmulatorError('The pedal snapshot does not contain a compiled bundle.')
    if not compiled:
        setup = storage / '.emulator-build' / 'setup' / 'setup.bin'
        with emulator_files():
            setup.parent.mkdir(parents=True, exist_ok=True)
        overrides = None
        if value is not None:
            folder = command.setup.resolve().parent
            sources, overrides = project.source_inputs(folder, value, target_path)
        else:
            sources = data_files.Sources(
                document=[str(command.setup)], target=[str(target_path)]
            )
        trace = data_files.Trace()
        with emulator_files():
            loaded = setup_compiler.load_inputs(sources, trace, overrides)
            key = key_for(loaded, trace)
        record_path = setup.with_suffix('.cache.toml')
        with emulator_files():
            record = read_record(record_path)
            hit = (
                not loaded.errors
                and record is not None
                and record.matches(key, setup, trace)
            )
        if hit:
            with emulator_files():
                setups = unpack(setup.read_bytes())
        else:
            bundle = compile_setup(sources, setup, loaded=(loaded, trace))
            setups = bundle.setups
            with emulator_files():
                record = PreviewRecord(
                    key=key,
                    inputs={
                        str(p): sha256(b).hexdigest() for p, b in trace.files.items()
                    },
                    outputs=output_digests(setup),
                )
                record_path.write_text(tomlkit.dumps(record.model_dump()))
        with emulator_files():
            for name, data in midi_assets.collect(setups, trace.files).items():
                destination = storage / 'cntrl' / 'midi' / name
                if destination.exists():
                    if destination.read_bytes() != data:
                        raise EmulatorError(
                            f'emulator asset differs from saved session: {destination}'
                        )
                else:
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    with atomic_output(destination) as temporary:
                        temporary.write_bytes(data)
    return layout, target, setup, storage


def profile_layouts() -> dict[str, Path]:
    result: dict[str, Path] = {}
    root = Path(__file__).resolve().parents[1]
    for path in sorted((root / 'maker').glob('**/emulator/*.toml')):
        if 'catalogue' not in tomlkit.parse(path.read_text()):
            continue
        if path.stem in result:
            raise EmulatorError(f'ambiguous emulator controller: {path.stem}')
        result[path.stem] = path
    return result


def resolve_profile(
    controller: str,
    output: Path,
    *,
    mirror: bool = False,
    doom_host: Path | None = None,
) -> tuple[EmulatorLayout, Path]:
    if (bundled := bundled_profile(controller, mirror=mirror)) is not None:
        layout = EmulatorLayout.load(profile_layouts()[controller])
        return layout, bundled / 'target.toml'
    return export_profile(controller, output, mirror=mirror, doom_host=doom_host)


def export_profile(
    controller: str,
    output: Path,
    *,
    mirror: bool = False,
    doom_host: Path | None = None,
) -> tuple[EmulatorLayout, Path]:
    path = profile_layouts().get(controller)
    if path is None:
        raise EmulatorError(f'unknown emulator controller: {controller}')
    package = path.relative_to(Path(__file__).resolve().parents[2]).parts[:-1]
    provider = import_module('.'.join((*package, 'profiles')))
    layout = EmulatorLayout.load(path)
    return layout, provider.export(
        target=None,
        controller=layout.controller,
        output=output,
        mirror=mirror,
        doom_host=doom_host,
    )


def bundled_profile(controller: str | None, *, mirror: bool = False) -> Path | None:
    if controller is None:
        return None
    directory = Path(__file__).with_name('profiles') / controller
    if mirror:
        directory = directory / 'mirror'
    return directory if (directory / 'target.toml').is_file() else None


def _compatible_language_pack(path: Path, tag: str) -> bytes | None:
    try:
        data = path.read_bytes()
        if catalogue.inspect(data).language == tag:
            return data
    except (FileNotFoundError, catalogue.CatalogueError, FontDecodeError):
        pass
    return None


def load_target(path: Path) -> Target:
    errors: list[str] = []
    data = data_files.load_target(
        data_files.DataFile(name='target', paths=[path]), True, errors
    )
    if errors:
        raise EmulatorError('\n'.join(errors))
    try:
        return Target.model_validate(data)
    except ValidationError as error:
        raise EmulatorError(f'{path}: {error}') from error


def save(session: Session, directory: Path) -> None:
    with emulator_files():
        directory.mkdir(parents=True, exist_ok=True)
    for display in session.target.displays:
        frame = session.frames[display.id]
        # Pillow's BGR;16 decoder expects little-endian RGB565.
        pixels = swap_rgb565(frame)
        image = Image.frombytes(
            'RGB', (display.width, display.height), pixels, 'raw', 'BGR;16'
        )
        with emulator_files():
            image.save(directory / f'{display.id}.png')
    with (
        emulator_files(),
        atomic_output(directory / 'trace.toml') as temporary,
        temporary.open('w', encoding='utf-8') as stream,
    ):
        empty = True
        for event in session.messages:
            if event.kind == 'memon-note':
                continue
            write_event(
                stream,
                kind=event.kind,
                endpoint=event.endpoint,
                time_us=event.time_us,
                data=list(event.data),
                message=event.message,
                value=event.value,
            )
            empty = False
        if empty:
            stream.write('events = []\n')


def preview_storage(command: Emulate) -> Path:
    if command.storage is not None:
        return command.storage
    if (controller := command.preview_controller) is not None:
        if command.setup is not None and command.setup.name == project.PROJECT_FILE:
            folder = command.setup.resolve().parent
            return project_songs.preview_storage(folder, 'emulator')
        return Path('.cntrl-emulator') / controller
    assert command.layout is not None
    return Path('.cntrl-emulator') / command.layout.stem


def emulate(command: Emulate, compile_setup: CompileSetup) -> None:
    # Live mirrors allocate their own fresh snapshot directory.
    if command.setup is None and command.port is None:
        command = command.model_copy(update={'port': devices.select_port()})
    lock = (
        writer_lock(preview_storage(command), operation='emulator session')
        if command.setup is not None
        else nullcontext()
    )
    with lock:
        emulate_locked(command, compile_setup)


def emulate_locked(command: Emulate, compile_setup: CompileSetup) -> None:
    layout, target, executable, storage, setup = session_inputs(command, compile_setup)
    if command.setup is not None and command.setup.name == project.PROJECT_FILE:
        library = project_songs.prepare(command.setup.resolve().parent, target, storage)
        if library is not None:
            directory = storage / 'cntrl/songs'
            directory.mkdir(parents=True, exist_ok=True)
            if not any((directory / f'{i}.bin').exists() for i in range(2)):
                with atomic_output(directory / '0.bin') as temporary:
                    temporary.write_bytes(library)
    print(
        f'Pedal mirror: {command.port}\nSnapshot: {storage}'
        if command.port is not None
        else f'Setup preview: {command.setup}',
        flush=True,
    )
    scenario = command.scenario
    while True:
        with Session(layout, target, executable, storage, setup) as session:
            if command.compare_status_fonts:
                session.compare_status_fonts()
            if scenario is not None:
                Scenario.load(scenario).run(session)
                save(session, command.output or storage / 'replay-output')
                if not command.interactive:
                    return
                scenario = None  # A pedal restart does not replay the launch gesture.
            from .gui import run_window

            if not run_window(
                session,
                caret_blink_interval=command.caret_blink_interval,
                doom_host=command.playable_doom_host,
            ):
                return
        # A pedal restart launches a new process against the same captured State.
        executable = native_executable(
            command, layout, target, storage, mirroring=command.setup is None
        )


def session_inputs(
    command: Emulate,
    compile_setup: CompileSetup,
    *,
    saved_mirror: bool = False,
    native_cache: Path | None = None,
) -> tuple[EmulatorLayout, Target, Path, Path, Path]:
    layout, target, setup, storage = prepare(
        command, compile_setup, saved_mirror=saved_mirror
    )
    mirroring = command.setup is None or saved_mirror
    if not mirroring:
        copy_preview_assets(setup, storage)
    executable = native_executable(
        command, layout, target, storage, mirroring=mirroring, native_cache=native_cache
    )
    return layout, target, executable, storage, setup


def native_executable(
    command: Emulate,
    layout: EmulatorLayout,
    target: Target,
    storage: Path,
    *,
    mirroring: bool,
    native_cache: Path | None = None,
) -> Path:
    controller = (
        layout.controller.replace('_', '-') if mirroring else command.preview_controller
    )
    bundled = bundled_profile(controller, mirror=mirroring)
    if bundled is None:
        executable = build(
            target, storage / '.emulator-build', command.source_root, cache=native_cache
        )
        native_revision.remember(command.source_root, executable)
    else:
        if (bundled / 'target_capabilities.h').read_text() != header(target):
            raise EmulatorError(
                'packaged emulator does not match the controller profile'
            )
        executables = list(bundled.glob('emulator*'))
        if len(executables) != 1:
            raise EmulatorError('packaged native emulator is missing')
        executable = executables[0]
        native_revision.verify(executable, crashes.installed_ref()[:7])
    return executable


def copy_preview_assets(setup: Path, storage: Path) -> None:
    for kind, suffix in [('fonts', '.cfont'), ('movies', '.cnsa')]:
        for asset in (setup.parent / kind).glob(f'*{suffix}'):
            destination = storage / 'cntrl' / kind / asset.name
            with emulator_files():
                if destination.exists():
                    if not _same_asset(destination, asset):
                        raise EmulatorError(
                            f'emulator asset differs from saved session: {destination}'
                        )
                else:
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    copyfile(asset, destination)


def _same_asset(destination: Path, source: Path) -> bool:
    if destination.stat().st_size != source.stat().st_size:
        return False
    with destination.open('rb') as saved, source.open('rb') as original:
        while chunk := original.read(256 * 1024):
            if saved.read(len(chunk)) != chunk:
                return False
        return not saved.read(1)
