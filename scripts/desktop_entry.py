"""Launch the frozen app or exercise its first-use flow for qualification."""

import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6 import QtCore, QtWidgets

from cntrl.browser import project
from cntrl.browser.cli import compile_to_file
from cntrl.emulator.backend import Session
from cntrl.emulator.cli import Emulate, bundled_profile, profile_layouts, session_inputs
from cntrl.emulator.desktop import DesktopWindow, main
from cntrl.emulator.installation import run
from cntrl.firmware.distribution import controller_directory
from cntrl.maker.morningstar.mc.emulator.profiles import MIRROR_CONTROLLERS
from cntrl.maker.morningstar.mc.firmware_upload import updater_path


def qualify(report: Path) -> None:
    application = QtWidgets.QApplication(['CNTRL'])
    with TemporaryDirectory(prefix='cntrl-desktop-') as name:
        folder = Path(name)
        window = DesktopWindow(folder / 'preferences.toml', folder)
        controllers = iter(profile_layouts())
        results: list[str] = []
        if sys.platform == 'linux':
            version = subprocess.check_output(
                [str(updater_path()), '--version'], text=True
            ).strip()
            results.append(f'Firmware updater: {version}')

        def verify() -> None:
            assert window.folder is not None
            controller = project.load(window.folder).controller
            if window.preview is None:
                report.write_text(window.statusBar().currentMessage())
                application.exit(1)
                return
            results.append(f'{controller}: embedded native preview opened')
            if controller in MIRROR_CONTROLLERS:
                try:
                    check_mirror(controller, window.folder)
                except (OSError, ValueError, subprocess.SubprocessError) as error:
                    report.write_text(str(error))
                    application.exit(1)
                    return
                results.append(f'{controller}: bundled pedal mirror opened')
            open_next()

        def check_mirror(controller: str, project_path: Path) -> None:
            if bundled_profile(controller, mirror=True) is None:
                raise ValueError(f'{controller}: packaged mirror profile is missing')
            storage = folder / 'mirror-check'
            storage.mkdir()
            setup = storage / 'pedal-setup.bin'
            value = project.load(project_path)
            physical_target = controller_directory(controller) / 'target.toml'
            inputs, _ = project.source_inputs(project_path, value, physical_target)
            compile_to_file(inputs, setup)
            command = Emulate(controller=controller, setup=setup, storage=storage)
            layout, target, binary, storage, setup = session_inputs(
                command, compile_to_file, saved_mirror=True
            )
            with Session(layout, target, binary, storage, setup) as session:
                session.advance(1_000_000)
                if not any(any(frame) for frame in session.frames.values()):
                    raise ValueError(f'{controller}: packaged mirror did not draw')

        def open_next() -> None:
            controller = next(controllers, None)
            if controller is None:
                report.write_text('\n'.join(results) + '\n')
                window.close()
                return
            destination = folder / controller
            project.create(destination, 'Qualification Ā', controller)
            if window.preview is None:
                open_project(destination)
            else:
                window.preview.session_finished.connect(
                    lambda: open_project(destination)
                )
                window.preview.close()

        def open_project(destination: Path) -> None:
            window.open_project(destination)
            QtCore.QTimer.singleShot(0, verify)

        if not profile_layouts():
            report.write_text('The package contains no controller profiles.')
            sys.exit(1)
        window.show()
        QtCore.QTimer.singleShot(0, open_next)
        sys.exit(application.exec())


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--qualify-desktop':
        qualify(Path(sys.argv[2]))
    elif len(sys.argv) == 3 and sys.argv[1] == '--install-firmware':
        run(Path(sys.argv[2]))
    else:
        main()
