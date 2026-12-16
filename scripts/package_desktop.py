"""Build and smoke-test the desktop app for the current host."""

import os
import platform
import subprocess
import sys
import time
from importlib.metadata import distribution, version
from pathlib import Path
from shutil import copyfile, copytree, which
from tempfile import TemporaryDirectory

from cntrl.emulator.backend import build
from cntrl.emulator.cli import export_profile, load_target, profile_layouts
from cntrl.maker.morningstar.mc.emulator.profiles import MIRROR_CONTROLLERS
from cntrl.source_files import file_sha256


def package(root: Path) -> None:
    working = root / 'build' / 'desktop'
    stage = working / 'profiles'
    output = working / 'dist'
    options = [
        '--noconfirm',
        '--windowed',
        '--python-option',
        'X utf8',
        '--onedir',
        '--name',
        'CNTRL',
        '--distpath',
        str(output),
        '--workpath',
        str(working / 'work'),
        '--specpath',
        str(working),
        '--collect-binaries',
        'freetype',
        '--collect-submodules',
        'middy',
        '--collect-submodules',
        'serial.urlhandler',
        '--hidden-import',
        'cntrl.maker.morningstar.mc.flash_target',
        '--recursive-copy-metadata',
        'cntrl',
        '--copy-metadata',
        'middy',
        '--osx-bundle-identifier',
        'org.rec.cntrl',
    ]
    profiles = [(controller, False) for controller in profile_layouts()] + [
        (controller, True) for controller in MIRROR_CONTROLLERS
    ]
    for controller, mirror in profiles:
        relative = f'{controller}/mirror' if mirror else controller
        profile = stage / relative
        _, target = export_profile(controller, profile, mirror=mirror)
        executable = build(load_target(target), profile, root)
        destination = f'cntrl/emulator/profiles/{relative}'
        for path in (
            target,
            profile / 'target_capabilities.h',
            *profile.glob('fonts/*.cfont'),
        ):
            add_to = destination + ('/fonts' if path.parent.name == 'fonts' else '')
            options.extend(['--add-data', f'{path}:{add_to}'])
        options.extend(['--add-binary', f'{executable}:{destination}'])
    if sys.platform == 'linux':
        updater = linux_updater(working)
        destination = 'cntrl/maker/morningstar/mc/updater'
        options.extend(['--add-binary', f'{updater}:{destination}'])
        for path in (updater.with_suffix('.sha256'), updater.with_name('LICENSE.txt')):
            options.extend(['--add-data', f'{path}:{destination}'])
    with TemporaryDirectory(prefix='resources-', dir=working) as directory:
        resources = Path(directory)
        wheel = distribution('cntrl')
        for entry in wheel.files or ():
            if entry.parts[0] != 'cntrl' or entry.suffix == '.pyc':
                continue
            # Compiler source is used for preview cache and sync recipe hashes.
            if (
                entry.suffix == '.py'
                and entry.parts[1]
                not in ('browser', 'animation', 'fonts', 'localization')
                and len(entry.parts) != 2
            ):
                continue
            path = resources.joinpath(*entry.parts[1:])
            path.parent.mkdir(parents=True, exist_ok=True)
            copyfile(str(wheel.locate_file(entry)), path)
        subprocess.run(
            [
                sys.executable,
                '-m',
                'PyInstaller',
                *options,
                '--add-data',
                f'{resources}:cntrl',
                str(root / 'scripts/desktop_entry.py'),
            ],
            check=True,
        )
    with TemporaryDirectory(prefix='installer-', dir=working) as directory:
        staging = Path(directory)
        if sys.platform == 'darwin':
            macos_installer(output / 'CNTRL.app', staging, working)
        elif sys.platform == 'win32':
            windows_installer(output / 'CNTRL', staging, working, root)
        elif sys.platform == 'linux':
            debian_installer(output / 'CNTRL', staging, working, root)
        else:
            raise SystemExit(f'No desktop installer for {sys.platform}.')


def qualify(executable: Path, working: Path) -> None:
    report = working / 'qualification.txt'
    if report.exists():
        report.unlink()
    subprocess.run(
        [str(executable), '--qualify-desktop', str(report)],
        check=True,
        cwd=working,
        env=os.environ | {'QT_QPA_PLATFORM': 'offscreen'},
        timeout=120,
    )
    print(report.read_text())


def linux_updater(working: Path) -> Path:
    source = working / 'tytools-source'
    commit = subprocess.check_output(
        ['git', '-C', str(source), 'rev-parse', 'HEAD'], text=True
    ).strip()
    if commit != '979a86795d15cad1541f8a6bb70090e9823881e2':
        raise SystemExit('Install the pinned TyTools 0.9.9 source for the Linux build.')
    destination = working / 'tytools'
    subprocess.run(['git', 'pack-refs', '--all'], cwd=source, check=True)
    subprocess.run(['./bootstrap.sh', '--no_user'], cwd=source, check=True)
    subprocess.run(
        ['./felix', '-pFast', '--no_user', '-O', str(destination), 'tycmd'],
        cwd=source,
        check=True,
    )
    executable = destination / 'tycmd'
    banner = subprocess.check_output([str(executable), '--version'], text=True).strip()
    if not banner.startswith('tycmd 0.9.9'):
        raise SystemExit(f'Expected TyTools 0.9.9, found {banner}.')
    executable.with_suffix('.sha256').write_text(file_sha256(executable))
    copyfile(source / 'src/tytools/LICENSE.txt', destination / 'LICENSE.txt')
    return executable


def macos_installer(application: Path, staging: Path, working: Path) -> None:
    volume = staging / 'volume'
    volume.mkdir()
    subprocess.run(
        ['ditto', str(application), str(volume / application.name)], check=True
    )
    (volume / 'Applications').symlink_to('/Applications', target_is_directory=True)
    installer = working / f'CNTRL-macos-{platform.machine()}.dmg'
    create_image = [
        'hdiutil',
        'create',
        '-ov',
        '-volname',
        'CNTRL',
        '-format',
        'UDZO',
        '-srcfolder',
        str(volume),
        str(installer),
    ]
    for attempt in range(3):
        result = subprocess.run(
            create_image, capture_output=True, text=True, check=False
        )
        if result.returncode == 0:
            break
        print(result.stderr, file=sys.stderr, end='')
        if 'Resource busy' not in result.stderr or attempt == 2:
            result.check_returncode()
        time.sleep(2)
    mount = staging / 'mounted'
    subprocess.run(
        [
            'hdiutil',
            'attach',
            '-nobrowse',
            '-readonly',
            '-mountpoint',
            str(mount),
            str(installer),
        ],
        check=True,
    )
    try:
        qualify(mount / application.name / 'Contents/MacOS/CNTRL', working)
    finally:
        subprocess.run(['hdiutil', 'detach', str(mount)], check=True)


def windows_installer(
    application: Path, staging: Path, working: Path, root: Path
) -> None:
    name = 'CNTRL-windows-x64'
    program_files = Path(os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)'))
    compiler = which('ISCC.exe') or str(program_files / 'Inno Setup 6/ISCC.exe')
    subprocess.run(
        [
            compiler,
            f'/DCNTRLVersion={version("cntrl")}',
            f'/DCNTRLBundle={application}',
            f'/O{working}',
            f'/F{name}',
            str(root / 'scripts/desktop.iss'),
        ],
        check=True,
    )
    installed = staging / 'installed'
    arguments = ['/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART']
    subprocess.run(
        [str(working / f'{name}.exe'), *arguments, '/SP-', f'/DIR={installed}'],
        check=True,
        timeout=120,
    )
    try:
        qualify(installed / 'CNTRL.exe', working)
    finally:
        subprocess.run(
            [str(installed / 'unins000.exe'), *arguments], check=True, timeout=120
        )


def debian_installer(
    application: Path, staging: Path, working: Path, root: Path
) -> None:
    package_root = staging / 'package'
    control = package_root / 'DEBIAN'
    control.mkdir(parents=True)
    arch = subprocess.check_output(['dpkg', '--print-architecture'], text=True).strip()
    (control / 'control').write_text(
        f'Package: cntrl-desktop\nVersion: {version("cntrl")}\nArchitecture: {arch}\n'
        'Maintainer: CNTRL <cntrl@localhost>\n'
        'Depends: git, libasound2t64, libegl1, libopengl0, libpulse0, libudev1, '
        'libusb-1.0-0, '
        'libxcb-cursor0, libxcb-icccm4, libxcb-keysyms1, libxcb-shape0, '
        'libxkbcommon-x11-0\n'
        'Description: Set up and try your MIDI pedal\n'
    )
    copytree(application, package_root / 'usr/lib/cntrl-desktop', symlinks=True)
    desktop = package_root / 'usr/share/applications'
    desktop.mkdir(parents=True)
    copyfile(root / 'scripts/cntrl.desktop', desktop / 'cntrl.desktop')
    rules = package_root / 'usr/lib/udev/rules.d'
    rules.mkdir(parents=True)
    copyfile(
        root / 'cntrl/maker/morningstar/mc/distribution/70-cntrl-mc6-pro.rules',
        rules / '70-cntrl-mc6-pro.rules',
    )
    installer = working / f'CNTRL-linux-{arch}.deb'
    subprocess.run(
        [
            'dpkg-deb',
            '--root-owner-group',
            '--build',
            str(package_root),
            str(installer),
        ],
        check=True,
    )
    install = staging / 'installed'
    subprocess.run(['dpkg-deb', '--extract', str(installer), str(install)], check=True)
    qualify(install / 'usr/lib/cntrl-desktop/CNTRL', working)


if __name__ == '__main__':
    package(Path(__file__).resolve().parents[1])
