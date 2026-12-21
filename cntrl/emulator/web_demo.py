"""Build a static browser demo from a CNTRL setup and the shared emulator."""

import json
import subprocess
from pathlib import Path
from shutil import copyfile, copytree
from tempfile import TemporaryDirectory

import tomlkit
import tyro
from pydantic import BaseModel

from ..browser.cli import compile_to_file
from ..browser.models import ProgramScene
from ..firmware.build_info import commit_id
from ..firmware.capabilities import header
from ..fonts.catalogue import FONT_IDS
from .cli import Emulate, copy_preview_assets, prepare


class WebDemo(BaseModel, frozen=True):
    setup: Path
    output: Path
    title: str
    input_label: str = 'Simulated MIDI input'
    emcc: str = 'em++'
    source_root: Path = Path(__file__).resolve().parents[2]


def build(options: WebDemo) -> None:
    source = options.source_root.resolve()
    site = options.output.resolve()
    revision = commit_id(source) or 'unknown'
    asset_directory = f'assets/{revision}'
    output = site / asset_directory
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=site.parent) as temporary:
        work = Path(temporary)
        layout, target, setup, storage = prepare(
            Emulate(setup=options.setup, storage=work / 'preview', source_root=source),
            compile_to_file,
        )
        copy_preview_assets(setup, storage)
        assets = work / 'assets'
        (assets / 'fonts').mkdir(parents=True)
        copyfile(setup, assets / 'setup.bin')
        copytree(storage / 'cntrl', assets / 'session' / 'cntrl')
        arguments = ['/demo/session', '/demo/setup.bin', '1']
        for name, font in target.font_sources.items():
            path = Path(font)
            copyfile(path, assets / 'fonts' / path.name)
            arguments.extend([str(FONT_IDS[name]), f'/demo/fonts/{path.name}'])
        endpoints = {e.name: e.route for e in target.midi_endpoints}
        document = tomlkit.parse(options.setup.read_text())
        scenes = [
            ProgramScene.model_validate(s) for s in document.get('program_scenes', [])
        ]
        dimensions: dict[str, float | str] = {
            'width': layout.width,
            'height': layout.height,
        }
        if layout.faceplate is not None:
            copyfile(layout.faceplate, output / layout.faceplate.name)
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
        }
        web = source / 'firmware' / 'emulator' / 'web'
        for name in ('demo.css', 'demo.mjs', 'runtime.mjs'):
            copyfile(web / name, output / name)
        (site / 'index.html').write_text(
            (web / 'index.html').read_text().replace('__DEMO_ASSETS__', asset_directory)
        )
        (output / 'config.mjs').write_text(
            'export default ' + json.dumps(config, indent=2) + '\n'
        )
        copyfile(source / 'LICENSE', output / 'LICENSE.txt')
        for font_notice in sorted((source / 'cntrl' / 'fonts').glob('*/*.txt')):
            if 'license' in font_notice.name.lower() or font_notice.name == 'OFL.txt':
                notices = output / 'font-licenses'
                notices.mkdir(exist_ok=True)
                copyfile(
                    font_notice,
                    notices / f'{font_notice.parent.name}-{font_notice.name}',
                )
        (work / 'target_capabilities.h').write_text(header(target))
        revision_code = source / 'cntrl/firmware/native_build/build_revision.cpp.in'
        (work / 'build_revision.cpp').write_text(
            revision_code.read_text()
            .replace(
                '@revision_number@', '0x' + revision if revision != 'unknown' else '0'
            )
            .replace('@CNTRL_REVISION@', revision)
        )
        firmware = source / 'firmware'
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
                '-sEXPORTED_RUNTIME_METHODS=callMain,HEAPU8',
                '--preload-file',
                f'{assets}@/demo',
                '-o',
                'emulator.mjs',
            ],
            cwd=output,
            check=True,
        )


if __name__ == '__main__':
    build(tyro.cli(WebDemo))
