"""The desktop entry point for projects and their controller preview."""

import sys
from collections.abc import Callable
from contextlib import ExitStack
from pathlib import Path

import tomlkit
from pydantic import BaseModel, Field
from PySide6 import QtCore, QtGui, QtWidgets
from tomlkit.exceptions import ParseError

from ..browser import (
    devices,
    global_config,
    project,
    project_history,
    transport,
    zip_backup,
)
from ..browser.cli import SetupCopy, compile_to_file, run_setup
from ..browser.setup_sync_store import write_record
from ..file_lock import writer_lock
from ..models import Button
from . import checkpoint
from .backend import Session
from .cli import Emulate, profile_layouts, session_inputs
from .gui import EmulatorWindow
from .layout import EmulatorLayout


class Preferences(BaseModel, frozen=True):
    folder: str = ''
    project_name: str = ''
    recent: list[str] = Field(default_factory=list)
    geometry: str = ''
    draft: str = ''
    draft_setup: str = ''
    editor_focused: bool = False
    panes: str = ''


class DesktopWindow(QtWidgets.QMainWindow):
    def __init__(self, preferences_path: Path, source_root: Path) -> None:
        super().__init__()
        self.preferences_path = preferences_path
        self.source_root = source_root
        self.folder: Path | None = None
        self.preview: EmulatorWindow | None = None
        self.preview_files = ExitStack()
        self.after_preview: Callable[[], None] | None = None
        self.quitting = False
        self.setup_key = ''
        self.panes: QtWidgets.QSplitter | None = None
        self.duration = QtWidgets.QLineEdit()
        self.preferences = Preferences()
        if preferences_path.is_file():
            try:
                self.preferences = Preferences.model_validate(
                    tomlkit.parse(preferences_path.read_text())
                )
            except (OSError, ValueError, ParseError) as error:
                self.statusBar().showMessage(str(error))
        self.setWindowTitle('CNTRL')
        self.resize(1100, 750)
        if self.preferences.geometry:
            self.restoreGeometry(
                QtCore.QByteArray.fromHex(self.preferences.geometry.encode())
            )
        menu = self.menuBar().addMenu('Project')
        menu.addAction('New Project…', self.new_project)
        menu.addAction('Open Project…', self.choose_project)
        self.recent_projects = menu.addMenu('Open Recent')
        menu.addAction('Open Project Folder', self.open_folder)
        menu.addAction('Close Project', self.close_project)
        menu.addSeparator()
        menu.addAction('Quit', self.close)
        pedal = self.menuBar().addMenu('Pedal')
        pedal.addAction('Back Up Pedal…', self.back_up_pedal)
        pedal.addAction('Restore Backup…', self.restore_backup)
        self.start_page()

    def resume(self) -> None:
        if self.preferences.folder:
            folder = Path(self.preferences.folder)
            if not (folder / project.PROJECT_FILE).is_file():
                self.start_page(
                    f'Find {self.preferences.project_name or folder.name}, '
                    f'previously opened at {folder}.',
                    missing=True,
                )
            else:
                self.open_project(folder)

    def start_page(self, message: str = '', *, missing: bool = False) -> None:
        self.panes = None
        central = QtWidgets.QWidget()
        column = QtWidgets.QVBoxLayout(central)
        column.addStretch()
        heading = QtWidgets.QLabel('CNTRL')
        heading.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        column.addWidget(heading)
        description = QtWidgets.QLabel(
            message or 'Prepare a setup for your pedal and try it on screen.'
        )
        description.setWordWrap(True)
        description.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        column.addWidget(description)
        actions = QtWidgets.QHBoxLayout()
        actions.addStretch()
        buttons = [
            ('New Project…', self.new_project),
            ('Open Project…', self.choose_project),
        ]
        if missing:
            buttons.insert(0, ('Find Folder…', self.find_project))
        for label, callback in buttons:
            button = QtWidgets.QPushButton(label)
            button.clicked.connect(callback)
            actions.addWidget(button)
        actions.addStretch()
        column.addLayout(actions)
        for entry in self.preferences.recent:
            path = Path(entry)
            button = QtWidgets.QPushButton(f'{path.name}  ·  {path.parent}')
            button.clicked.connect(
                lambda checked=False, folder=path: self.open_project(folder)
            )
            column.addWidget(button, alignment=QtCore.Qt.AlignmentFlag.AlignHCenter)
        column.addStretch()
        self.setCentralWidget(central)
        self.update_recent_menu()

    def new_project(self) -> None:
        folder = QtWidgets.QFileDialog.getExistingDirectory(
            self, 'Choose Project Folder'
        )
        if not folder:
            return
        path = Path(folder)
        if (path / project.PROJECT_FILE).is_file():
            self.open_project(path)
            return
        dialog = QtWidgets.QDialog(self)
        dialog.setWindowTitle('New Project')
        form = QtWidgets.QFormLayout(dialog)
        name = QtWidgets.QLineEdit(path.name)
        controller = QtWidgets.QComboBox()
        for key, layout_path in profile_layouts().items():
            layout = EmulatorLayout.load(layout_path)
            hardware = layout.hardware()
            switches = sum(isinstance(c, Button) for c in hardware.controls)
            controller.addItem(f'{hardware.name} ({switches} switches)', key)
        form.addRow('Folder', QtWidgets.QLabel(str(path)))
        form.addRow('Name', name)
        form.addRow('Controller', controller)
        selected_sources: list[Path] = []
        source_label = QtWidgets.QLabel('Two example sounds')
        source_label.setWordWrap(True)
        form.addRow('Starting setup', source_label)
        if any(path.glob('*.toml')) or any((path / 'setup').glob('*.toml')):
            choose_sources = QtWidgets.QPushButton('Use Existing Setup Files…')
            choose_sources.clicked.connect(
                lambda: self.choose_sources(path, selected_sources, source_label)
            )
            form.addRow(choose_sources)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok
            | QtWidgets.QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if not dialog.exec():
            return
        try:
            value = project.create(
                path,
                name.text().strip() or path.name,
                str(controller.currentData()),
                sources=selected_sources or None,
            )
        except (OSError, ValueError) as error:
            self.report(error)
            return
        self.open_project(path)
        self.record_history(
            path, 'Create default setup', value.setups[value.current].sources
        )

    def choose_project(self) -> None:
        folder = QtWidgets.QFileDialog.getExistingDirectory(self, 'Open Project')
        if folder:
            self.open_project(Path(folder))

    def choose_sources(
        self, folder: Path, sources: list[Path], label: QtWidgets.QLabel
    ) -> None:
        files, _ = QtWidgets.QFileDialog.getOpenFileNames(
            self, 'Choose Setup Files', str(folder), 'TOML files (*.toml)'
        )
        if not files:
            return
        try:
            selected = [Path(p).resolve().relative_to(folder.resolve()) for p in files]
        except ValueError:
            self.report(project.ProjectError('Choose files inside the project folder.'))
            return
        sources[:] = selected
        label.setText('\n'.join(str(p) for p in selected))

    def find_project(self) -> None:
        folder = QtWidgets.QFileDialog.getExistingDirectory(self, 'Find Project Folder')
        if folder:
            self.open_project(Path(folder), relocated=True)

    def update_recent_menu(self) -> None:
        self.recent_projects.clear()
        for entry in self.preferences.recent:
            path = Path(entry)
            self.recent_projects.addAction(
                f'{path.name} · {path.parent}',
                lambda checked=False, folder=path: self.open_project(folder),
            )

    def open_project(self, folder: Path, *, relocated: bool = False) -> None:
        folder = folder.resolve()
        try:
            value = project.load(folder)
            settings = project.current_settings(folder, value)
        except (OSError, ValueError, ParseError) as error:
            self.report(error)
            return
        if self.preview is not None:
            self.after_preview = lambda: self.open_project(folder, relocated=relocated)
            self.preview.close()
            return
        self.folder = folder
        self.setup_key = value.current
        self.setWindowTitle(
            f'{value.name} · {value.setups[value.current].name} — CNTRL'
        )
        central = QtWidgets.QWidget()
        rows = QtWidgets.QHBoxLayout(central)
        panes = QtWidgets.QSplitter(self.pane_orientation())
        panes.setChildrenCollapsible(False)
        self.panes = panes
        rows.addWidget(panes)
        preview = QtWidgets.QWidget()
        self.preview_area = QtWidgets.QVBoxLayout(preview)
        panes.addWidget(preview)
        editor = QtWidgets.QWidget()
        form = QtWidgets.QFormLayout(editor)
        selections = QtWidgets.QComboBox()
        for key, setup in value.setups.items():
            selections.addItem(setup.name, key)
        selections.setCurrentIndex(selections.findData(value.current))
        selections.currentIndexChanged.connect(
            lambda: self.change_setup(str(selections.currentData()))
        )
        form.addRow('Setup', selections)
        new_setup = QtWidgets.QPushButton('New Setup…')
        new_setup.clicked.connect(self.new_setup)
        form.addRow(new_setup)
        duration = (
            self.preferences.draft
            if (
                (relocated or self.preferences.folder == str(folder))
                and self.preferences.draft_setup == value.current
            )
            else f'{settings.scrolling.horizontal_duration * 1000:g} ms'
        )
        self.duration = QtWidgets.QLineEdit(duration)
        self.duration.returnPressed.connect(self.save_duration)
        form.addRow('Horizontal scroll time', self.duration)
        apply = QtWidgets.QPushButton('Apply')
        apply.clicked.connect(self.save_duration)
        form.addRow(apply)
        copy = QtWidgets.QPushButton('Copy to Pedal…')
        copy.clicked.connect(self.copy_to_pedal)
        form.addRow(copy)
        panes.addWidget(editor)
        panes.setStretchFactor(0, 1)
        same_project = relocated or self.preferences.folder == str(folder)
        if same_project and self.preferences.panes:
            panes.restoreState(
                QtCore.QByteArray.fromHex(self.preferences.panes.encode())
            )
            panes.setOrientation(self.pane_orientation())
        self.setCentralWidget(central)
        if same_project and self.preferences.editor_focused:
            self.duration.setFocus()
        recent = [
            str(folder),
            *(
                p
                for p in self.preferences.recent
                if p != str(folder) and not (relocated and p == self.preferences.folder)
            ),
        ]
        self.preferences = self.preferences.model_copy(
            update={
                'folder': str(folder),
                'project_name': value.name,
                'recent': recent[:10],
            }
        )
        self.update_recent_menu()
        self.save_preferences()
        QtCore.QTimer.singleShot(0, self.start_preview)

    def pane_orientation(self) -> QtCore.Qt.Orientation:
        if self.width() < 850:
            return QtCore.Qt.Orientation.Vertical
        return QtCore.Qt.Orientation.Horizontal

    def resizeEvent(self, event: QtGui.QResizeEvent) -> None:
        if self.panes is not None:
            self.panes.setOrientation(self.pane_orientation())
        super().resizeEvent(event)

    def new_setup(self) -> None:
        assert self.folder is not None
        name, accepted = QtWidgets.QInputDialog.getText(self, 'New Setup', 'Name')
        if not accepted:
            return
        choice = QtWidgets.QMessageBox(self)
        choice.setWindowTitle('New Setup')
        choice.setText(f'How would you like to start {name}?')
        fresh = choice.addButton(
            'Fresh Setup', QtWidgets.QMessageBox.ButtonRole.AcceptRole
        )
        duplicate = choice.addButton(
            'Copy Current Setup', QtWidgets.QMessageBox.ButtonRole.ActionRole
        )
        choice.addButton(QtWidgets.QMessageBox.StandardButton.Cancel)
        choice.exec()
        selected = choice.clickedButton()
        if selected not in (fresh, duplicate):
            return
        try:
            value = project.add_setup(
                self.folder, name, copy_current=selected == duplicate
            )
        except (OSError, ValueError) as error:
            self.report(error)
            return
        self.open_project(self.folder)
        self.record_history(
            self.folder, f'Create setup {name}', value.setups[value.current].sources
        )

    def change_setup(self, key: str) -> None:
        assert self.folder is not None
        try:
            project.select(self.folder, key)
        except (OSError, ValueError) as error:
            self.report(error)
            return
        self.open_project(self.folder)
        self.record_history(self.folder, 'Select setup')

    def save_duration(self) -> None:
        assert self.folder is not None
        try:
            value = project.set_scroll_duration(
                self.folder, self.setup_key, self.duration.text()
            )
        except (OSError, ValueError) as error:
            self.report(error)
            return
        self.statusBar().showMessage(f'Saved in {value.setups[value.current].name}')
        self.preferences = self.preferences.model_copy(
            update={'draft': '', 'draft_setup': ''}
        )
        self.open_project(self.folder)
        self.record_history(self.folder, 'Set horizontal scroll duration')

    def record_history(
        self, folder: Path, message: str, sources: list[Path] | None = None
    ) -> None:
        try:
            project_history.record(
                folder, message, [Path(project.PROJECT_FILE), *(sources or [])]
            )
        except (OSError, ValueError) as error:
            self.statusBar().showMessage(f'Saved. Local history is pending. {error}')

    def start_preview(self) -> None:
        if self.folder is None or self.preview is not None or self.quitting:
            return
        folder = self.folder
        storage = folder / '.cntrl' / 'preview' / self.setup_key
        try:
            command = Emulate(
                setup=folder / project.PROJECT_FILE,
                storage=storage,
                source_root=self.source_root,
            )
            with ExitStack() as files:
                files.enter_context(writer_lock(storage, operation='preview'))
                layout, target, executable, storage, setup = session_inputs(
                    command, compile_to_file
                )
                state = files.enter_context(
                    checkpoint.restore(storage, executable, setup)
                )
                session = Session(layout, target, executable, state.live, setup)
                try:
                    resumed = state.replay(session)
                    session.request_record = state.append
                    if not resumed:
                        session.external_keyboard(True)
                except (OSError, ValueError):
                    session.close()
                    raise
                self.preview_files = files.pop_all()
        except (OSError, ValueError, ParseError) as error:
            self.preview_area.addWidget(
                QtWidgets.QLabel('The preview could not start.')
            )
            self.report(error)
            return
        try:
            preview = EmulatorWindow(
                session, parent=self.centralWidget(), before_cleanup=state.save
            )
        except Exception:
            session.close()
            self.preview_files.close()
            raise
        self.preview = preview
        preview.session_finished.connect(self.preview_closed)
        self.preview_area.addWidget(preview)

    def preview_closed(self) -> None:
        assert self.preview is not None
        self.preview.deleteLater()
        self.preview = None
        self.preview_files.close()
        continuation, self.after_preview = self.after_preview, None
        if self.quitting:
            self.close()
        elif continuation is not None:
            continuation()

    def close_project(self) -> None:
        if self.preview is not None:
            self.after_preview = self.close_project
            self.preview.close()
            return
        self.folder = None
        self.preferences = self.preferences.model_copy(
            update={'folder': '', 'draft': '', 'draft_setup': ''}
        )
        self.save_preferences()
        self.setWindowTitle('CNTRL')
        self.start_page()

    def open_folder(self) -> None:
        if self.folder is not None:
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(self.folder)))

    def choose_pedal(self) -> devices.Device | None:
        attached = devices.connected()
        if not attached:
            raise devices.DeviceSelectionError(
                'Connect a pedal by USB and start CNTRL firmware on it.'
            )
        if len(attached) == 1:
            return attached[0]
        labels = [f'{d.label} · {d.port}' for d in attached]
        label, accepted = QtWidgets.QInputDialog.getItem(
            self, 'Choose Pedal', 'Connected pedals', labels, editable=False
        )
        return attached[labels.index(label)] if accepted else None

    def copy_to_pedal(self) -> None:
        if self.folder is None:
            return
        try:
            if (device := self.choose_pedal()) is None:
                return
            value = project.load(self.folder)
            name = value.setups[value.current].name
            if not self.confirm(
                'Copy to Pedal',
                f'Copy {name} to {device.label}? '
                'This updates the setup if it is already on the pedal.',
            ):
                return
            run_setup(
                SetupCopy(
                    document=[str(self.folder / project.PROJECT_FILE)],
                    port=device.port,
                    overwrite=True,
                )
            )
            self.statusBar().showMessage(
                f'Copied and verified {name} on {device.label}.'
            )
            if self.confirm('Use on Pedal', f'Select {name} on {device.label} now?'):
                with transport.SerialConnection(device.port) as connection:
                    client = transport.SetupClient(connection)
                    client.select(name)
                    if client.current() != name:
                        raise transport.UsbReplyError(
                            'Could not verify the selected setup.'
                        )
                self.statusBar().showMessage(f'{name} is selected on {device.label}.')
        except (OSError, ValueError, ParseError) as error:
            self.report(error)

    def back_up_pedal(self) -> None:
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, 'Back Up Pedal', '', 'ZIP files (*.zip)'
        )
        if not path:
            return
        archive = Path(path)
        if not archive.suffix:
            archive = archive.with_suffix('.zip')
        try:
            if (device := self.choose_pedal()) is None:
                return
            include_sources = self.confirm(
                'Include Source Files',
                'Include the original project files copied to the pedal?',
            )
            zip_backup.save_backup(
                archive, device.port, include_sources=include_sources
            )
            zip_backup.verify_archive(archive)
            self.statusBar().showMessage(f'Backup saved and verified at {archive}.')
        except (OSError, ValueError) as error:
            self.report(error)

    def restore_backup(self) -> None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, 'Restore Backup', '', 'ZIP files (*.zip)'
        )
        if not path:
            return
        try:
            archive = Path(path)
            contents = zip_backup.verify_archive(archive)
            if (device := self.choose_pedal()) is None:
                return
            setups = ', '.join(contents.setups) or '(none)'
            preferences = (
                ' and device preferences' if contents.device_preferences else ''
            )
            if not self.confirm(
                'Restore Backup',
                f'Restore {setups}{preferences} from {archive.name} '
                f'({contents.controller}) onto {device.label}?',
            ):
                return
            zip_backup.run(
                zip_backup.ZipBackup(file=archive, port=device.port, restore=True)
            )
            self.statusBar().showMessage(f'Restored {archive.name} to {device.label}.')
        except (OSError, ValueError) as error:
            self.report(error)

    def confirm(self, title: str, message: str) -> bool:
        return QtWidgets.QMessageBox.question(self, title, message) == (
            QtWidgets.QMessageBox.StandardButton.Yes
        )

    def save_preferences(self) -> None:
        self.preferences_path.parent.mkdir(parents=True, exist_ok=True)
        write_record(self.preferences_path, self.preferences.model_dump())

    def report(self, error: BaseException) -> None:
        self.statusBar().showMessage(str(error))

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        if not self.quitting:
            self.quitting = True
            self.preferences = self.preferences.model_copy(
                update={
                    'geometry': bytes(self.saveGeometry().toHex().data()).decode(),
                    'draft': self.duration.text() if self.folder else '',
                    'draft_setup': self.setup_key if self.folder else '',
                    'editor_focused': self.folder is not None
                    and self.duration.hasFocus(),
                    'panes': bytes(self.panes.saveState().toHex().data()).decode()
                    if self.panes is not None
                    else '',
                }
            )
            self.save_preferences()
        if self.preview is not None:
            event.ignore()
            self.preview.close()
        else:
            event.accept()


def main(*, from_cli: bool = False) -> None:
    application = QtWidgets.QApplication(sys.argv)
    application.setApplicationName('CNTRL')
    window = DesktopWindow(
        global_config.user_path().with_name('desktop.toml'),
        Path(__file__).resolve().parents[2],
    )
    window.show()
    if from_cli:
        folder = Path.cwd()
        if (folder / project.PROJECT_FILE).is_file():
            QtCore.QTimer.singleShot(0, lambda: window.open_project(folder))
        else:
            window.start_page(f'Open a project or create one in {folder}.')
    else:
        QtCore.QTimer.singleShot(0, window.resume)
    sys.exit(application.exec())
