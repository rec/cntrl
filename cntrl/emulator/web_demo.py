"""Publish static CNTRL demos with a shared WebAssembly runtime."""

import json
import subprocess
from hashlib import sha256
from os.path import relpath
from pathlib import Path
from shutil import copyfile, copytree, which
from tempfile import TemporaryDirectory
from urllib.parse import quote

import tomlkit
import tyro
from pydantic import BaseModel, Field

from ..browser import languages
from ..browser.cli import compile_to_file
from ..browser.models import ProgramScene, Target
from ..browser.setup_sync_store import atomic_output
from ..firmware.build_info import commit_id
from ..firmware.capabilities import header
from ..fonts.catalogue import FONT_IDS
from ..localization import catalogue
from .cli import Emulate, copy_preview_assets, prepare
from .layout import EmulatorLayout


class WebPage(BaseModel, frozen=True):
    output: Path
    title: str
    input_label: str = 'Simulated MIDI input'
    emcc: str = 'em++'
    source_root: Path = Path(__file__).resolve().parents[2]


class WebDemo(WebPage, frozen=True):
    setup: Path
    demo: str = Field(default='', pattern=r'^(?:[a-z0-9]+(?:-[a-z0-9]+)*)?$')


def build(options: WebDemo) -> None:
    source = options.source_root.resolve()
    site = options.output.resolve()
    page = site / 'demos' / options.demo if options.demo else site
    site.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=site) as temporary:
        work = Path(temporary)
        layout, target, setup, storage = prepare(
            Emulate(setup=options.setup, storage=work / 'preview', source_root=source),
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
    *,
    cache: Path | None = None,
) -> None:
    source = options.source_root.resolve()
    site = options.output.resolve()
    page = page.resolve()
    site.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=site) as temporary:
        work = Path(temporary)
        common = {
            f'/demo/session/cntrl/languages/{tag}.bin': languages.pack(tag)
            for tag in catalogue.locales()
        }
        files = {k: v for k, v in files.items() if v != common.get(k)}
        arguments = ['/demo/session', '/demo/setup.bin', '1']
        for name, font in target.font_sources.items():
            path = Path(font)
            font_path = f'/demo/fonts/{path.name}'
            common[font_path] = path.read_bytes()
            arguments.extend([str(FONT_IDS[name]), font_path])
        runtime_site = cache or site
        runtime_site.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=runtime_site) as build_dir:
            built = build_runtime(
                options,
                runtime_site,
                Path(build_dir),
                header(target),
                common,
                layout.faceplate,
            )
        runtime = site / 'assets' / built.name
        if built != runtime:
            copytree(built, runtime)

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
        web = source / 'firmware' / 'emulator' / 'web'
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
                (web / 'index.html')
                .read_text()
                .replace('__DEMO_ASSETS__', asset_directory)
                .replace('__RUNTIME__', Path(relpath(runtime, page)).as_posix())
                .replace('__EMULATOR_GUIDE__', guide)
            )


def build_runtime(
    options: WebPage,
    site: Path,
    work: Path,
    capabilities: str,
    common: dict[str, bytes],
    faceplate: Path | None,
) -> Path:
    source = options.source_root.resolve()
    firmware = source / 'firmware'
    web = firmware / 'emulator' / 'web'
    revision = commit_id(source) or 'unknown'
    inputs = {
        **common,
        'target': capabilities.encode(),
        'builder': Path(__file__).read_bytes(),
        **{
            path.relative_to(source).as_posix(): path.read_bytes()
            for folder in ('src', 'include', 'emulator')
            for path in (firmware / folder).rglob('*')
            if path.is_file() and path.suffix in ('.h', '.inc', '.cpp', '.mjs', '.css')
        },
    }
    if faceplate is not None:
        inputs[faceplate.name] = faceplate.read_bytes()
    output = site / 'assets' / f'{revision}-{digest(inputs)}'
    if output.is_dir():
        return output

    if not which(options.emcc):
        raise FileNotFoundError('Activate Emscripten so em++ is on PATH.')
    staged = work / 'runtime'
    staged.mkdir()
    assets = work / 'common'
    for name, data in common.items():
        path = assets / name.removeprefix('/demo/')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    for name in ('demo.css', 'demo.mjs', 'runtime.mjs'):
        copyfile(web / name, staged / name)
    if faceplate is not None:
        copyfile(faceplate, staged / faceplate.name)
    copyfile(source / 'LICENSE', staged / 'LICENSE.txt')
    for font_notice in sorted((source / 'cntrl' / 'fonts').glob('*/*.txt')):
        if 'license' in font_notice.name.lower() or font_notice.name == 'OFL.txt':
            notices = staged / 'font-licenses'
            notices.mkdir(exist_ok=True)
            copyfile(
                font_notice,
                notices / f'{font_notice.parent.name}-{font_notice.name}',
            )
    (work / 'target_capabilities.h').write_text(capabilities)
    revision_code = source / 'cntrl/firmware/native_build/build_revision.cpp.in'
    (work / 'build_revision.cpp').write_text(
        revision_code.read_text()
        .replace('@revision_number@', '0x' + revision if revision != 'unknown' else '0')
        .replace('@CNTRL_REVISION@', revision)
    )
    subprocess.run(
        [
            options.emcc,
            '-std=c++17',
            '-O2',
            '-fexceptions',
            f'-ffile-prefix-map={source}=.',
            '-DCNTRL_EMULATOR=1',
            '-DCNTRL_FIRMWARE_REVISION',
            '-I',
            str(firmware / 'include'),
            '-I',
            str(work),
            str(firmware / 'emulator' / 'main.cpp'),
            str(firmware / 'src' / 'document.cpp'),
            str(firmware / 'src' / 'messages.cpp'),
            str(firmware / 'src' / 'midi_routing.cpp'),
            str(work / 'build_revision.cpp'),
            '-sMODULARIZE',
            '-sEXPORT_ES6',
            '-sALLOW_MEMORY_GROWTH',
            '-sSTACK_SIZE=524288',
            '-sEXPORTED_FUNCTIONS=_main,_cntrl_request,_malloc',
            '-sEXPORTED_RUNTIME_METHODS=callMain,FS,HEAPU8',
            '--preload-file',
            f'{assets}@/demo',
            '-o',
            'emulator.mjs',
        ],
        cwd=staged,
        check=True,
    )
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


if __name__ == '__main__':
    build(tyro.cli(WebDemo))
