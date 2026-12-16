"""Launch the frozen app or exercise its first-use flow for qualification."""

import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6 import QtCore, QtWidgets

from cntrl.browser import project
from cntrl.emulator.cli import profile_layouts
from cntrl.emulator.desktop import DesktopWindow, main
from cntrl.emulator.installation import run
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
            open_next()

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
