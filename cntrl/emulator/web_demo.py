"""Publish static CNTRL demos with a shared WebAssembly runtime."""

import json
import re
from hashlib import sha256
from os.path import relpath
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote
from zipfile import BadZipFile, ZipFile

import tomlkit
import tyro
from pydantic import BaseModel, Field

from ..browser import languages
from ..browser.cli import compile_to_file
from ..browser.models import ProgramScene, Target
from ..browser.setup_sync_store import atomic_output
from ..firmware.capabilities import header
from ..fonts.catalogue import FONT_IDS
from ..localization import catalogue
from .cli import Emulate, copy_preview_assets, prepare, profile_layouts
from .errors import EmulatorError
from .layout import EmulatorLayout


class WebPage(BaseModel, frozen=True):
    output: Path
    title: str
    input_label: str = 'Simulated MIDI input'


class WebDemo(WebPage, frozen=True):
    setup: Path
    demo: str = Field(default='', pattern=r'^(?:[a-z0-9]+(?:-[a-z0-9]+)*)?$')


class RuntimeManifest(BaseModel, frozen=True):
    revision: str = Field(pattern=r'^[0-9a-f]{7}$')
    inputs: str
    firmware: str


def build(options: WebDemo) -> None:
    site = options.output.resolve()
    page = site / 'demos' / options.demo if options.demo else site
    site.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=site) as temporary:
        work = Path(temporary)
        layout, target, setup, storage = prepare(
            Emulate(setup=options.setup, storage=work / 'preview'),
            compile_to_file,
        )
        copy_preview_assets(setup, storage)

        files = {'/demo/setup.bin': setup.read_bytes()}
        for path in sorted((storage / 'cntrl').rglob('*')):
            if path.is_file():
                name = '/demo/session/' + path.relative_to(storage).as_posix()
                files[name] = path.read_bytes()
        document = tomlkit.parse(options.setup.read_text())
        scenes = [
            ProgramScene.model_validate(s) for s in document.get('program_scenes', [])
        ]
        guide = '../../../emulator/' if options.demo else '../emulator/'
        write_page(options, page, layout, target, files, scenes, guide)


def write_page(
    options: WebPage,
    page: Path,
    layout: EmulatorLayout,
    target: Target,
    files: dict[str, bytes],
    scenes: list[ProgramScene],
    guide: str,
) -> None:
    site = options.output.resolve()
    page = page.resolve()
    site.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=site) as temporary:
        work = Path(temporary)
        common = shared_files(target)
        files = {k: v for k, v in files.items() if v != common.get(k)}
        arguments = ['/demo/session', '/demo/setup.bin', '1']
        for name, font in target.font_sources.items():
            path = Path(font)
            font_path = f'/demo/fonts/{path.name}'
            arguments.extend([str(FONT_IDS[name]), font_path])
        runtime = install_runtime(layout, target, common, site, work)

        endpoints = {e.name: e.route for e in target.midi_endpoints}
        dimensions: dict[str, float | str] = {
            'width': layout.width,
            'height': layout.height,
        }
        if layout.faceplate is not None:
            dimensions['faceplate'] = layout.faceplate.name
        config = {
            'title': options.title,
            'inputLabel': options.input_label,
            'layout': dimensions,
            'arguments': arguments,
            'displays': [
                {
                    'label': d.label,
                    'width': d.width,
                    'height': d.height,
                    'placement': layout.displays[d.id].model_dump(),
                }
                for d in target.displays
            ],
            'controls': [
                {
                    'label': target.button_labels.get(b, b),
                    'placement': layout.controls[b].model_dump(),
                }
                for b in target.buttons
            ],
            'endpoints': {e.route: e.label for e in target.midi_endpoints},
            'scenes': [
                {
                    'name': s.scene,
                    'midi': [
                        3,
                        endpoints[s.input],
                        0xC0 + s.channel - 1,
                        s.program - 1,
                    ],
                }
                for s in scenes
            ],
            'files': {quote('files' + path): path for path in files},
        }
        data_key = digest(
            {
                **files,
                'config': json.dumps(config).encode(),
                'runtime': runtime.name.encode(),
            }
        )
        asset_directory = f'data/{data_key}'
        output = page / asset_directory
        if not output.is_dir():
            staged = work / 'demo'
            for name, data in files.items():
                path = staged / ('files' + name)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            runtime_path = Path(relpath(runtime, output)).as_posix()
            (staged / 'config.mjs').write_text(
                f'export * from "{runtime_path}/runtime.mjs";\n'
                f'export {{startDemo}} from "{runtime_path}/demo.mjs";\n'
                f'export const runtime = new URL("{runtime_path}/", import.meta.url);\n'
                'export default {url: import.meta.url, ...'
                + json.dumps(config, indent=2)
                + '};\n'
            )
            publish_directory(staged, output)
        with atomic_output(page / 'index.html') as index:
            index.write_text(
                (WEB / 'index.html')
                .read_text()
                .replace('__DEMO_ASSETS__', asset_directory)
                .replace('__RUNTIME__', Path(relpath(runtime, page)).as_posix())
                .replace('__EMULATOR_GUIDE__', guide)
            )


def shared_files(target: Target) -> dict[str, bytes]:
    return {
        f'/demo/session/cntrl/languages/{tag}.bin': languages.pack(tag)
        for tag in catalogue.locales()
    } | {
        f'/demo/fonts/{Path(p).name}': Path(p).read_bytes()
        for p in target.font_sources.values()
    }


def runtime_path(layout: EmulatorLayout) -> Path:
    controller = layout.controller.replace('_', '-')
    return profile_layouts()[controller].with_suffix('.web.zip')


def install_runtime(
    layout: EmulatorLayout,
    target: Target,
    common: dict[str, bytes],
    site: Path,
    work: Path,
) -> Path:
    path = runtime_path(layout)
    try:
        with ZipFile(path) as archive:
            manifest = RuntimeManifest.model_validate(
                tomlkit.parse(archive.read('runtime.toml').decode())
            )
            expected = digest(common | {'target': header(target).encode()})
            if manifest.inputs != expected:
                raise EmulatorError(
                    f'{path.name} does not match the controller or its assets.'
                )
            files = {
                n: archive.read(n)
                for n in (
                    'emulator.mjs',
                    'emulator.wasm',
                    'emulator.data',
                    'LICENSE.txt',
                )
            }
            for name in archive.namelist():
                if re.fullmatch(r'font-licenses/[^/\\:]+\.txt', name):
                    files[name] = archive.read(name)
    except (OSError, KeyError, BadZipFile, ValueError) as error:
        raise EmulatorError(
            f'Cannot load {path.name}. Reinstall CNTRL. {error}'
        ) from error

    for name in ('demo.css', 'demo.mjs', 'runtime.mjs'):
        files[name] = (WEB / name).read_bytes()
    if layout.faceplate is not None:
        files[layout.faceplate.name] = layout.faceplate.read_bytes()
    output = site / 'assets' / f'{manifest.revision}-{digest(files)}'
    if not output.is_dir():
        staged = work / 'runtime'
        for name, data in files.items():
            dest = staged / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        publish_directory(staged, output)
    return output


def publish_directory(staged: Path, output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    try:
        staged.rename(output)
    except OSError:
        # Another build can publish the same version while this one is running.
        if not output.is_dir():
            raise


def digest(files: dict[str, bytes]) -> str:
    checksum = sha256()
    for name, data in sorted(files.items()):
        checksum.update(name.encode() + b'\0')
        checksum.update(sha256(data).digest())
    return checksum.hexdigest()[:16]


WEB = Path(__file__).with_name('web')


if __name__ == '__main__':
    build(tyro.cli(WebDemo))
