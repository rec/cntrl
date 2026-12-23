"""The desktop entry point for projects and their controller preview."""

import subprocess
import sys
from collections.abc import Callable
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import tomlkit
from pydantic import BaseModel, Field, JsonValue
from PySide6 import QtCore, QtGui, QtWidgets
from tomlkit.exceptions import ParseError

from .. import flash
from ..browser import (
    data_files,
    devices,
    global_config,
    project,
    project_history,
    project_songs,
    project_sync,
    resolved,
    setup_bundle,
    setup_sync,
    songs,
    transport,
    zip_backup,
)
from ..browser.cli import SetupCopy, SetupDownload, compile_to_file, run_setup
from ..browser.models import ControlChange, PageRegion, Setup
from ..browser.setup_sync_store import digest, read_review, write_record
from ..browser.state import Section
from ..file_lock import writer_lock
from ..models import Button
from . import checkpoint, installation, mirror
from .backend import Session
from .cli import Emulate, profile_layouts, session_inputs
from .controller_picker import ControllerPicker
from .gui import EmulatorWindow
from .layout import EmulatorLayout
from .page_editor import PageDraft, PageEditor
from .pedal_review import PedalReview, shown_value
from .sequence_editor import SequenceDraft, SequenceEditor
from .sound_editor import SoundDraft, SoundEditor
from .switch_editor import SwitchDraft, SwitchEditor


class PedalCopy(BaseModel, frozen=True):
    device: devices.Device
    upload: project_sync.PendingUpload


class PedalPreview(BaseModel, frozen=True):
    controller: str
    directory: Path
    setup_name: str
    label: str


class Preferences(BaseModel, frozen=True):
    folder: str = ''
    project_name: str = ''
    recent: list[str] = Field(default_factory=list)
    geometry: str = ''
    draft: str = ''
    draft_setup: str = ''
    editor_focused: bool = False
    panes: str = ''
    switch_draft: SwitchDraft | None = None
    authoring_draft: SoundDraft | PageDraft | SequenceDraft | None = None
    pedal_review: Path | None = None
    review_choices: list[str] = Field(default_factory=list)
    review_serial: str = ''
    review_scroll: int = 0
    installation_request: Path | None = None
    pedal_copy: PedalCopy | None = None
    pedal_preview: PedalPreview | None = None


class DesktopWindow(QtWidgets.QMainWindow):
    def __init__(self, preferences_path: Path, source_root: Path) -> None:
        super().__init__()
        self.preferences_path = preferences_path
        self.source_root = source_root
        self.folder: Path | None = None
        self.preview: EmulatorWindow | None = None
        self.preview_bundle: Path | None = None
        self.preview_files = ExitStack()
        self.after_preview: Callable[[], None] | None = None
        self.switch_editor: SwitchEditor | None = None
        self.authoring_dialog: QtWidgets.QDialog | None = None
        self.capture_draft: (
            Callable[[], SoundDraft | PageDraft | SequenceDraft] | None
        ) = None
        self.pedal_review: PedalReview | None = None
        self.installation_process: subprocess.Popen[bytes] | None = None
        self.installation_timer = QtCore.QTimer(self)
        self.installation_timer.timeout.connect(self.check_installation)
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
        menu = self.menuBar().addMenu('&File')
        menu.addAction('&New…', self.new_project).setShortcuts(
            QtGui.QKeySequence.StandardKey.New
        )
        menu.addAction('&Open…', self.choose_project).setShortcuts(
            QtGui.QKeySequence.StandardKey.Open
        )
        self.recent_projects = menu.addMenu('Open Recent')
        self.find_project_action = menu.addAction('Find Folder…', self.find_project)
        self.find_project_action.setVisible(False)
        menu.addAction('Open Project Folder', self.open_folder)
        menu.addAction('Reload Files', self.reload_project)
        menu.addAction('Add Config File…', self.add_config)
        menu.addAction('Edit State…', self.edit_state)
        menu.addAction('History…', self.show_history)
        menu.addAction('Undo Last Setup Edit…', self.undo_edit)
        menu.addAction('Save Setup Edits to a File…', self.save_changes_to_file)
        menu.addAction('Close Project', self.close_project)
        menu.addSeparator()
        menu.addAction('Quit', self.close)
        pedal = self.menuBar().addMenu('Pedal')
        pedal.addAction('Preview Pedal…', self.preview_pedal)
        pedal.addAction('Preview Project', self.preview_project)
        pedal.addAction('Import Pedal Setup…', self.import_pedal_setup)
        pedal.addAction('Install CNTRL Firmware…', self.install_firmware)
        pedal.addAction('Check Interrupted Copy', self.check_pedal_copy)
        pedal.addAction('Back Up Pedal…', self.back_up_pedal)
        pedal.addAction('Restore Backup…', self.restore_backup)
        library = self.menuBar().addMenu('Songs')
        library.addAction('Add Song…', self.add_song)
        library.addAction('Add Setlist…', self.add_setlist)
        library.addAction(
            'Review Songs from Pedal…',
            lambda: self.get_pedal_changes(include_songs=True),
        )
        library.addAction('Copy Songs to Pedal…', self.copy_song_library)
        self.start_page()
        if self.preferences.installation_request is not None:
            self.statusBar().showMessage('Checking the firmware installation.')
            self.installation_timer.start(1000)

    def resume(self, directory: Path | None = None) -> None:
        if directory is not None:
            if (directory / project.PROJECT_FILE).is_file():
                self.open_project(directory)
        elif self.preferences.folder:
            folder = Path(self.preferences.folder)
            if not (folder / project.PROJECT_FILE).is_file():
                self.start_page(
                    f'Find {self.preferences.project_name or folder.name}, '
                    f'previously opened at {folder}, using File → Find Folder.',
                )
            else:
                self.open_project(folder)
        if self.folder is None:
            QtCore.QTimer.singleShot(0, self.start_starter_preview)
        if directory is None and self.preferences.pedal_copy is not None:
            QtCore.QTimer.singleShot(0, self.check_pedal_copy)

    def start_page(self, missing_project: str = '') -> None:
        self.panes = None
        central = QtWidgets.QWidget()
        column = QtWidgets.QVBoxLayout(central)
        if missing_project:
            description = QtWidgets.QLabel(missing_project)
            description.setWordWrap(True)
            column.addWidget(description)
        preview = QtWidgets.QWidget()
        self.preview_area = QtWidgets.QVBoxLayout(preview)
        self.preview_area.setContentsMargins(0, 0, 0, 0)
        column.addWidget(preview)
        self.setCentralWidget(central)
        self.find_project_action.setVisible(bool(missing_project))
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
        try:
            attached = {d.name.casefold() for d in devices.connected()}
        except devices.DeviceSelectionError:
            attached = set()
        detected: list[str] = []
        for key, layout_path in profile_layouts().items():
            layout = EmulatorLayout.load(layout_path)
            hardware = layout.hardware()
            switches = sum(isinstance(c, Button) for c in hardware.controls)
            label = f'{hardware.name} ({switches} switches)'
            if any(
                hardware.name.casefold().split()[-2:] == n.split()[-2:]
                for n in attached
            ):
                detected.append(key)
                label += ' · Connected'
            controller.addItem(label, key)
        if len(detected) == 1:
            controller.setCurrentIndex(controller.findData(detected[0]))
        form.addRow('Folder', QtWidgets.QLabel(str(path)))
        form.addRow('Name', name)
        form.addRow('Controller', controller)
        selected_sources: list[Path] = []
        source_label = QtWidgets.QLabel('Empty')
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
            project.create(
                path,
                name.text().strip() or path.name,
                str(controller.currentData()),
                sources=selected_sources or None,
            )
        except (OSError, ValueError) as error:
            self.report(error)
            return
        self.open_project(path)
        self.record_history(path, 'Create project', selected_sources)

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
                f'{self.project_name(path)} · {path}',
                lambda checked=False, folder=path: self.open_project(folder),
            )

    def project_name(self, folder: Path) -> str:
        try:
            return project.load(folder).name
        except ValueError:
            return folder.name

    def open_project(self, folder: Path, *, relocated: bool = False) -> None:
        folder = folder.resolve()
        conflict: project.FileChanges | None = None
        try:
            value = project.load(folder)
            try:
                settings = (
                    project.current_settings(folder, value) if value.current else None
                )
            except project.FileChanges as error:
                conflict = error
                settings = project.current_settings(folder, value, check_files=False)
        except (OSError, ValueError, ParseError) as error:
            self.report(error)
            return
        if self.switch_editor is not None and (
            self.folder != folder or self.setup_key != value.current
        ):
            self.switch_editor.reject()
        if self.pedal_review is not None and (
            self.folder != folder or self.setup_key != value.current
        ):
            self.pedal_review.reject()
        if self.preview is not None:
            self.after_preview = lambda: self.open_project(folder, relocated=relocated)
            self.preview.close()
            return
        self.folder = folder
        self.find_project_action.setVisible(False)
        self.setup_key = value.current
        self.setWindowTitle(f'{value.name} · {value.current or "No setup"} — CNTRL')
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
        for key in value.setup:
            selections.addItem(key, key)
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
            if settings
            else ''
        )
        self.duration = QtWidgets.QLineEdit(duration)
        self.duration.returnPressed.connect(self.save_duration)
        form.addRow('Horizontal scroll time', self.duration)
        apply = QtWidgets.QPushButton('Apply')
        apply.clicked.connect(self.save_duration)
        form.addRow(apply)
        if conflict is not None:
            review_files = QtWidgets.QPushButton('Review File Changes…')
            review_files.clicked.connect(
                lambda checked=False, changes=conflict: self.review_file_changes(
                    changes
                )
            )
            form.addRow(review_files)
            self.report(conflict)
        edit_switch = QtWidgets.QPushButton('Edit Switches…')
        edit_switch.clicked.connect(self.edit_switch)
        form.addRow(edit_switch)
        edit_expression = QtWidgets.QPushButton('Assign Expression Pedal…')
        edit_expression.clicked.connect(self.edit_expression)
        form.addRow(edit_expression)
        add_sound = QtWidgets.QPushButton('Add Sound…')
        add_sound.clicked.connect(self.add_sound)
        form.addRow(add_sound)
        edit_pages = QtWidgets.QPushButton('Reorder Pages…')
        edit_pages.clicked.connect(self.edit_pages)
        form.addRow(edit_pages)
        midi = QtWidgets.QPushButton('Connect or Disconnect MIDI Instrument…')
        midi.clicked.connect(self.connect_midi_instrument)
        form.addRow(midi)
        copy = QtWidgets.QPushButton('Copy to Pedal…')
        copy.clicked.connect(self.copy_to_pedal)
        form.addRow(copy)
        pull = QtWidgets.QPushButton('Get Changes from Pedal…')
        pull.clicked.connect(self.get_pedal_changes)
        form.addRow(pull)
        if not value.current:
            for widget in editor.findChildren(QtWidgets.QWidget):
                if widget is not new_setup:
                    widget.hide()
            self.preview_area.addWidget(
                QtWidgets.QLabel('Add a setup config or create a new setup.')
            )
        add = QtWidgets.QPushButton('Add Config File…')
        add.clicked.connect(self.add_config)
        form.addRow(add)
        panes.addWidget(editor)
        panes.setStretchFactor(0, 1)
        same_project = relocated or self.preferences.folder == str(folder)
        if not same_project:
            self.preferences = self.preferences.model_copy(
                update={'pedal_preview': None}
            )
        editor.setEnabled(self.preferences.pedal_preview is None)
        if not same_project or self.preferences.draft_setup != value.current:
            self.preferences = self.preferences.model_copy(
                update={
                    'switch_draft': None,
                    'authoring_draft': None,
                    'pedal_review': None,
                    'review_choices': [],
                    'review_serial': '',
                    'review_scroll': 0,
                }
            )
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
        if value.current or self.preferences.pedal_preview is not None:
            QtCore.QTimer.singleShot(0, self.start_preview)

    def choose_section(self, title: str) -> Section | None:
        if self.folder is None:
            self.statusBar().showMessage('Open a project first.')
            return None
        section, ok = QtWidgets.QInputDialog.getItem(
            self, title, 'Section', [s.value for s in Section], 0, False
        )
        return Section(section) if ok else None

    def add_config(self) -> None:
        section = self.choose_section('Add Config File')
        if section is None or self.folder is None:
            return
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, 'Add Config File', str(self.folder), 'TOML files (*.toml)'
        )
        if not path:
            return
        name = ''
        if section == Section.setup:
            name, ok = QtWidgets.QInputDialog.getText(
                self,
                'Add Config File',
                'Existing or new setup',
                text=self.setup_key or Path(path).stem,
            )
            if not ok:
                return
        try:
            project.update_state(self.folder, section, configs=[Path(path)], name=name)
        except (OSError, ValueError, ParseError) as error:
            self.report(error)
            return
        self.record_history(self.folder, f'Add {Path(path).name}')
        self.open_project(self.folder)

    def edit_state(self) -> None:
        section = self.choose_section('Edit State')
        if section is None or self.folder is None:
            return
        field, ok = QtWidgets.QInputDialog.getText(self, 'Edit State', 'Field')
        if not ok:
            return
        expression, ok = QtWidgets.QInputDialog.getMultiLineText(
            self, 'Edit State', 'TOML value'
        )
        if not ok:
            return
        try:
            project.edit_field(self.folder, section, field, expression)
        except (OSError, ValueError, ParseError) as error:
            self.report(error)
            return
        self.record_history(self.folder, f'Edit {section} {field}')
        self.open_project(self.folder)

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
        duplicate.setEnabled(bool(self.setup_key))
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
            self.folder, f'Create setup {name}', value.selected().configs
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
                self.folder,
                self.setup_key,
                self.duration.text(),
                target=self.preview.session.target
                if self.preview is not None
                else None,
            )
        except (OSError, ValueError) as error:
            self.report(error)
            return
        self.statusBar().showMessage(f'Saved in {value.current}')
        self.preferences = self.preferences.model_copy(
            update={'draft': '', 'draft_setup': ''}
        )
        self.open_project(self.folder)
        self.record_history(self.folder, 'Set horizontal scroll duration')

    def edit_switch(self) -> None:
        if self.folder is None or self.preview is None or self.preview.closing:
            return
        if self.switch_editor is not None:
            self.switch_editor.activateWindow()
            return
        try:
            value = project.load(self.folder)
            settings = project.current_settings(self.folder, value)
            target = self.preview.session.target
            labels = [
                target.button_labels.get(b, b)
                for b in target.buttons
                if b != target.controls.back
            ]
            dialog = SwitchEditor(settings, labels, self)
            if not settings.patches and dialog.controller.count() == 1:
                raise project.ProjectError(
                    'Add a sound or named MIDI controller first.'
                )
        except (OSError, ValueError, ParseError) as error:
            self.report(error)
            return
        self.switch_editor = dialog
        dialog.finished.connect(self.finish_switch)
        dialog.show()
        if self.preferences.switch_draft is not None:
            dialog.restore(self.preferences.switch_draft)

    def finish_switch(self, result: int) -> None:
        dialog = self.switch_editor
        self.switch_editor = None
        if dialog is None:
            return
        if result == QtWidgets.QDialog.DialogCode.Accepted and self.folder is not None:
            choice = dialog.draft()
            name, assignment = project.find_switch(dialog.settings, choice.switch)
            advanced = set(assignment) - {
                'name',
                'display_name',
                'switch_label',
                'style',
                'mode',
                'button',
                'on',
                'steps',
            }
            if advanced and not self.confirm(
                'Replace Switch Action',
                f'Replace {name} and its additional switch actions?',
            ):
                dialog.deleteLater()
                return
            try:
                control = (
                    ControlChange(
                        type='control-change',
                        instrument=choice.instrument,
                        controller=choice.controller,
                        value=choice.value,
                    )
                    if choice.controller
                    else None
                )
                project.set_switch(
                    self.folder,
                    self.setup_key,
                    choice.switch,
                    choice.first,
                    choice.second,
                    additional=choice.additional,
                    control=control,
                    target=self.preview.session.target
                    if self.preview is not None
                    else None,
                )
            except (OSError, ValueError, ParseError) as error:
                self.statusBar().showMessage(str(error))
                self.switch_editor = dialog
                dialog.show()
                return
            self.preferences = self.preferences.model_copy(
                update={'switch_draft': None}
            )
            self.record_history(self.folder, f'Change switch {choice.switch}')
            self.statusBar().showMessage(f'Saved in {self.setup_key}')
            self.open_project(self.folder)
        dialog.deleteLater()

    def edit_expression(self) -> None:
        if self.folder is None or self.preview is None or self.preview.closing:
            return
        try:
            target = self.preview.session.target
            settings = project.current_settings(self.folder, project.load(self.folder))
            picker = ControllerPicker(settings)
            if not picker.count():
                raise project.ProjectError(
                    'Add an instrument with named controllers first.'
                )
            ports = [
                name
                for name, roles in target.trs_ports.items()
                if 'expression' in roles
                and settings.trs_ports.get(name, 'expression') == 'expression'
            ]
            if not ports:
                raise project.ProjectError(
                    'No expression input is available in this setup.'
                )
            with_dialog = QtWidgets.QDialog(self)
            with_dialog.setWindowTitle('Assign Expression Pedal')
            form = QtWidgets.QFormLayout(with_dialog)
            jack = QtWidgets.QComboBox()
            jack.addItems(ports)
            form.addRow('Input', jack)
            form.addRow('MIDI controller', picker)

            def show_assignment() -> None:
                assignment = settings.page_settings.expression.get(jack.currentText())
                if assignment and isinstance(assignment.controller, str):
                    picker.select(assignment.instrument or '', assignment.controller)

            jack.currentTextChanged.connect(show_assignment)
            show_assignment()
            actions = QtWidgets.QDialogButtonBox(
                QtWidgets.QDialogButtonBox.StandardButton.Ok
                | QtWidgets.QDialogButtonBox.StandardButton.Cancel
            )
            actions.accepted.connect(with_dialog.accept)
            actions.rejected.connect(with_dialog.reject)
            form.addRow(actions)
            if not with_dialog.exec():
                return
            instrument, controller = picker.currentData()
            project.set_expression(
                self.folder,
                self.setup_key,
                jack.currentText(),
                instrument,
                controller,
                target=target,
            )
        except (OSError, ValueError, ParseError) as error:
            self.report(error)
            return
        self.record_history(self.folder, f'Assign expression to {controller}')
        self.open_project(self.folder)

    def add_sound(self) -> None:
        if self.folder is None or self.preview is None or self.preview.closing:
            return
        try:
            value = project.load(self.folder)
            settings = project.current_settings(self.folder, value)
            dialog = SoundEditor(settings, self.preview.session.target, self)
            if isinstance(draft := self.preferences.authoring_draft, SoundDraft):
                dialog.restore(draft)
            while self.run_editor(dialog, dialog.draft):
                try:
                    name, patch, instrument = dialog.sound()
                    project.add_sound(
                        self.folder,
                        self.setup_key,
                        name,
                        patch,
                        instrument,
                        target=self.preview.session.target,
                    )
                except (OSError, ValueError, ParseError) as error:
                    QtWidgets.QMessageBox.warning(dialog, 'Add Sound', str(error))
                else:
                    self.record_history(self.folder, f'Add sound {name}')
                    self.open_project(self.folder)
                    return
        except (OSError, ValueError, ParseError) as error:
            self.report(error)

    def show_history(self) -> None:
        if self.folder is None:
            return
        try:
            entries = project_history.revisions(self.folder)
        except (OSError, ValueError) as error:
            self.report(error)
            return
        dialog = QtWidgets.QDialog(self)
        dialog.setWindowTitle('Project History')
        layout = QtWidgets.QVBoxLayout(dialog)
        history = QtWidgets.QListWidget()
        history.addItems([subject for _, subject in entries])
        layout.addWidget(history)
        button = QtWidgets.QPushButton('Close')
        button.clicked.connect(dialog.accept)
        layout.addWidget(button)
        dialog.exec()

    def edit_pages(self) -> None:
        if self.folder is None or self.preview_bundle is None:
            return
        try:
            name = self.setup_key
            binary = setup_bundle.unpack(self.preview_bundle.read_bytes())[name]
            compiled = Setup.model_validate(tomlkit.parse(resolved.export(binary)))
            dialog = PageEditor(compiled.regions, self)
            if isinstance(draft := self.preferences.authoring_draft, PageDraft):
                dialog.restore(draft)
            if not self.run_editor(dialog, dialog.draft):
                return
            fields: dict[str, JsonValue] = {
                f'regions.{region}': PageRegion(pages=pages).model_dump(mode='json')
                for region, pages in dialog.regions.items()
            }
            if compiled.layout is not None:
                fields.update(
                    (f'layout.{field}', setting)
                    for field, setting in compiled.layout.model_dump(
                        mode='json', exclude_none=True
                    ).items()
                )
            project.save_changes(
                self.folder,
                self.setup_key,
                fields,
                target=self.preview.session.target
                if self.preview is not None
                else None,
            )
        except (OSError, ValueError, ParseError) as error:
            self.report(error)
            return
        self.record_history(self.folder, 'Reorder pages')
        self.open_project(self.folder)

    def undo_edit(self) -> None:
        if self.folder is None:
            return
        try:
            value = project.load(self.folder)
            setup = value.selected()
            prior, subject = project_history.prior_setup(
                self.folder, value.current, setup
            )
            if not self.confirm(
                'Undo Last Setup Edit', f'Return {value.current} to “{subject}”?'
            ):
                return
            project.save_changes(
                self.folder,
                value.current,
                prior.edits,
                previous=setup,
                removed=prior.removed,
                target=self.preview.session.target
                if self.preview is not None
                else None,
            )
        except (OSError, ValueError, ParseError) as error:
            self.report(error)
            return
        self.record_history(self.folder, f'Undo last edit to {value.current}')
        self.open_project(self.folder)

    def save_changes_to_file(self) -> None:
        if self.folder is None:
            return
        try:
            value = project.load(self.folder)
            setup = value.selected()
            if not setup.edits and not setup.removed:
                raise project.ProjectError('This setup has no edits to move to a file.')
            suggested = self.folder / 'setup' / f'{value.current}-changes.toml'
            path, _ = QtWidgets.QFileDialog.getSaveFileName(
                self,
                'Save Setup Edits to a File',
                str(suggested),
                'TOML files (*.toml)',
                options=QtWidgets.QFileDialog.Option.DontConfirmOverwrite,
            )
            if not path:
                return
            destination = Path(path)
            if destination.exists():
                setups = ', '.join(project.source_consumers(self.folder, destination))
                if not setups or not self.confirm(
                    'Update Source File',
                    f'Apply these edits to {destination.name}? '
                    f'This file is used by {setups}.',
                ):
                    return
                file = project.promote_into_source(
                    self.folder, value.current, destination
                )
            else:
                file = project.promote_changes(self.folder, value.current, destination)
        except (OSError, ValueError, ParseError) as error:
            self.report(error)
            return
        self.record_history(
            self.folder, f'Save {value.current} changes to {file.name}', [file]
        )
        self.open_project(self.folder)

    def record_history(
        self, folder: Path, message: str, sources: list[Path] | None = None
    ) -> None:
        try:
            project_history.record(
                folder, message, [Path(project.PROJECT_FILE), *(sources or [])]
            )
        except (OSError, ValueError) as error:
            self.statusBar().showMessage(f'Saved. Local history is pending. {error}')

    def start_starter_preview(self) -> None:
        if self.folder is None:
            self.start_preview()

    def start_preview(self) -> None:
        if self.preview is not None or self.quitting:
            return
        folder = self.folder
        pedal = self.preferences.pedal_preview if folder is not None else None
        try:
            with ExitStack() as files:
                if folder is None:
                    storage = Path(
                        files.enter_context(TemporaryDirectory(prefix='cntrl-starter-'))
                    )
                    source = storage / 'starter.toml'
                    source.write_text(tomlkit.dumps(project.STARTER))
                elif pedal is None:
                    storage = project_songs.preview_storage(folder, 'preview')
                    source = folder / project.PROJECT_FILE
                else:
                    storage = folder / pedal.directory
                    source = storage / 'pedal-setup.bin'
                command = Emulate(
                    setup=source,
                    controller=pedal.controller if pedal is not None else None,
                    storage=storage,
                    source_root=self.source_root,
                )
                files.enter_context(writer_lock(storage, operation='preview'))
                layout, target, executable, storage, setup = session_inputs(
                    command,
                    compile_to_file,
                    saved_mirror=pedal is not None,
                    native_cache=self.preferences_path.parent / 'native-cache',
                )
                library = (
                    project_songs.prepare(folder, target, storage)
                    if folder is not None and pedal is None
                    else None
                )
                state = (
                    files.enter_context(
                        checkpoint.restore(storage, executable, setup, library)
                    )
                    if folder is not None
                    else None
                )
                session = Session(
                    layout, target, executable, state.live if state else storage, setup
                )
                try:
                    resumed = state is not None and state.replay(session)
                    if state is not None:
                        session.request_record = state.append
                    if not resumed:
                        session.external_keyboard(True)
                except (OSError, ValueError):
                    session.close()
                    raise
                self.preview_files = files.pop_all()
        except (
            OSError,
            ValueError,
            ParseError,
            subprocess.CalledProcessError,
        ) as error:
            self.preview_area.addWidget(
                QtWidgets.QLabel('The preview could not start.')
            )
            self.report(error)
            return
        try:
            preview = EmulatorWindow(
                session,
                parent=self.centralWidget(),
                before_cleanup=state.save if state else None,
                allow_host_midi=folder is not None,
            )
        except Exception:
            session.close()
            self.preview_files.close()
            raise
        self.preview = preview
        self.preview_bundle = setup
        preview.session_finished.connect(self.preview_closed)
        self.preview_area.addWidget(preview)
        if pedal is not None:
            self.preview_area.insertWidget(
                0,
                QtWidgets.QLabel(f'Pedal preview · {pedal.label} · {pedal.setup_name}'),
            )
            return
        controls = target.controls
        advance = next(
            (b for b, a in controls.app_actions.items() if a == 'next-patch'), None
        )
        send = next(
            (b for b, a in controls.app_actions.items() if a == 'activate-selection'),
            None,
        )
        if advance is not None and send is not None:
            next_label = target.button_labels.get(advance, advance)
            send_label = target.button_labels.get(send, send)
            hint = QtWidgets.QLabel(
                f'On Browser, press {next_label} to highlight a sound, '
                f'then {send_label} to send its program change. '
                'See the message in MIDI and errors.'
            )
            hint.setWordWrap(True)
            self.preview_area.insertWidget(0, hint)
        if folder is None:
            return
        if self.preferences.switch_draft is not None:
            self.edit_switch()
        if self.preferences.pedal_review is not None:
            self.open_pedal_review()
        if isinstance(draft := self.preferences.authoring_draft, SoundDraft):
            QtCore.QTimer.singleShot(0, self.add_sound)
        elif isinstance(draft, PageDraft):
            QtCore.QTimer.singleShot(0, self.edit_pages)
        elif isinstance(draft, SequenceDraft):
            QtCore.QTimer.singleShot(
                0, self.add_song if draft.kind == 'song' else self.add_setlist
            )

    def run_editor(
        self,
        dialog: QtWidgets.QDialog,
        capture: Callable[[], SoundDraft | PageDraft | SequenceDraft],
    ) -> int:
        self.authoring_dialog = dialog
        self.capture_draft = capture
        try:
            return dialog.exec()
        finally:
            self.authoring_dialog = None
            self.capture_draft = None
            if not self.quitting and self.preferences.authoring_draft is not None:
                self.preferences = self.preferences.model_copy(
                    update={'authoring_draft': None}
                )
                self.save_preferences()

    def preview_pedal(self) -> None:
        if self.folder is None:
            return
        try:
            if (device := self.choose_pedal()) is None:
                return
            controller = project.load(self.folder).controller
            model, _, storage = mirror.download(
                device.port, self.folder / '.cntrl' / 'mirrors', controller
            )
            metadata = tomlkit.parse((storage / 'mirror.toml').read_text())
            preview = PedalPreview(
                controller=model,
                directory=storage.relative_to(self.folder),
                setup_name=str(metadata['selected']),
                label=device.label,
            )
            self.switch_preview(preview)
        except (OSError, ValueError, ParseError) as error:
            self.report(error)

    def preview_project(self) -> None:
        if self.folder is not None and self.preferences.pedal_preview is not None:
            self.switch_preview(None)

    def switch_preview(self, preview: PedalPreview | None) -> None:
        assert self.folder is not None
        self.preferences = self.preferences.model_copy(
            update={
                'pedal_preview': preview,
                'draft': self.duration.text(),
                'draft_setup': self.setup_key,
            }
        )
        self.open_project(self.folder)

    def import_pedal_setup(self) -> None:
        if self.folder is None:
            return
        try:
            if (device := self.choose_pedal()) is None:
                return
            value = project.load(self.folder)
            with transport.SerialConnection(device.port) as connection:
                client = transport.SetupClient(connection)
                project_sync.check_controller(value, client)
                name = client.current()
            self.open_pedal_setup(device, name)
        except (OSError, ValueError, ParseError) as error:
            self.report(error)

    def connect_midi_instrument(self) -> None:
        if self.preview is None:
            return
        target = self.preview.session.target
        route = target.default_midi_output
        if any(e.name == route and e.output for e in target.midi_endpoints):
            self.preview.connect_host(route, output_only=True)

    def preview_closed(self) -> None:
        assert self.preview is not None
        self.preview.deleteLater()
        self.preview = None
        self.preview_bundle = None
        self.preview_files.close()
        continuation, self.after_preview = self.after_preview, None
        if self.quitting:
            self.close()
        elif continuation is not None:
            continuation()

    def close_project(self) -> None:
        if self.folder is None:
            return
        if self.switch_editor is not None:
            self.switch_editor.reject()
        if self.pedal_review is not None:
            self.pedal_review.reject()
        if self.preview is not None:
            self.after_preview = self.close_project
            self.preview.close()
            return
        self.folder = None
        self.preferences = self.preferences.model_copy(
            update={
                'folder': '',
                'draft': '',
                'draft_setup': '',
                'switch_draft': None,
                'authoring_draft': None,
                'pedal_review': None,
                'review_choices': [],
                'review_serial': '',
                'review_scroll': 0,
                'pedal_preview': None,
            }
        )
        self.save_preferences()
        self.setWindowTitle('CNTRL')
        self.start_page()
        QtCore.QTimer.singleShot(0, self.start_starter_preview)

    def open_folder(self) -> None:
        if self.folder is not None:
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(self.folder)))

    def reload_project(self) -> None:
        if self.folder is None:
            return
        try:
            value = project.load(self.folder)
            if not value.current:
                self.open_project(self.folder)
                return
            if self.preview is not None:
                project.validate_preview(
                    self.folder, value, self.preview.session.target
                )
            trace = data_files.Trace()
            project.current_settings(self.folder, value, trace=trace)
            sources = [
                p.relative_to(self.folder)
                for p in trace.files
                if p.is_relative_to(self.folder) and p.is_file()
            ]
            self.record_history(self.folder, 'Reload project source files', sources)
        except project.FileChanges:
            pass
        except (OSError, ValueError, ParseError) as error:
            self.report(error)
            return
        self.open_project(self.folder)

    def review_file_changes(self, conflict: project.FileChanges) -> None:
        if self.folder is None:
            return
        try:
            value = project.load(self.folder)
            setup = value.selected()
            use_file: set[str] = set()
            for field, new in conflict.values.items():
                dialog = QtWidgets.QMessageBox(self)
                dialog.setWindowTitle('Review File Changes')
                dialog.setText(field.replace('_', ' ').replace('.', ' / '))
                duration = field == 'scrolling.horizontal_duration'
                file_value = shown_value(new, duration)
                saved = shown_value(setup.value(field), duration)
                dialog.setInformativeText(
                    f'Current file value: {file_value}\nSaved edit: {saved}'
                )
                file_choice = dialog.addButton(
                    'Use File Value', QtWidgets.QMessageBox.ButtonRole.AcceptRole
                )
                keep_choice = dialog.addButton(
                    'Keep Saved Edit', QtWidgets.QMessageBox.ButtonRole.ActionRole
                )
                dialog.addButton(QtWidgets.QMessageBox.StandardButton.Cancel)
                dialog.exec()
                selected = dialog.clickedButton()
                if selected == file_choice:
                    use_file.add(field)
                elif selected != keep_choice:
                    return
            project.resolve_file_changes(
                self.folder, self.setup_key, conflict.values, use_file
            )
        except (OSError, ValueError, ParseError) as error:
            self.report(error)
            return
        self.record_history(self.folder, 'Review source file edits', setup.configs)
        self.open_project(self.folder)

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
            if self.preferences.pedal_copy is not None:
                self.check_pedal_copy()
                return
            value = project.load(self.folder)
            try:
                device = self.choose_pedal()
            except devices.DeviceSelectionError:
                _, stock = flash.install_options(value.controller)
                if stock:
                    if self.confirm(
                        'Install CNTRL Firmware',
                        'The pedal is running its original firmware. Install CNTRL so '
                        'it can load your setups?',
                    ):
                        self.install_firmware()
                    return
                raise
            if device is None:
                return
            name = value.current
            if not self.confirm(
                'Copy to Pedal',
                f'Copy {name} to {device.label}? '
                'This updates the setup if it is already on the pedal.',
            ):
                return
            progress = QtWidgets.QProgressDialog(
                'Preparing the setup and checking the pedal…', '', 0, 2, self
            )
            progress.setWindowTitle('Copy to Pedal')
            progress.setWindowModality(QtCore.Qt.WindowModality.WindowModal)
            progress.setWindowFlag(QtCore.Qt.WindowType.WindowCloseButtonHint, False)
            progress.setCancelButton(None)
            progress.setMinimumDuration(0)
            progress.setValue(0)

            def remember(snapshot: Path, payload: bytes, uploaded: list[str]) -> None:
                self.preferences = self.preferences.model_copy(
                    update={
                        'pedal_copy': PedalCopy(
                            device=device,
                            upload=project_sync.PendingUpload(
                                controller=value.controller,
                                name=name,
                                snapshot=snapshot,
                                uploaded=uploaded,
                                checksum=digest(payload),
                            ),
                        )
                    }
                )
                self.save_preferences()
                progress.setLabelText('Writing the setup and reading it back…')
                progress.setValue(1)

            try:
                try:
                    run_setup(
                        SetupCopy(
                            document=[str(self.folder / project.PROJECT_FILE)],
                            port=device.port,
                            overwrite=True,
                        ),
                        prepared=remember,
                    )
                finally:
                    progress.close()
                    progress.deleteLater()
            except setup_sync.UploadReviewRequired:
                self.review_pedal(device)
                return
            self.clear_pedal_copy()
            self.copied_to_pedal(name, device)
        except (OSError, ValueError, ParseError) as error:
            self.report(error)

    def clear_pedal_copy(self) -> None:
        self.preferences = self.preferences.model_copy(update={'pedal_copy': None})
        self.save_preferences()

    def check_pedal_copy(self) -> None:
        pending = self.preferences.pedal_copy
        if pending is None:
            self.statusBar().showMessage('There is no interrupted copy to check.')
            return
        try:
            previous = pending.device
            matches = [
                d
                for d in devices.connected()
                if (
                    d.serial == previous.serial
                    if previous.serial
                    else d.port == previous.port
                )
            ]
            if len(matches) != 1:
                raise devices.DeviceSelectionError(
                    f'Reconnect {previous.label}, then choose Check Interrupted Copy.'
                )
            device = matches[0]
            with transport.SerialConnection(device.port) as connection:
                state = pending.upload.check(transport.SetupClient(connection))
            self.clear_pedal_copy()
            if state == project_sync.UploadState.verified:
                self.copied_to_pedal(pending.upload.name, device)
            else:
                message = (
                    'The pedal still has the previous setups. '
                    'You can try Copy to Pedal again.'
                    if state == project_sync.UploadState.unchanged
                    else 'The pedal setup changed. Choose Get Changes from Pedal '
                    'before copying.'
                )
                self.statusBar().showMessage(message)
        except (OSError, ValueError, ParseError) as error:
            self.report(error)

    def copied_to_pedal(self, name: str, device: devices.Device) -> None:
        self.statusBar().showMessage(f'Copied and verified {name} on {device.label}.')
        if self.confirm('Use on Pedal', f'Select {name} on {device.label} now?'):
            with transport.SerialConnection(device.port) as connection:
                client = transport.SetupClient(connection)
                client.select(name)
                if client.current() != name:
                    raise transport.UsbReplyError(
                        'Could not verify the selected setup.'
                    )
            self.statusBar().showMessage(f'{name} is selected on {device.label}.')

    def add_song(self) -> None:
        self.add_to_library(setlist=False)

    def add_setlist(self) -> None:
        self.add_to_library(setlist=True)

    def add_to_library(self, *, setlist: bool) -> None:
        if self.folder is None or self.preview is None or self.preview.closing:
            return
        title = 'Add Setlist' if setlist else 'Add Song'
        try:
            if setlist:
                options = [s.name for s in project_songs.load(self.folder).songs]
            else:
                value = project.load(self.folder)
                options = list(project.current_settings(self.folder, value).patches)
            if not options:
                raise project.ProjectError(
                    'Add a song to the library first.'
                    if setlist
                    else 'Add a sound first.'
                )
            dialog = SequenceEditor(title, options, self)
            target = self.preview.session.target
            kind = 'setlist' if setlist else 'song'
            if (
                isinstance(draft := self.preferences.authoring_draft, SequenceDraft)
                and draft.kind == kind
            ):
                dialog.restore(draft)
            while self.run_editor(dialog, lambda: dialog.draft(kind)):
                name = dialog.name.text().strip()
                try:
                    if setlist:
                        project_songs.add_setlist(
                            self.folder, name, dialog.sequence(), target
                        )
                    else:
                        project_songs.add_song(
                            self.folder, name, dialog.sequence(), target
                        )
                except (OSError, ValueError, ParseError) as error:
                    QtWidgets.QMessageBox.warning(dialog, title, str(error))
                else:
                    self.record_history(self.folder, f'{title} {name}')
                    self.open_project(self.folder)
                    return
        except (OSError, ValueError, ParseError) as error:
            self.report(error)

    def copy_song_library(self) -> None:
        if self.folder is None:
            return
        try:
            library = project_songs.load(self.folder)
            if not library.songs:
                raise project.ProjectError('Add a song before copying the library.')
            if (device := self.choose_pedal()) is None:
                return
            value = project.load(self.folder)
            with transport.SerialConnection(device.port) as connection:
                project_sync.check_controller(value, transport.SetupClient(connection))
            if not self.confirm(
                'Copy Songs',
                f'Back up the songs on {device.label}, '
                'then replace them with this project’s songs?',
            ):
                return
            backup = self.folder / '.cntrl' / 'song-backups' / uuid4().hex
            backup.parent.mkdir(parents=True, exist_ok=True)
            songs.run(songs.Download(directory=backup, port=device.port))
            songs.run(
                songs.Copy(
                    document=self.folder / project.PROJECT_FILE,
                    port=device.port,
                    overwrite=True,
                )
            )
            self.statusBar().showMessage(f'Songs copied to {device.label}.')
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

    def install_firmware(self) -> None:
        if self.folder is None:
            self.statusBar().showMessage('Open the project for your pedal first.')
            return
        if self.preferences.installation_request is not None:
            return
        try:
            value = project.load(self.folder)
            version, stock = flash.install_options(value.controller)
            if not stock:
                raise project.ProjectError(
                    'Connect your pedal by USB while it is running '
                    'its original firmware.'
                )
            device = stock[0]
            if len(stock) > 1:
                labels = [d.label for d in stock]
                label, accepted = QtWidgets.QInputDialog.getItem(
                    self, 'Choose Pedal', 'Install on', labels, editable=False
                )
                if not accepted:
                    return
                device = stock[labels.index(label)]
            backup, _ = QtWidgets.QFileDialog.getOpenFileName(
                self, 'Choose a backup from the pedal’s original editor'
            )
            if not backup:
                return
            if not self.confirm(
                'Install CNTRL Firmware',
                f'Install CNTRL on {device.label}? Confirm it is running stock '
                f'firmware {version} and that the backup is from this pedal.',
            ):
                return
            directory = self.folder / '.cntrl' / 'installations' / uuid4().hex
            command = flash.Flash(
                controller=value.controller,
                first_install=True,
                serial=device.serial,
                stock_version=version,
                editor_backup=Path(backup),
                output=directory / 'firmware',
            )
            self.installation_process = installation.start(directory, command)
        except (OSError, ValueError) as error:
            self.report(error)
            return
        self.preferences = self.preferences.model_copy(
            update={'installation_request': directory}
        )
        self.save_preferences()
        self.statusBar().showMessage('Installing firmware. Keep the pedal connected.')
        self.installation_timer.start(1000)

    def check_installation(self) -> None:
        directory = self.preferences.installation_request
        if directory is None:
            self.installation_timer.stop()
            return
        result = directory / installation.RESULT
        if result.is_file():
            record = tomlkit.parse(result.read_bytes().decode())
            message = (
                'CNTRL firmware installed and verified on the pedal.'
                if record.get('verified')
                else str(record.get('error', 'Firmware installation did not complete.'))
            )
        elif (
            self.installation_process is not None
            and self.installation_process.poll() is not None
        ):
            message = f'Installation stopped. See {directory / "install.log"}.'
        else:
            return
        self.installation_timer.stop()
        self.installation_process = None
        self.preferences = self.preferences.model_copy(
            update={'installation_request': None}
        )
        self.save_preferences()
        self.statusBar().showMessage(message)

    def get_pedal_changes(self, *, include_songs: bool = False) -> None:
        if self.folder is None:
            return
        if self.pedal_review is not None:
            self.pedal_review.activateWindow()
            return
        try:
            if (device := self.choose_pedal()) is None:
                return
            self.review_pedal(device, include_songs=include_songs)
        except (OSError, ValueError, ParseError) as error:
            self.report(error)

    def review_pedal(
        self, device: devices.Device, *, include_songs: bool = False
    ) -> None:
        assert self.folder is not None
        try:
            report = project_sync.preview(
                self.folder, device.port, include_songs=include_songs
            )
        except project_sync.DifferentSetup as error:
            self.open_pedal_setup(device, error.name)
            return
        if not read_review(report).changes:
            self.statusBar().showMessage('The pedal has no changes to review.')
            return
        self.preferences = self.preferences.model_copy(
            update={
                'pedal_review': report.relative_to(self.folder)
                if report.is_relative_to(self.folder)
                else report,
                'review_choices': [],
                'review_serial': device.serial,
                'review_scroll': 0,
            }
        )
        self.open_pedal_review()

    def open_pedal_setup(self, device: devices.Device, name: str) -> None:
        assert self.folder is not None
        data_files.validate_name(name)
        value = project.load(self.folder)
        if name in value.setup:
            if self.confirm(
                'Switch Setup', f'Open {name} to review its pedal changes?'
            ):
                self.preferences = self.preferences.model_copy(
                    update={'pedal_preview': None}
                )
                self.change_setup(name)
            return
        if not self.confirm(
            'Recover Setup',
            f'Recover {name} from {device.label} as a new project setup?',
        ):
            return
        relative = Path('setup') / 'recovered' / name
        destination = self.folder / relative
        if destination.exists():
            raise project.ProjectError(
                f'{destination} already contains recovered files.'
            )
        run_setup(SetupDownload(names=[name], port=device.port, output=destination))
        project.add_setup(self.folder, name, sources=[relative / f'{name}.toml'])
        self.record_history(self.folder, f'Recover setup {name} from pedal', [relative])
        self.preferences = self.preferences.model_copy(update={'pedal_preview': None})
        self.open_project(self.folder)

    def open_pedal_review(self) -> None:
        if self.folder is None or self.preferences.pedal_review is None:
            return
        try:
            report = self.folder / self.preferences.pedal_review
            review = read_review(report)
        except (OSError, ValueError) as error:
            self.report(error)
            return
        self.pedal_review = PedalReview(review, self, self.preferences.review_choices)
        self.pedal_review.finished.connect(self.finish_pedal_review)
        self.pedal_review.show()
        self.pedal_review.table.verticalScrollBar().setValue(
            self.preferences.review_scroll
        )

    def finish_pedal_review(self, result: int) -> None:
        dialog = self.pedal_review
        self.pedal_review = None
        if dialog is None:
            return
        accepted = result == QtWidgets.QDialog.DialogCode.Accepted
        if accepted and self.folder is not None:
            try:
                device = self.choose_pedal()
                if device is None:
                    self.pedal_review = dialog
                    dialog.show()
                    return
                if (
                    self.preferences.review_serial
                    and device.serial != self.preferences.review_serial
                ):
                    raise project.ProjectError(
                        'Connect the pedal used for this review.'
                    )
                relative = self.preferences.pedal_review
                assert relative is not None
                changed = project_sync.apply(
                    self.folder, self.folder / relative, device.port, dialog.choices()
                )
            except (OSError, ValueError, ParseError) as error:
                self.report(error)
                self.pedal_review = dialog
                dialog.show()
                return
            self.record_history(
                self.folder,
                'Apply reviewed pedal edits',
                [p for p in changed if p.name != project.PROJECT_FILE],
            )
        self.preferences = self.preferences.model_copy(
            update={
                'pedal_review': None,
                'review_choices': [],
                'review_serial': '',
                'review_scroll': 0,
            }
        )
        self.save_preferences()
        dialog.deleteLater()
        if accepted and self.folder is not None:
            self.open_project(self.folder)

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
        return QtWidgets.QMessageBox.question(
            self,
            title,
            message,
            defaultButton=QtWidgets.QMessageBox.StandardButton.No,
        ) == (QtWidgets.QMessageBox.StandardButton.Yes)

    def save_preferences(self) -> None:
        self.preferences_path.parent.mkdir(parents=True, exist_ok=True)
        write_record(
            self.preferences_path,
            self.preferences.model_dump(mode='json', exclude_none=True),
        )

    def report(self, error: BaseException) -> None:
        self.statusBar().showMessage(str(error))

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        if not self.quitting:
            self.quitting = True
            updates: dict[str, object] = {
                'geometry': bytes(self.saveGeometry().toHex().data()).decode()
            }
            if self.folder is not None:
                review = self.pedal_review
                updates.update(
                    {
                        'draft': self.duration.text(),
                        'draft_setup': self.setup_key,
                        'editor_focused': self.duration.hasFocus(),
                        'panes': bytes(self.panes.saveState().toHex().data()).decode()
                        if self.panes is not None
                        else '',
                        'switch_draft': self.switch_editor.draft()
                        if self.switch_editor is not None
                        else None,
                        'authoring_draft': self.capture_draft()
                        if self.capture_draft is not None
                        else self.preferences.authoring_draft,
                        'review_choices': [c.value for c in review.choices()]
                        if review is not None
                        else self.preferences.review_choices,
                        'review_scroll': review.table.verticalScrollBar().value()
                        if review is not None
                        else self.preferences.review_scroll,
                    }
                )
            self.preferences = self.preferences.model_copy(update=updates)
            self.save_preferences()
            if self.authoring_dialog is not None:
                self.authoring_dialog.reject()
            if self.switch_editor is not None:
                self.switch_editor.hide()
            if self.pedal_review is not None:
                self.pedal_review.hide()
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
    directory = Path.cwd() if from_cli else None
    QtCore.QTimer.singleShot(0, lambda: window.resume(directory))
    sys.exit(application.exec())
