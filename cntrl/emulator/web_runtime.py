"""Rebuild the WebAssembly distributions from CNTRL firmware with Emscripten."""

import subprocess
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import tomlkit

from ..browser.setup_sync_store import atomic_output
from ..firmware.build_info import commit_id
from ..firmware.capabilities import header
from . import cli, web_demo


def build(controller: str, source: Path, work: Path) -> None:
    layout, path = cli.export_profile(controller, work / 'profile')
    target = cli.load_target(path)
    capabilities = header(target)
    common = web_demo.shared_files(target)
    firmware = source / 'firmware'
    revision = commit_id(source)
    if not revision:
        raise SystemExit('Build web runtimes from a CNTRL Git checkout.')
    staged = work / 'runtime'
    staged.mkdir()
    assets = work / 'common'
    for name, data in common.items():
        path = assets / name.removeprefix('/demo/')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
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
        .replace('@revision_number@', '0x' + revision)
        .replace('@CNTRL_REVISION@', revision)
    )
    subprocess.run(
        [
            'em++',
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

    manifest = web_demo.RuntimeManifest(
        revision=revision,
        inputs=web_demo.digest(common | {'target': capabilities.encode()}),
        firmware=firmware_digest(source),
    )
    (staged / 'runtime.toml').write_bytes(tomlkit.dumps(manifest.model_dump()).encode())
    destination = web_demo.runtime_path(layout)
    with atomic_output(destination) as temporary, ZipFile(temporary, 'w') as archive:
        for path in sorted(staged.rglob('*')):
            if path.is_file():
                entry = ZipInfo(path.relative_to(staged).as_posix())
                archive.writestr(entry, path.read_bytes(), compress_type=ZIP_DEFLATED)
    print(destination)


def firmware_digest(source: Path) -> str:
    firmware = source / 'firmware'
    return web_demo.digest(
        {
            p.relative_to(source).as_posix(): p.read_bytes().replace(b'\r\n', b'\n')
            for folder in ('src', 'include', 'emulator')
            for p in (firmware / folder).rglob('*')
            if p.is_file() and p.suffix in ('.h', '.inc', '.cpp')
        }
    )


if __name__ == '__main__':
    for controller in cli.profile_layouts():
        with TemporaryDirectory() as temporary:
            build(controller, Path(__file__).resolve().parents[2], Path(temporary))
