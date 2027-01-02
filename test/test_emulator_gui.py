"""Input and pixel presentation checks without a desktop or MIDI device."""

import gc
import os
import struct
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from threading import Event
from urllib.parse import parse_qs, urlsplit

import pytest
import tomlkit

pytest.importorskip('PySide6')
pytest.importorskip('middy')
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from cntrl import crashes, entrypoint
from cntrl.browser import cli, devices, project, project_history, resolved, setup_bundle
from cntrl.browser.models import MidiEndpoint, ProgramChange, Target, TargetDisplay
from cntrl.emulator import gui
from cntrl.emulator.backend import MAX_REPLAY_ADVANCE_US, OutputEvent, Session
from cntrl.emulator.controller_picker import ControllerPicker
from cntrl.emulator.corrections import TranslationRegion
from cntrl.emulator.desktop import DesktopWindow
from cntrl.emulator.gui import ControllerCanvas, EmulatorWindow, display_rectangle
from cntrl.emulator.host_midi import HostMidi
from cntrl.emulator.layout import EmulatorLayout, Placement
from cntrl.emulator.localization import dialog_messages, messages
from cntrl.emulator.page_editor import PageEditor
from cntrl.emulator.sequence_editor import SequenceEditor
from cntrl.emulator.sound_editor import SoundEditor
from cntrl.localization import catalogue
from cntrl.maker.morningstar.mc.emulator.profiles import built_doom_host
from cntrl.models import Button, Controller


class CapturedSession(Session):
    def __init__(self) -> None:
        self.controller = Controller(
            name='Test controller',
            controls=[Button(id='a', name='A'), Button(id='b', name='B')],
        )
        self.layout = EmulatorLayout(
            catalogue=Path('unused.toml'),
            controller='test',
            width=100,
            height=100,
            controls={
                'a': Placement(x=10, y=50, width=20, height=20),
                'b': Placement(x=60, y=50, width=20, height=20),
            },
            displays={'screen': Placement(x=10, y=10, width=80, height=20)},
        )
        self.target = Target.model_construct(
            displays=[TargetDisplay(id='screen', label='Screen', width=8, height=4)],
            midi_endpoints=[],
            trs_ports={},
            relay_outputs=[],
        )
        self.frames = {'screen': b'\xf8\x00' * 32}
        self.inputs: list[tuple[str, bool]] = []
        self.expressions: list[tuple[int, int]] = []
        self.connections: list[tuple[str, bool]] = []
        self.auxiliary_inputs: list[tuple[int, int]] = []
        self.messages: list[OutputEvent] = []
        self.time_us = 0
        self.held: set[str] = set()
        self.closed = False
        self.failed = False
        self.exit_code: int | None = None
        self.stock_firmware = False
        self.doom = False
        self.editing_name = False
        self.language = 'en'
        self.correction_regions: list[TranslationRegion] = []
        self.correction_language_name = 'English'
        self.requested_correction_language = ''
        self.preview_words: list[str] = []
        self.tooltip_context = ('', ())
        self.keys: list[int] = []
        self.external_keyboard_connected = False
        self.mode = 'setup preview'

    @property
    def firmware_exited(self) -> bool:
        return self.stock_firmware or self.doom

    def button(self, control_id: str, pressed: bool) -> None:
        self.inputs.append((control_id, pressed))
        if pressed:
            self.held.add(control_id)
        else:
            self.held.discard(control_id)

    def key(self, key: int) -> None:
        self.keys.append(key)

    def external_keyboard(self, connected: bool) -> None:
        self.external_keyboard_connected = connected

    def capture_corrections(self, enabled: bool) -> None:
        pass

    def preview_correction(self, region: TranslationRegion, replacement: str) -> None:
        self.preview_words.append(replacement)

    def clear_corrections(self) -> None:
        self.preview_words.clear()

    def resolve_correction_language(self, apply: bool) -> None:
        if apply:
            self.language = self.requested_correction_language
        self.requested_correction_language = ''

    def advance(self, time_us: int, *, replay: bool = False) -> None:
        self.time_us = time_us

    def expression(self, port: int, value: int) -> None:
        self.expressions.append((port, value))

    def connection(self, endpoint: str, connected: bool) -> None:
        self.connections.append((endpoint, connected))

    def auxiliary(self, port: int, contacts: int) -> None:
        self.auxiliary_inputs.append((port, contacts))

    def close(self) -> None:
        self.closed = True

    def cleanup(self) -> None:
        pass

    def poll_exit(self) -> int | None:
        return self.exit_code


class FailedSession(CapturedSession):
    def __init__(self) -> None:
        super().__init__()
        self.advance_calls = 0

    def advance(self, time_us: int, *, replay: bool = False) -> None:
        self.advance_calls += 1
        self.failed = True
        raise ValueError('backend timed out')

    def button(self, control_id: str, pressed: bool) -> None:
        assert not self.failed
        super().button(control_id, pressed)

    def cleanup(self) -> None:
        assert not self.failed


@pytest.fixture(scope='module')
def application() -> Iterator[QtWidgets.QApplication]:
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
    existing = QtWidgets.QApplication.instance()
    assert existing is None or isinstance(existing, QtWidgets.QApplication)
    app = existing or QtWidgets.QApplication([])
    yield app
    # Closing a widget only hides it. Destroy the test widgets before PySide's
    # interpreter-exit cleanup visits wrappers whose Python state is going away.
    for widget in app.topLevelWidgets():
        if isinstance(widget, EmulatorWindow):
            wait_for(widget.close)
        else:
            widget.close()
        widget.deleteLater()
    app.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
    gc.collect()
    if existing is None:
        app.shutdown()
        assert QtWidgets.QApplication.instance() is None


def wait_for(condition: Callable[[], bool]) -> None:
    loop = QtCore.QEventLoop()
    poll = QtCore.QTimer()

    def check() -> None:
        if condition():
            loop.quit()

    poll.timeout.connect(check)
    if not condition():
        poll.start(1)
        deadline = QtCore.QTimer()
        deadline.setSingleShot(True)
        deadline.timeout.connect(loop.quit)
        deadline.start(2000)
        loop.exec()
    assert condition()


def test_unhandled_callback_reports_once_and_exits(
    application: QtWidgets.QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    reported: list[BaseException] = []

    def report(kind: type[BaseException], error: BaseException, trace: object) -> None:
        reported.append(error)

    def fail() -> None:
        raise RuntimeError('unexpected callback failure')

    monkeypatch.setattr(sys, 'excepthook', report)
    QtCore.QTimer.singleShot(0, fail)
    session = CapturedSession()
    with pytest.raises(SystemExit) as stopped:
        gui.run_window(session)
    assert stopped.value.code == 1
    assert session.external_keyboard_connected
    assert len(reported) == 1
    assert str(reported[0]) == 'unexpected callback failure'
    assert sys.excepthook is report


def test_desktop_starter_plays_midi_and_gives_way_to_an_open_project(
    application: QtWidgets.QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    launch = tmp_path / 'empty folder'
    launch.mkdir()
    monkeypatch.chdir(launch)
    root = Path(__file__).resolve().parents[1]
    monkeypatch.setattr(entrypoint, 'checkout', lambda: root)
    window = DesktopWindow(tmp_path / 'preferences.toml')
    window.show()
    try:
        window.resume(launch)
        wait_for(lambda: window.preview is not None)
        preview = window.preview
        bundle = window.preview_bundle
        assert preview is not None and not preview.isWindow()
        assert bundle is not None and bundle.is_file()
        assert window.folder is None and not window.preferences.recent
        assert window.centralWidget().findChild(QtWidgets.QSplitter) is None
        assert list(launch.iterdir()) == []
        with monkeypatch.context() as patch:
            reports = []
            patch.setattr(devices, 'connected', lambda: [])
            patch.setattr(
                QtWidgets.QMessageBox, 'exec', lambda box: reports.append(box.text())
            )
            revision = crashes.checkout_ref(root)[:7]
            patch.setattr(crashes, 'native_emulator_ref', 'another build')
            window.check_compatibility()
            assert f'Active native preview: {revision}' in reports[0]
            assert f'Last verified native emulator: {revision}' in reports[0]
        assert all(
            b.text() != preview.text('host')
            for b in preview.findChildren(QtWidgets.QPushButton)
        )
        preview.running.setChecked(False)
        wait_for(lambda: preview.request is None)

        def tap(key: QtCore.Qt.Key) -> None:
            session = preview.session
            QtTest.QTest.keyPress(preview.canvas, key)
            preview.submit(lambda: session.advance(session.time_us + 60_000))
            wait_for(lambda: preview.request is None)
            QtTest.QTest.keyRelease(preview.canvas, key)
            preview.submit(lambda: session.advance(session.time_us + 500_000))
            wait_for(lambda: preview.request is None)

        tap(QtCore.Qt.Key.Key_B)
        tap(QtCore.Qt.Key.Key_A)
        assert 'din: c0 01' in preview.log.toPlainText()
        assert not preview.host

        folder = tmp_path / 'project'
        project.create(folder, 'My pedal', 'mc6-pro')
        created = project.add_setup(folder, 'default')
        file_menu = window.menuBar().actions()[0].menu()
        assert file_menu is not None and file_menu.title() == '&File'
        new, open_project = file_menu.actions()[:2]
        assert new.text() == '&New…'
        assert open_project.text() == '&Open…'
        for action, key in [
            (new, QtGui.QKeySequence.StandardKey.New),
            (open_project, QtGui.QKeySequence.StandardKey.Open),
        ]:
            assert action.shortcuts() == QtGui.QKeySequence.keyBindings(key)

        chosen: list[str] = []

        def choose_folder(parent: QtWidgets.QWidget, caption: str) -> str:
            chosen.append(caption)
            return str(folder) if caption == 'Open Project' else ''

        monkeypatch.setattr(
            QtWidgets.QFileDialog, 'getExistingDirectory', choose_folder
        )
        new.trigger()
        open_project.trigger()
        assert chosen == ['Choose Project Folder', 'Open Project']
        wait_for(lambda: window.preview is not None and window.preview is not preview)
        assert window.preview is not None
        assert any(
            b.text() == window.preview.text('host')
            for b in window.preview.findChildren(QtWidgets.QPushButton)
        )
        assert window.folder == folder.resolve()
        assert window.setup_key == created.current
        assert not bundle.exists()
        assert list(launch.iterdir()) == []

        window.close_project()
        wait_for(lambda: window.folder is None and window.preview is not None)
        assert window.preferences.folder == ''
        assert window.preferences.recent == [str(folder.resolve())]
    finally:
        window.close()
        wait_for(lambda: not window.isVisible())


def test_desktop_edits_the_same_value_as_the_cli(
    application: QtWidgets.QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from cntrl.emulator.value_editor import ValueEditor

    folder = tmp_path / 'project'
    project.create(folder, 'Concert', 'mc6-pro')
    project.add_setup(folder, 'Live')
    monkeypatch.chdir(folder)
    monkeypatch.setattr(
        sys,
        'argv',
        [
            'cntrl',
            '--offline',
            'setup.current.values.saved={initial=70,minimum=0,maximum=127}',
        ],
    )
    cli.main()
    window = DesktopWindow(tmp_path / 'preferences.toml', Path(__file__).parents[1])
    window.open_project(folder)

    def edit(dialog: ValueEditor) -> int:
        assert dialog.name.currentText() == 'saved'
        assert dialog.initial.value() == 70
        dialog.initial.setValue(88)
        dialog.offline.setChecked(True)
        return 1

    monkeypatch.setattr(ValueEditor, 'exec', edit)
    monkeypatch.setattr(
        QtWidgets.QMessageBox, 'warning', lambda parent, title, text: pytest.fail(text)
    )
    try:
        window.edit_values()
        capsys.readouterr()
        monkeypatch.setattr(
            sys, 'argv', ['cntrl', '--offline', 'setup.current.values.saved.initial']
        )
        cli.main()
        assert capsys.readouterr().out.strip() == '88'
        saved = project.load(folder)
        assert project.current_settings(folder, saved).values['saved'].maximum == 127

        def connected_edit(dialog: ValueEditor) -> int:
            assert not dialog.offline.isChecked()
            dialog.initial.setValue(95)
            return 1

        pedal = devices.Device(port=tmp_path / 'pedal', name='Test pedal')
        monkeypatch.setattr(devices, 'connected', lambda: [pedal])
        monkeypatch.setattr(ValueEditor, 'exec', connected_edit)
        reviews: list[str] = []

        def decline(title: str, message: str) -> bool:
            reviews.append(message)
            return False

        def copy(
            root: Path,
            port: Path,
            confirm: Callable[[str], bool],
            *,
            assignment: tuple[project.Project, project.Project],
            **kwargs: object,
        ) -> str:
            assert port == pedal.port
            assert assignment[0] == saved
            changed = project.current_settings(root, assignment[1])
            assert changed.values['saved'].initial == 95
            assert not confirm('Unrelated pedal edit')
            raise ValueError('Copy cancelled')

        monkeypatch.setattr(window, 'confirm', decline)
        monkeypatch.setattr('cntrl.browser.project_copy.copy', copy)
        window.edit_values()
        assert reviews == ['Unrelated pedal edit']
        assert project.load(folder) == saved
    finally:
        window.close()


def test_desktop_reopens_the_selected_setup_and_embeds_its_preview(
    application: QtWidgets.QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    folder = tmp_path / 'project'
    preferences = tmp_path / 'preferences.toml'
    draft = '250 m'
    project.create(folder, 'My pedal', 'mc6-pro')
    project.add_setup(folder, 'default')
    saved = project.add_setup(folder, 'Rehearsal', copy_current=True)
    project.add_sound(
        folder,
        saved.current,
        'Organ',
        ProgramChange(type='program-change', instrument='keys', program=3),
    )
    monkeypatch.chdir(folder)
    monkeypatch.setattr(
        'sys.argv',
        [
            'cntrl',
            '--offline',
            'setup.current.scrolling.horizontal_duration',
            '=',
            '250 ms',
        ],
    )
    cli.main()
    assert '250 ms' in capsys.readouterr().out
    assert project.load(folder).current == saved.current
    source = Path(__file__).resolve().parents[1]
    window = DesktopWindow(preferences, source)
    window.show()
    window.open_project(folder)
    wait_for(lambda: window.preview is not None)
    preview = window.preview
    assert preview is not None and not preview.isWindow()
    wait_for(lambda: any(any(frame) for frame in preview.session.frames.values()))
    compiled = next((folder / '.cntrl' / 'preview').rglob('setup.bin'))
    data = setup_bundle.unpack(compiled.read_bytes())['Rehearsal']
    assert 'horizontal_duration = 0.25' in resolved.export(data)
    preview.running.setChecked(False)
    wait_for(lambda: preview.request is None)
    original_frames = dict(preview.session.frames)

    def navigate() -> None:
        session = preview.session
        for _ in range(24):
            if session.tooltip_context[0] == 'memon':
                break
            session.button('f', True)
            session.advance(session.time_us + 50_000)
            session.button('f', False)
            session.advance(session.time_us + 600_000)
        assert session.tooltip_context[0] == 'memon'
        session.button('c', True)
        session.advance(session.time_us + 50_000)
        session.button('c', False)
        session.advance(session.time_us + 2_500_000)

    preview.submit(navigate, fatal=True)
    wait_for(lambda: preview.request is None)
    saved_frames = dict(preview.session.frames)
    saved_time = preview.session.time_us
    assert saved_frames != original_frames
    window.edit_switch()
    editor = window.switch_editor
    assert editor is not None
    editor.switch.setCurrentText('B')
    editor.first.setCurrentText('Flute')
    editor.second.setCurrentIndex(editor.second.findData('Piano'))

    def add_state() -> None:
        states = editor.findChild(SequenceEditor)
        assert states is not None
        states.available.setCurrentText('Organ')
        states.add_entry()
        states.accept()

    QtCore.QTimer.singleShot(0, add_state)
    editor.more.click()
    window.duration.setText(draft)
    window.close()
    wait_for(lambda: not window.isVisible())
    reopened = DesktopWindow(preferences, source)
    reopened.show()
    reopened.resume()
    assert 'Rehearsal' in reopened.windowTitle()
    assert reopened.duration.text() == draft
    # Freeze the restored display before the event loop can advance its clock.
    reopened.start_preview()
    assert reopened.preview is not None
    reopened.preview.running.setChecked(False)
    assert reopened.preview.session.frames == saved_frames
    assert reopened.preview.session.time_us >= saved_time
    editor = reopened.switch_editor
    assert editor is not None
    assert editor.switch.currentText() == 'B'
    assert editor.first.currentText() == 'Flute'
    assert editor.second.currentData() == 'Piano'
    assert editor.draft().additional == ['Organ']
    editor.accept()
    wait_for(
        lambda: (
            reopened.preview is not None
            and not reopened.preview.closing
            or reopened.preview is None
            and reopened.preview_area.count() > 0
        )
    )
    assert reopened.preview is not None, reopened.statusBar().currentMessage()
    _, switch = project.find_switch(
        project.current_settings(folder, project.load(folder)), 'B'
    )
    assert switch.get('steps') == ['Flute', 'Piano', 'Organ'], (
        reopened.statusBar().currentMessage()
    )
    reopened.duration.setText('300 ms')
    reopened.duration.returnPressed.emit()
    wait_for(lambda: reopened.preview is not None and not reopened.preview.closing)
    monkeypatch.setattr(
        'sys.argv', ['cntrl', 'setup.current.scrolling.horizontal_duration']
    )
    cli.main()
    assert '300 ms' in capsys.readouterr().out
    history = project_history.git(folder, 'log', '--format=%s').stdout.splitlines()
    assert history[:3] == [
        'Set horizontal scroll duration',
        'Change switch B',
        'Edit setup.Rehearsal.scrolling.horizontal_duration',
    ]

    def reorder_pages() -> None:
        pages = reopened.findChild(PageEditor)
        assert pages is not None
        pages.region.setCurrentIndex(pages.region.findData('tools'))
        old_first = pages.regions['tools'][0]
        pages.move_page(1)
        assert pages.regions['tools'][1] == old_first
        pages.accept()

    QtCore.QTimer.singleShot(0, reorder_pages)
    reopened.edit_pages()
    wait_for(
        lambda: (
            reopened.preview is not None
            and not reopened.preview.closing
            or reopened.preview is None
            and reopened.preview_area.count() > 0
        )
    )
    assert reopened.preview is not None, reopened.statusBar().currentMessage()
    settings = project.current_settings(folder, project.load(folder))
    assert settings.regions['tools'].pages[:2] == ['status', 'contact']
    reopened.close()
    wait_for(lambda: not reopened.isVisible())
    monkeypatch.chdir(tmp_path)
    moved = folder.rename(tmp_path / 'moved project')
    relocated = DesktopWindow(preferences, source)
    relocated.show()
    relocated.resume()
    file_menu = relocated.menuBar().actions()[0].menu()
    assert file_menu is not None
    find_folder = next(a for a in file_menu.actions() if a.text() == 'Find Folder…')
    assert find_folder.isVisible()
    monkeypatch.setattr(
        QtWidgets.QFileDialog, 'getExistingDirectory', lambda *_: str(moved)
    )
    find_folder.trigger()
    wait_for(lambda: relocated.preview is not None)
    assert relocated.folder == moved.resolve()
    assert not find_folder.isVisible()
    assert 'Rehearsal' in relocated.windowTitle()
    relocated.resize(640, 750)
    assert relocated.panes is not None
    assert relocated.panes.orientation() == QtCore.Qt.Orientation.Vertical

    def leave_sound_draft() -> None:
        dialog = relocated.authoring_dialog
        assert isinstance(dialog, SoundEditor)
        dialog.name.setText('Unfinished sound')
        dialog.program.lineEdit().setText('12')
        dialog.name.setFocus()
        relocated.close()

    QtCore.QTimer.singleShot(0, leave_sound_draft)
    relocated.add_sound()
    wait_for(lambda: not relocated.isVisible())
    found = DesktopWindow(preferences, source)
    found.show()
    found.resume()
    assert found.folder == moved.resolve()
    found.start_preview()
    observed: list[tuple[str, str, str]] = []
    timer = QtCore.QTimer()

    def inspect_restored_draft() -> None:
        if isinstance(dialog := found.authoring_dialog, SoundEditor):
            draft = dialog.draft()
            observed.append((draft.name, draft.program, draft.focus))
            dialog.reject()
            timer.stop()

    timer.timeout.connect(inspect_restored_draft)
    timer.start(10)
    wait_for(lambda: bool(observed))
    assert observed == [('Unfinished sound', '12', 'name')]
    assert (
        'Unfinished sound'
        not in project.current_settings(moved, project.load(moved)).patches
    )
    found.close_project()
    wait_for(lambda: found.folder is None)
    found.close()
    closed = DesktopWindow(preferences, source)
    closed.resume()
    assert closed.folder is None
    closed.close()


def test_desktop_assigns_named_midi_controllers(
    application: QtWidgets.QApplication, tmp_path: Path
) -> None:
    source = Path(__file__).resolve().parents[1]
    project.create(tmp_path, 'Fantom', 'mc6-pro')
    project.add_setup(tmp_path, 'default')
    (tmp_path / 'setup/default.toml').write_text(
        'instrument_files = ["controllers.toml"]\n'
        '[instruments.fantom07]\noutput = "din"\nchannel = 4\n'
    )
    (tmp_path / 'setup/controllers.toml').write_bytes(
        (source / 'cntrl/maker/roland/fantom-07/controllers.toml').read_bytes()
    )
    window = DesktopWindow(tmp_path / 'preferences.toml', source)
    window.show()
    window.open_project(tmp_path)
    wait_for(lambda: window.preview is not None)
    window.edit_switch()
    dialog = window.switch_editor
    assert dialog is not None
    dialog.switch.setCurrentText('B')
    dialog.controller.select('fantom07', 'Cutoff')
    dialog.value.setValue(96)
    dialog.accept()
    wait_for(lambda: window.preview is not None and not window.preview.closing)

    def assign_expression() -> None:
        dialog = application.activeModalWidget()
        assert isinstance(dialog, QtWidgets.QDialog)
        picker = dialog.findChild(ControllerPicker)
        assert picker is not None
        picker.select('fantom07', 'Expression')
        dialog.accept()

    QtCore.QTimer.singleShot(0, assign_expression)
    window.edit_expression()
    wait_for(lambda: window.preview is not None and not window.preview.closing)
    settings = project.current_settings(tmp_path, project.load(tmp_path))
    _, switch = project.find_switch(settings, 'B')
    assert switch['on'] == {
        'type': 'control-change',
        'instrument': 'fantom07',
        'controller': 'Cutoff',
        'value': 96,
    }
    (expression,) = settings.page_settings.expression.values()
    assert (expression.instrument, expression.controller) == ('fantom07', 'Expression')
    assert window.preview_bundle is not None
    compiled = setup_bundle.unpack(window.preview_bundle.read_bytes())['default']
    assert bytes([0xB3, 74, 96]) in compiled
    assert 'controller = 11' in resolved.export(compiled)
    window.close()
    wait_for(lambda: not window.isVisible())


def test_desktop_uses_the_selected_controller_when_two_pedals_are_connected(
    application: QtWidgets.QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connected = [
        devices.Device(port=Path('first'), name='CNTRL MC6 Pro', serial='A'),
        devices.Device(port=Path('second'), name='CNTRL MC6 Pro', serial='B'),
    ]
    monkeypatch.setattr(devices, 'connected', lambda: connected)
    window = DesktopWindow(tmp_path / 'preferences.toml', tmp_path)

    def choose() -> None:
        dialog = application.activeModalWidget()
        assert isinstance(dialog, QtWidgets.QInputDialog)
        combo = dialog.findChild(QtWidgets.QComboBox)
        assert combo is not None
        combo.setCurrentIndex(1)
        dialog.accept()

    QtCore.QTimer.singleShot(0, choose)
    assert window.choose_pedal() == connected[1]
    window.close()


@pytest.mark.parametrize('approve', [False, True])
def test_crash_dialog_shows_report_before_opening_browser(
    application: QtWidgets.QApplication,
    monkeypatch: pytest.MonkeyPatch,
    approve: bool,
) -> None:
    previews: list[tuple[str, bool]] = []
    urls: list[str] = []
    labels: list[set[str]] = []
    monkeypatch.setattr(crashes, 'build_ref', lambda: 'build-ref')

    def open_browser(url: str) -> bool:
        urls.append(url)
        return True

    def choose() -> None:
        dialog = application.activeModalWidget()
        if not isinstance(dialog, QtWidgets.QDialog):
            return
        preview = dialog.findChild(QtWidgets.QPlainTextEdit)
        if preview is not None:
            previews.append((preview.toPlainText(), bool(urls)))
        buttons = {b.text(): b for b in dialog.findChildren(QtWidgets.QPushButton)}
        labels.append(set(buttons))
        button = buttons.get('Report Issue' if approve else 'Close')
        if button is not None:
            button.click()
        else:
            dialog.reject()

    monkeypatch.setattr(crashes.webbrowser, 'open', open_browser)
    QtCore.QTimer.singleShot(0, choose)
    crashes.report('emulator', RuntimeError('previewed locally'), None)
    ((preview, browser_already_open),) = previews
    assert 'RuntimeError: previewed locally' in preview
    assert not browser_already_open
    assert labels == [{'Close', 'Report Issue'}]
    assert len(urls) == int(approve)


def click(
    canvas: ControllerCanvas, identity: str, button: QtCore.Qt.MouseButton
) -> None:
    point = canvas.placement_rect(canvas.session.layout.controls[identity]).center()
    event = QtGui.QMouseEvent(
        QtCore.QEvent.Type.MouseButtonPress,
        point,
        point,
        button,
        button,
        QtCore.Qt.KeyboardModifier.NoModifier,
    )
    QtWidgets.QApplication.sendEvent(canvas, event)


def key(
    canvas: ControllerCanvas, event: QtCore.QEvent.Type, repeat: bool = False
) -> None:
    QtWidgets.QApplication.sendEvent(
        canvas,
        QtGui.QKeyEvent(
            event,
            QtCore.Qt.Key.Key_A,
            QtCore.Qt.KeyboardModifier.NoModifier,
            'a',
            repeat,
        ),
    )


def test_keyboard_repeat_does_not_retrigger_or_release_a_held_switch(
    application: QtWidgets.QApplication,
) -> None:
    session = CapturedSession()
    canvas = ControllerCanvas(session, lambda operation: operation())
    key(canvas, QtCore.QEvent.Type.KeyPress)
    key(canvas, QtCore.QEvent.Type.KeyRelease, repeat=True)
    key(canvas, QtCore.QEvent.Type.KeyPress, repeat=True)
    assert session.inputs == [('a', True)]
    key(canvas, QtCore.QEvent.Type.KeyRelease)
    assert session.inputs == [('a', True), ('a', False)]
    canvas.close()


def test_memon_number_keys_route_to_the_physical_switches(
    application: QtWidgets.QApplication,
) -> None:
    session = CapturedSession()
    session.controller = Controller(
        name='Test controller',
        controls=[Button(id=f'switch-{b.lower()}', name=b) for b in 'DEAB'],
    )
    canvas = ControllerCanvas(session, lambda operation: operation())

    def digit(number: int, pressed: bool = True) -> None:
        application.sendEvent(
            canvas,
            QtGui.QKeyEvent(
                QtCore.QEvent.Type.KeyPress
                if pressed
                else QtCore.QEvent.Type.KeyRelease,
                QtCore.Qt.Key.Key_0 + number,
                QtCore.Qt.KeyboardModifier.NoModifier,
                str(number),
            ),
        )

    digit(1)
    assert not session.inputs
    session.tooltip_context = ('memon', (('memon', 2),))
    canvas.update_tooltip_context()
    for number in range(1, 5):
        digit(number)
        digit(number, False)
    assert session.inputs == [
        (f'switch-{b}', pressed) for b in 'deab' for pressed in (True, False)
    ]
    digit(1)
    session.tooltip_context = ('status', ())
    canvas.update_tooltip_context()
    digit(1, False)
    assert session.inputs[-2:] == [('switch-d', True), ('switch-d', False)]
    canvas.editing_name = True
    digit(1)
    assert session.keys == [ord('1')]
    canvas.close()


def test_keyboard_chord_tracks_keys_without_character_text(
    application: QtWidgets.QApplication,
) -> None:
    session = CapturedSession()
    session.controller = Controller(
        name='Test controller',
        controls=[Button(id='d', name='D'), Button(id='f', name='F')],
    )
    canvas = ControllerCanvas(session, lambda operation: operation())
    for event, code, text in [
        (QtCore.QEvent.Type.KeyPress, QtCore.Qt.Key.Key_D, ''),
        (QtCore.QEvent.Type.KeyPress, QtCore.Qt.Key.Key_F, 'f'),
        (QtCore.QEvent.Type.KeyRelease, QtCore.Qt.Key.Key_F, ''),
    ]:
        QtWidgets.QApplication.sendEvent(
            canvas,
            QtGui.QKeyEvent(event, code, QtCore.Qt.KeyboardModifier.NoModifier, text),
        )
    assert canvas.active == {'d'}
    assert session.inputs == [('d', True), ('f', True), ('f', False)]
    QtWidgets.QApplication.sendEvent(
        canvas,
        QtGui.QKeyEvent(
            QtCore.QEvent.Type.KeyRelease,
            QtCore.Qt.Key.Key_D,
            QtCore.Qt.KeyboardModifier.NoModifier,
            'D',
        ),
    )
    assert not canvas.active
    assert session.inputs[-1] == ('d', False)
    canvas.close()


def test_name_typing_takes_precedence_over_pedal_shortcuts(
    application: QtWidgets.QApplication,
) -> None:
    session = CapturedSession()
    session.editing_name = True
    canvas = ControllerCanvas(session, lambda operation: operation())
    for code, text, modifier, repeat in [
        (QtCore.Qt.Key.Key_A, 'a', QtCore.Qt.KeyboardModifier.NoModifier, False),
        (QtCore.Qt.Key.Key_B, 'B', QtCore.Qt.KeyboardModifier.ShiftModifier, False),
        (QtCore.Qt.Key.Key_Backspace, '', QtCore.Qt.KeyboardModifier.NoModifier, False),
        (QtCore.Qt.Key.Key_Return, '', QtCore.Qt.KeyboardModifier.NoModifier, False),
        (QtCore.Qt.Key.Key_Enter, '', QtCore.Qt.KeyboardModifier.KeypadModifier, False),
        (QtCore.Qt.Key.Key_Escape, '', QtCore.Qt.KeyboardModifier.NoModifier, False),
        (QtCore.Qt.Key.Key_A, 'a', QtCore.Qt.KeyboardModifier.NoModifier, True),
        (QtCore.Qt.Key.Key_A, 'a', QtCore.Qt.KeyboardModifier.ControlModifier, False),
        (QtCore.Qt.Key.Key_A, 'a', QtCore.Qt.KeyboardModifier.AltModifier, False),
        (QtCore.Qt.Key.Key_A, 'a', QtCore.Qt.KeyboardModifier.MetaModifier, False),
        (QtCore.Qt.Key.Key_Eacute, 'é', QtCore.Qt.KeyboardModifier.NoModifier, False),
    ]:
        QtWidgets.QApplication.sendEvent(
            canvas,
            QtGui.QKeyEvent(QtCore.QEvent.Type.KeyPress, code, modifier, text, repeat),
        )
    key(canvas, QtCore.QEvent.Type.KeyRelease)
    assert session.keys == [ord('a'), ord('B'), 8, 10, 10, 27]
    assert not session.inputs and not canvas.active
    canvas.editing_name = False
    key(canvas, QtCore.QEvent.Type.KeyPress)
    key(canvas, QtCore.QEvent.Type.KeyRelease)
    assert session.inputs == [('a', True), ('a', False)]
    canvas.close()


def test_latched_chord_and_focus_loss_release_each_switch(
    application: QtWidgets.QApplication,
) -> None:
    session = CapturedSession()
    canvas = ControllerCanvas(session, lambda operation: operation())
    click(canvas, 'a', QtCore.Qt.MouseButton.RightButton)
    click(canvas, 'b', QtCore.Qt.MouseButton.LeftButton)
    assert session.inputs == [('a', True), ('b', True)]
    QtWidgets.QApplication.sendEvent(
        canvas, QtGui.QFocusEvent(QtCore.QEvent.Type.FocusOut)
    )
    assert session.inputs == [('a', True), ('b', True), ('a', False), ('b', False)]
    canvas.close()


def test_frame_pixels_keep_native_aspect_ratio_and_correct_rgb565_byte_order(
    application: QtWidgets.QApplication,
) -> None:
    session = CapturedSession()
    canvas = ControllerCanvas(session, lambda operation: operation())
    canvas.resize(600, 400)
    image = canvas.grab().toImage()
    rectangle = canvas.placement_rect(session.layout.displays['screen'])
    center = rectangle.center().toPoint()
    assert image.pixelColor(center).getRgb() == (255, 0, 0, 255)
    assert image.pixelColor(int(rectangle.left()) + 2, center.y()).getRgb() == (
        0,
        0,
        0,
        255,
    )
    canvas.close()


def test_correction_editor_overlays_native_pixels_and_consumes_keys(
    application: QtWidgets.QApplication,
) -> None:
    session = CapturedSession()
    region = TranslationRegion(
        index=0,
        message='browser',
        field='text',
        original='Browser',
        screen=0,
        left=2,
        top=1,
        right=6,
        bottom=3,
        glyphs=[[2, 1, 3, 3], [3, 1, 4, 3], [4, 1, 5, 3], [5, 1, 6, 3]],
    )
    session.correction_regions = [region]
    window = EmulatorWindow(session)
    window.timer.stop()
    window.show()
    application.processEvents()
    original_geometry = window.canvas.geometry()
    assert window.correction_mode.text() == 'Correction Mode'
    window.correction_mode.click()
    wait_for(lambda: window.correction_regions == [region])
    assert window.canvas.geometry() == original_geometry
    assert window.correction_count.text() == 'Corrections: 0'
    assert not any(b.isEnabled() for b in window.correction_buttons)
    button = QtCore.Qt.MouseButton.LeftButton
    for width in (1000, 1150):
        window.resize(width, 850)
        area = window.canvas.caption_rect(region).toAlignedRect()
        original = window.canvas.grab().toImage()
        QtTest.QTest.mouseMove(window.canvas, area.center())
        assert window.canvas.cursor().shape() == QtCore.Qt.CursorShape.IBeamCursor
        QtTest.QTest.mouseClick(window.canvas, button, pos=area.center())
        edited = window.canvas.grab().toImage()
        assert window.correction_cancel.font().pointSizeF() == pytest.approx(
            1.25 * window.correction_accept.font().pointSizeF()
        )
        assert (
            window.correction_accept.x()
            == window.correction_cancel.x() + window.correction_cancel.width()
        )
        assert original.copy(area.adjusted(1, 1, -2, -1)) == edited.copy(
            area.adjusted(1, 1, -2, -1)
        )
        editor = window.correction_editor.geometry()
        caret_x = editor.right() - 2
        red = QtGui.QColor('#d73737')
        assert all(
            edited.pixelColor(x, y) == red
            for x in (caret_x, caret_x + 1)
            for y in range(editor.top() + 1, editor.bottom())
        )
        assert edited.pixelColor(caret_x, editor.top()) != red
        assert edited.pixelColor(caret_x, editor.bottom()) != red
        painted_centres: list[float] = []
        for action in (window.correction_cancel, window.correction_accept):
            bounds = action.geometry()
            ring = QtGui.QRegion(bounds).subtracted(
                QtGui.QRegion(bounds.adjusted(0, 3, 0, -3))
            )
            for edge in ring:
                assert original.copy(edge) == edited.copy(edge)
            painted_columns = [
                x
                for x in range(bounds.left(), bounds.right() + 1)
                if original.copy(x, bounds.top(), 1, bounds.height())
                != edited.copy(x, bounds.top(), 1, bounds.height())
            ]
            assert painted_columns
            painted_centres.append((painted_columns[0] + painted_columns[-1]) / 2)
        assert painted_centres[1] - painted_centres[0] == pytest.approx(14, abs=1)
        QtTest.QTest.keyClick(window.correction_editor, QtCore.Qt.Key.Key_Escape)
        assert not window.correction_editor.isVisible()
    QtTest.QTest.mouseClick(window.canvas, button, pos=area.center())
    window.correction_editor.setText('Choose patch')
    QtTest.QTest.keyClick(window.correction_editor, QtCore.Qt.Key.Key_Return)
    assert window.correction_count.text() == 'Corrections: 1'
    assert all(b.isEnabled() for b in window.correction_buttons)
    assert not session.inputs and not session.keys
    window.correction_buttons[2].click()
    assert window.correction_mode.isChecked()
    assert window.correction_count.text() == 'Corrections: 0'
    wait_for(window.close)


def test_correction_caret_blinks_and_reappears_when_moved(
    application: QtWidgets.QApplication,
) -> None:
    with_window = QtWidgets.QWidget()
    editor = gui.CaptionEditor(with_window, 50)
    editor.resize(24, 22)
    editor.setText('ABC')
    with_window.show()
    editor.setFocus()
    wait_for(editor.hasFocus)

    def caret_is_red() -> bool:
        return editor.grab().toImage().pixelColor(1, 1).name() == '#d73737'

    assert caret_is_red()
    wait_for(lambda: not caret_is_red())
    wait_for(caret_is_red)
    wait_for(lambda: not caret_is_red())
    QtTest.QTest.keyClick(editor, QtCore.Qt.Key.Key_Left)
    assert caret_is_red()
    with_window.close()


def test_correction_selection_fills_the_gaps_on_each_selected_row(
    application: QtWidgets.QApplication,
) -> None:
    window = QtWidgets.QWidget()
    editor = gui.CaptionEditor(window, 500)
    editor.resize(68, 40)
    editor.glyphs = [
        QtCore.QRectF(4, 4, 6, 10),
        QtCore.QRectF(13, 9, 0, 0),
        QtCore.QRectF(21, 8, 6, 6),
        QtCore.QRectF(4, 23, 8, 10),
        QtCore.QRectF(29, 23, 8, 10),
    ]
    editor.setText('A bcD')
    window.show()
    window.setFocus()
    before = editor.grab().toImage()
    editor.setSelection(0, 4)
    after = editor.grab().toImage()
    # The space and the height above the shorter glyph fill continuously.
    for point in (QtCore.QPoint(13, 6), QtCore.QPoint(24, 6), QtCore.QPoint(8, 30)):
        assert after.pixelColor(point) != before.pixelColor(point)
    # The line gap and the unselected letter on the second row remain clear.
    for point in (QtCore.QPoint(8, 18), QtCore.QPoint(32, 30)):
        assert after.pixelColor(point) == before.pixelColor(point)
    window.close()


def test_failed_export_preserves_a_quit_draft(
    application: QtWidgets.QApplication,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    session = CapturedSession()
    region = TranslationRegion(
        index=0,
        message='browser',
        field='text',
        original='Browser',
        screen=0,
        left=2,
        top=1,
        right=6,
        bottom=3,
    )
    session.correction_regions = [region]
    window = EmulatorWindow(session)
    window.timer.stop()
    window.show()
    window.correction_mode.click()
    wait_for(lambda: window.correction_regions == [region])
    assert window.open_correction(window.canvas.caption_rect(region).center())
    window.correction_editor.setText('Choose patch')
    destination = tmp_path / 'draft.toml'
    monkeypatch.setattr(window, 'save_path', lambda *args: '')

    def choose_save(message_box: QtWidgets.QMessageBox) -> int:
        next(b for b in message_box.buttons() if b.text() == 'Save...').click()
        return 0

    monkeypatch.setattr(QtWidgets.QMessageBox, 'exec', choose_save)
    assert not window.close()
    assert window.correction_editor.text() == 'Choose patch'
    assert window.correction_mode.isChecked()
    assert window.correction_count.text() == 'Corrections: 0'
    monkeypatch.setattr(window, 'save_path', lambda *args: str(destination))
    wait_for(window.close)
    assert 'replacement = "Choose patch"' in destination.read_text()


def test_caption_edits_follow_the_field_across_display_updates(
    application: QtWidgets.QApplication,
) -> None:
    session = CapturedSession()
    first = TranslationRegion(
        index=0,
        message='browser',
        field='text',
        original='Same',
        screen=0,
        left=1,
        top=1,
        right=3,
        bottom=3,
    )
    second = first.model_copy(
        update={
            'index': 1,
            'message': 'setups',
            'left': 5,
            'right': 7,
        }
    )
    session.correction_regions = [first, second]
    window = EmulatorWindow(session)
    window.timer.stop()
    window.show()
    window.correction_mode.click()
    wait_for(lambda: window.correction_regions == [first, second])
    assert not window.open_correction(
        window.canvas.placement_rect(session.layout.displays['screen']).topLeft()
    )
    assert window.open_correction(window.canvas.caption_rect(second).center())
    window.correction_editor.setText('Other')
    window.correction_accept.click()
    assert window.open_correction(window.canvas.caption_rect(first).center())
    assert window.correction_editor.text() == 'Same'
    window.correction_cancel.click()
    moved = second.model_copy(update={'left': 2, 'right': 4})
    session.correction_regions = [moved]
    window.display_updates()
    assert window.open_correction(window.canvas.caption_rect(moved).center())
    assert window.correction_editor.text() == 'Other'
    window.correction_editor.setText('Same')
    window.correction_accept.click()
    assert window.correction_count.text() == 'Corrections: 0'
    wait_for(window.close)


def test_language_prompt_preserves_batch_and_contribution_uses_browser(
    application: QtWidgets.QApplication,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = CapturedSession()
    session.language = 'fr'
    session.correction_language_name = 'Français'
    region = TranslationRegion(
        index=0,
        message='browser',
        field='text',
        original='Navigateur de sons',
        screen=0,
        left=2,
        top=1,
        right=6,
        bottom=3,
    )
    session.correction_regions = [region]
    window = EmulatorWindow(session)
    window.timer.stop()
    window.show()
    window.correction_mode.click()
    wait_for(lambda: window.correction_regions == [region])
    assert window.open_correction(window.canvas.caption_rect(region).center())
    window.correction_editor.setText('Choisir un son')
    window.correction_accept.click()
    assert window.correction_count.text() == 'Corrections : 1'

    def continue_editing(dialog: QtWidgets.QMessageBox) -> int:
        dialog.defaultButton().click()
        return 0

    monkeypatch.setattr(QtWidgets.QMessageBox, 'exec', continue_editing)
    session.requested_correction_language = 'de'
    window.display_updates()
    wait_for(lambda: not session.requested_correction_language)
    assert window.language == 'fr'
    assert window.correction_count.text() == 'Corrections : 1'

    drafts: list[str] = []

    def open_issue(url: QtCore.QUrl) -> bool:
        drafts.append(url.toString())
        return len(drafts) == 2

    monkeypatch.setattr(QtGui.QDesktopServices, 'openUrl', open_issue)
    monkeypatch.setattr(QtWidgets.QMessageBox, 'warning', lambda *args: None)
    window.correction_buttons[0].click()
    assert window.correction_mode.isChecked()
    window.correction_buttons[0].click()
    assert not window.correction_mode.isChecked()
    queries = [parse_qs(urlsplit(u).query) for u in drafts]
    assert [q['title'] for q in queries] == [
        ['Translation correction for Français']
    ] * 2
    assert all('Choisir un son' in q['body'][0] for q in queries)
    wait_for(window.close)


@pytest.mark.parametrize('ratio', [1.0, 1.25, 1.5, 2.0, 3.0])
def test_display_size_and_origin_align_to_physical_pixels(ratio: float) -> None:
    bezel = QtCore.QRectF(27.3, 15.7, 187.8, 150.2)
    destination = display_rectangle(bezel, 160, 128, ratio)
    scale = destination.width() * ratio / 160
    assert scale == pytest.approx(round(scale))
    assert scale >= 1
    assert destination.height() * ratio / 128 == pytest.approx(scale)
    assert destination.left() * ratio == pytest.approx(
        round(destination.left() * ratio)
    )
    assert destination.top() * ratio == pytest.approx(round(destination.top() * ratio))
    assert abs(destination.center().x() - bezel.center().x()) * ratio <= 0.5 + 1e-9
    assert abs(destination.center().y() - bezel.center().y()) * ratio <= 0.5 + 1e-9


@pytest.mark.parametrize('ratio', [1.0, 1.25, 2.0])
def test_display_fits_a_bezel_smaller_than_its_native_pixels(ratio: float) -> None:
    bezel = QtCore.QRectF(27.3, 15.7, 75.8, 60.2)
    destination = display_rectangle(bezel, 160, 128, ratio)
    assert bezel.contains(destination)
    assert destination.width() / destination.height() == pytest.approx(160 / 128)


def test_display_pixel_columns_have_uniform_width_at_fractional_window_sizes(
    application: QtWidgets.QApplication,
) -> None:
    session = CapturedSession()
    session.frames['screen'] = b'\xf8\x00\x07\xe0' * 16
    canvas = ControllerCanvas(session, lambda operation: operation())
    canvas.resize(603, 407)
    image = canvas.grab().toImage()
    ratio = canvas.devicePixelRatioF()
    destination = display_rectangle(
        canvas.placement_rect(session.layout.displays['screen']), 8, 4, ratio
    )
    left = round(destination.left() * ratio)
    middle = round(destination.center().y() * ratio)
    scale = round(destination.width() * ratio / 8)
    for column in range(8):
        for offset in range(scale):
            assert image.pixelColor(left + column * scale + offset, middle).name() == (
                '#ff0000' if column % 2 == 0 else '#00ff00'
            )
    canvas.close()


def test_faceplate_keeps_live_pixels_and_switch_feedback_aligned_when_resized(
    application: QtWidgets.QApplication, tmp_path: Path
) -> None:
    artwork = tmp_path / 'faceplate.svg'
    artwork.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100">'
        '<rect width="100" height="100" fill="#243648"/></svg>'
    )
    session = CapturedSession()
    session.layout = session.layout.model_copy(update={'faceplate': artwork})
    canvas = ControllerCanvas(session, lambda operation: operation())
    for width, height in [(600, 400), (400, 600)]:
        canvas.resize(width, height)
        image = canvas.grab().toImage()
        switch = canvas.placement_rect(session.layout.controls['a']).center().toPoint()
        screen = (
            canvas.placement_rect(session.layout.displays['screen']).center().toPoint()
        )
        assert image.pixelColor(switch).name() == '#243648'
        assert image.pixelColor(screen).name() == '#ff0000'
        click(canvas, 'a', QtCore.Qt.MouseButton.RightButton)
        assert canvas.grab().toImage().pixelColor(switch).name() != '#243648'
        click(canvas, 'a', QtCore.Qt.MouseButton.RightButton)
    assert session.inputs == [('a', True), ('a', False)] * 2
    canvas.close()


def test_unreadable_faceplate_reports_its_path(
    application: QtWidgets.QApplication, tmp_path: Path
) -> None:
    session = CapturedSession()
    path = tmp_path / 'missing.svg'
    session.layout = session.layout.model_copy(update={'faceplate': path})
    with pytest.raises(ValueError, match='cannot load emulator faceplate'):
        ControllerCanvas(session, lambda operation: operation())


def test_inspector_consumes_output_history_and_steps_the_same_clock(
    application: QtWidgets.QApplication,
) -> None:
    session = CapturedSession()
    window = EmulatorWindow(session)
    window.timer.stop()
    session.messages.append(
        OutputEvent(kind='midi', endpoint='synth', data=b'\xf8', time_us=1000)
    )
    window.advance()
    wait_for(lambda: window.clock_label.text() == '0.010 s')
    assert session.time_us == 10000 and not window.running.isChecked()
    assert window.log.toPlainText() == '1.000 ms synth: f8'
    assert session.messages == []
    wait_for(window.close)


def test_running_clock_splits_a_long_gap_and_reaches_the_elapsed_time(
    application: QtWidgets.QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = CapturedSession()
    session.time_us = 1234
    requests: list[bytes] = []
    monkeypatch.setattr(session, 'advance', Session.advance.__get__(session))
    monkeypatch.setattr(session, 'request', requests.append)
    window = EmulatorWindow(session)
    window.timer.stop()
    window.running.setChecked(True)
    elapsed_us = 2 * MAX_REPLAY_ADVANCE_US + 2153
    monkeypatch.setattr(gui, 'monotonic_ns', lambda: window.origin + elapsed_us * 1000)

    window.tick()
    wait_for(lambda: window.time_us == 1234 + elapsed_us)

    assert session.time_us == 1234 + elapsed_us
    assert requests == [
        struct.pack('<BQB', 1, 1234 + MAX_REPLAY_ADVANCE_US, 0),
        struct.pack('<BQB', 1, 1234 + 2 * MAX_REPLAY_ADVANCE_US, 0),
        struct.pack('<BQ', 1, 1234 + elapsed_us),
    ]
    wait_for(window.close)


def test_stalled_clock_keeps_qt_responsive_and_serializes_pedal_input(
    application: QtWidgets.QApplication,
) -> None:
    entered = Event()
    acknowledge = Event()

    class StalledSession(CapturedSession):
        def advance(self, time_us: int, *, replay: bool = False) -> None:
            entered.set()
            if not acknowledge.wait(3):
                raise TimeoutError('test did not release stalled request')
            super().advance(time_us, replay=replay)

        def button(self, control_id: str, pressed: bool) -> None:
            assert acknowledge.is_set()
            super().button(control_id, pressed)

    session = StalledSession()
    window = EmulatorWindow(session)
    window.timer.stop()
    try:
        window.tick()
        wait_for(entered.is_set)
        rendered: list[QtGui.QPixmap] = []

        def press_switch() -> None:
            click(window.canvas, 'a', QtCore.Qt.MouseButton.RightButton)
            rendered.append(window.canvas.grab())

        QtCore.QTimer.singleShot(0, press_switch)
        wait_for(lambda: bool(rendered))
        assert not rendered[0].isNull()
        assert window.canvas.active == {'a'}
        assert session.inputs == []
        assert window.clock_label.text() == '0.000 s'
    finally:
        acknowledge.set()
        wait_for(window.close)
    assert session.inputs == [('a', True), ('a', False)]


def test_virtual_connection_toggle_reports_explicit_disconnect_and_reconnect(
    application: QtWidgets.QApplication,
) -> None:
    session = CapturedSession()
    session.target = session.target.model_copy(
        update={'midi_endpoints': [MidiEndpoint(name='synth', label='Synth', route=0)]}
    )
    window = EmulatorWindow(session)
    window.timer.stop()
    assert session.connections == []
    window.connected['synth'].setChecked(False)
    window.connected['synth'].setChecked(True)
    wait_for(lambda: len(session.connections) == 2)
    assert session.connections == [('synth', False), ('synth', True)]
    wait_for(window.close)
    assert session.closed


def test_expression_slider_uses_declared_sparse_port_binding(
    application: QtWidgets.QApplication,
) -> None:
    session = CapturedSession()
    session.target = session.target.model_copy(
        update={
            'trs_ports': {'expression': ['expression']},
            'midi_endpoints': [
                MidiEndpoint(name='expression', label='Expression', route=0, port=3)
            ],
        }
    )
    window = EmulatorWindow(session)
    window.timer.stop()
    sliders = window.findChildren(QtWidgets.QSlider)
    assert len(sliders) == 1
    sliders[0].setValue(731)
    wait_for(lambda: bool(session.expressions))
    assert session.expressions == [(3, 731)]
    wait_for(window.close)


def test_auxiliary_contacts_share_a_port_mask_and_release_on_focus_loss(
    application: QtWidgets.QApplication,
) -> None:
    session = CapturedSession()
    session.target = session.target.model_copy(
        update={
            'trs_ports': {'auxiliary': ['aux']},
            'midi_endpoints': [
                MidiEndpoint(name='auxiliary', label='Auxiliary', route=0, port=2)
            ],
        }
    )
    window = EmulatorWindow(session)
    window.timer.stop()
    first, second = window.auxiliary_contacts[2]
    first.pressed.emit()
    second.pressed.emit()
    first.released.emit()
    wait_for(lambda: len(session.auxiliary_inputs) == 3)
    assert session.auxiliary_inputs == [(2, 1), (2, 3), (2, 2)]
    QtWidgets.QApplication.sendEvent(
        window, QtCore.QEvent(QtCore.QEvent.Type.ActivationChange)
    )
    wait_for(lambda: len(session.auxiliary_inputs) == 4)
    assert session.auxiliary_inputs[-1] == (2, 0)
    assert not any(window.auxiliary_masks.values())
    wait_for(window.close)


@pytest.mark.parametrize('mode', ['manual', 'realtime', 'paused'])
def test_failed_runtime_stops_polling_and_closes_without_failed_requests(
    application: QtWidgets.QApplication, mode: str
) -> None:
    class Output:
        def __init__(self) -> None:
            self.packets: list[bytes] = []
            self.closed = False

        def send(self, packet: bytes) -> None:
            assert not self.closed
            self.packets.append(packet)

        def close(self) -> None:
            self.closed = True

    session = FailedSession()
    window = EmulatorWindow(session)
    window.timer.setInterval(60_000)
    output = Output()
    connection = HostMidi(False, True)
    connection.output = output
    connection.output_connected = True
    window.host['synth'] = connection
    # Two strikes of the held note, one already released, and a held sustain.
    # The other channel's note and pedal were both released normally.
    played = [
        b'\x90\x3c\x64',
        b'\x90\x3c\x64',
        b'\x90\x3c\x00',
        b'\xb0\x40\x7f',
        b'\x91\x40\x64',
        b'\x81\x40\x00',
        b'\xb1\x40\x7f',
        b'\xb1\x40\x00',
    ]
    session.messages.extend(
        OutputEvent(kind='midi', endpoint='synth', data=p, time_us=0) for p in played
    )
    window.display_updates()
    assert output.packets == played
    window.log.clear()
    window.canvas.keyboard.add('a')
    window.canvas.synchronize()
    wait_for(lambda: window.request is None)
    if mode == 'manual':
        window.advance()
    else:
        if mode == 'paused':
            window.running.setChecked(False)
            session.exit_code = 1
        window.tick()
    wait_for(lambda: not window.running.isEnabled())
    window.tick()
    window.advance()
    assert session.advance_calls == (0 if mode == 'paused' else 1)
    assert not window.timer.isActive() and not window.running.isChecked()
    reason = (
        'native emulator disconnected (exit 1)'
        if mode == 'paused'
        else 'backend timed out'
    )
    assert window.log.toPlainText() == f'Native emulator stopped: {reason}'
    assert window.canvas.active == set()
    assert output.closed
    assert output.packets == played + [b'\x80\x3c\x00', b'\xb0\x40\x00']
    wait_for(window.close)
    assert session.closed


def test_simulated_firmware_transition_is_visible_and_stops_controls(
    application: QtWidgets.QApplication,
) -> None:
    session = CapturedSession()
    window = EmulatorWindow(session)
    session.stock_firmware = True
    session.messages.append(
        OutputEvent(kind='firmware', time_us=0, message='Simulated stock firmware')
    )
    window.display_updates()
    assert window.log.toPlainText() == (
        'Simulated stock firmware selected; restart the session to return to CNTRL.'
    )
    assert window.clock_label.text() == 'Simulated stock firmware'
    assert not window.timer.isActive()
    assert not window.running.isChecked() and not window.running.isEnabled()
    assert not window.canvas.isEnabled()
    wait_for(window.close)


@pytest.mark.parametrize('dispatch_during_hold', [True, False])
def test_doom_handoff_displays_game_frames_and_accepts_pedals(
    application: QtWidgets.QApplication,
    dispatch_during_hold: bool,
) -> None:
    host = built_doom_host(Path(__file__).resolve().parents[1])
    if host is None:
        pytest.skip('Build the MC6 Pro Doom host to exercise the game handoff')
    session = CapturedSession()
    session.target.displays[:] = [
        TargetDisplay(id=name, label=name, width=160, height=128)
        for name in ('left', 'center', 'right')
    ]
    session.controller.controls.append(Button(id='f', name='F'))
    session.layout.controls['f'] = Placement(x=80, y=50, width=15, height=20)
    session.frames = {
        d.id: b'\xf8\x00' * (d.width * d.height) for d in session.target.displays
    }
    session.layout.displays.clear()
    session.layout.displays.update(
        {
            name: Placement(x=30 * i, y=10, width=20, height=16)
            for i, name in enumerate(('left', 'center', 'right'))
        }
    )
    window = EmulatorWindow(session, doom_host=host)
    window.running.setChecked(False)
    try:
        session.doom = True
        window.display_updates()
        assert set(window.canvas.frames) == {'left', 'right'}
        left = window.canvas.frames['left']
        right = window.canvas.frames['right']
        assert left != right
        for card in (left, right):
            assert len(card) == 160 * 128 * 2
            assert card[2 * 160 * 64 : 2 * 160 * 65] == bytes(2 * 160)
            assert any(card[: 2 * 160 * 40])
            assert any(card[2 * 160 * 100 :])
        wait_for(lambda: 'center' in window.canvas.frames)
        initial = window.canvas.frames['center']
        assert window.canvas.frames['left'] == left
        assert window.canvas.frames['right'] == right
        assert len(initial) == 160 * 128 * 2
        assert len(set(initial)) > 1
        click(window.canvas, 'b', QtCore.Qt.MouseButton.RightButton)
        wait_for(lambda: window.canvas.frames['center'] != initial)
        assert not session.inputs
        assert window.canvas.isEnabled()
        point = (
            window.canvas.placement_rect(session.layout.controls['f'])
            .center()
            .toPoint()
        )
        button = QtCore.Qt.MouseButton.LeftButton
        QtTest.QTest.mousePress(window.canvas, button, pos=point)
        if dispatch_during_hold:
            QtTest.QTest.qWait(2100)
            assert window.restart_requested
        else:
            # Deliver the release before Qt gets to dispatch the expired hold timer.
            QtTest.QTest.qSleep(2100)
        QtTest.QTest.mouseRelease(window.canvas, button, pos=point)
        wait_for(lambda: window.session_closed)
        assert window.restart_requested
    finally:
        wait_for(window.close)
    assert window.doom_process is None and session.closed


@pytest.mark.parametrize(
    'language,caption',
    [
        ('en', 'Real time'),
        ('fr', 'Temps réel'),
        ('de', 'Echtzeit'),
        ('es', 'Tiempo real'),
        ('it', 'Tempo reale'),
        ('pt-PT', 'Tempo real'),
        ('nl', 'Realtime'),
        ('pl', 'Czas rzeczywisty'),
        ('cs', 'Reálný čas'),
        ('sk', 'Reálny čas'),
        ('hu', 'Valós idő'),
        ('ro', 'Timp real'),
        ('sv', 'Realtid'),
        ('da', 'Realtid'),
        ('nb', 'Sanntid'),
        ('fi', 'Reaaliaika'),
        ('tr', 'Gerçek zaman'),
    ],
)
def test_desktop_follows_pedal_language_without_resetting_inputs(
    application: QtWidgets.QApplication, language: str, caption: str
) -> None:
    session = CapturedSession()
    session.target = session.target.model_copy(
        update={
            'trs_ports': {'expression': ['expression']},
            'midi_endpoints': [
                MidiEndpoint(name='expression', label='Expression', route=0, port=3)
            ],
            'relay_outputs': ['relay'],
        }
    )
    window = EmulatorWindow(session)
    window.timer.stop()
    slider = window.findChild(QtWidgets.QSlider)
    assert slider is not None
    slider.setValue(731)
    window.step.setValue(27)
    click(window.canvas, 'a', QtCore.Qt.MouseButton.RightButton)
    wait_for(lambda: window.request is None)
    session.messages.append(
        OutputEvent(kind='relay', endpoint='relay', value=1, time_us=0)
    )
    session.language = language
    window.display_updates()
    assert window.running.text() == caption
    assert (
        window.relay_labels['relay'].text()
        == catalogue.translation(language).messages['on'].text
    )
    assert window.connected['expression'].isChecked()
    assert slider.value() == 731 and session.expressions == [(3, 731)]
    assert window.step.value() == 27 and window.canvas.active == {'a'}
    assert session.inputs == [('a', True)]
    assert session.controller.controls[0].name == 'A'
    session.language = 'en'
    window.display_updates()
    assert window.running.text() == 'Real time'
    assert window.relay_labels['relay'].text() == 'On'
    wait_for(window.close)


def test_desktop_starts_in_the_mirrored_pedals_language(
    application: QtWidgets.QApplication,
) -> None:
    session = CapturedSession()
    session.mode = 'pedal mirror'
    session.language = 'fr'
    window = EmulatorWindow(session)
    window.timer.stop()
    assert window.running.text() == 'Temps réel'
    package_directory = Path(crashes.__file__).resolve().parent
    assert (
        window.windowTitle()
        == f'Test controller [miroir de la pédale] | {package_directory}'
    )
    assert set(catalogue.locales()) == {
        'en',
        'fr',
        'de',
        'es',
        'it',
        'pt-PT',
        'nl',
        'pl',
        'cs',
        'sk',
        'hu',
        'ro',
        'sv',
        'da',
        'nb',
        'fi',
        'tr',
    }
    for language in catalogue.locales():
        assert messages(language).keys() == messages('en').keys()
        assert dialog_messages(language).keys() == dialog_messages('en').keys()
    wait_for(window.close)


def test_hover_uses_screen_page_button_focus_and_active_language(
    application: QtWidgets.QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = CapturedSession()
    session.tooltip_context = ('status', (('browser', 1),))
    canvas = ControllerCanvas(session, lambda action: action())
    shown: list[str] = []
    monkeypatch.setattr(
        QtWidgets.QToolTip, 'showText', lambda position, text, *args: shown.append(text)
    )
    screen = canvas.placement_rect(session.layout.displays['screen']).center().toPoint()
    button = canvas.placement_rect(session.layout.controls['a']).center().toPoint()

    def hover(point: QtCore.QPoint) -> None:
        event = QtGui.QHelpEvent(
            QtCore.QEvent.Type.ToolTip, point, canvas.mapToGlobal(point)
        )
        application.sendEvent(canvas, event)

    hover(screen)
    hover(button)
    assert shown == ['<p>Current or selected patch</p>']
    shown.clear()
    monkeypatch.setattr(
        gui,
        'tooltip_messages',
        lambda language: {
            'browser': {'display-1': f'{language} screen'},
            'status': {'button-a': f'{language} button'},
            'time': {'button-a': f'{language} time'},
        },
    )
    hover(screen)
    hover(button)
    session.language = 'fr'
    session.tooltip_context = ('time', (('browser', 1),))
    canvas.update_tooltip_context()
    hover(screen)
    hover(button)
    assert shown == [
        '<p>en screen</p>',
        '<p>en button</p>',
        '<p>fr screen</p>',
        '<p>fr time</p>',
    ]


def test_hover_shows_information_and_logs_a_tooltip_mismatch(
    application: QtWidgets.QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = CapturedSession()
    session.tooltip_context = ('contact', (('contact', 1),))
    window = EmulatorWindow(session)
    window.timer.stop()
    canvas = window.canvas
    screen = canvas.placement_rect(session.layout.displays['screen']).center().toPoint()
    shown: list[str] = []
    monkeypatch.setattr(
        QtWidgets.QToolTip, 'showText', lambda position, text, *args: shown.append(text)
    )

    def hover() -> None:
        event = QtGui.QHelpEvent(
            QtCore.QEvent.Type.ToolTip, screen, canvas.mapToGlobal(screen)
        )
        application.sendEvent(canvas, event)

    def mismatched_catalogue(language: str) -> dict[str, dict[str, str]]:
        raise ValueError(
            f'Tooltip configuration does not match the pages for {language}'
        )

    try:
        with monkeypatch.context() as patch:
            patch.setattr(gui, 'tooltip_messages', mismatched_catalogue)
            hover()
            hover()
            assert window.log.toPlainText().count('Tooltip error:') == 1
            assert shown == []
        hover()
        assert shown == ['<p>Owner name and contact information</p>']
    finally:
        wait_for(window.close)


def test_hover_shows_the_doom_launcher_tooltip(
    application: QtWidgets.QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = CapturedSession()
    session.tooltip_context = ('doom', (('doom', 1),))
    canvas = ControllerCanvas(session, lambda action: action())
    shown: list[str] = []
    monkeypatch.setattr(
        QtWidgets.QToolTip, 'showText', lambda position, text, *args: shown.append(text)
    )
    screen = canvas.placement_rect(session.layout.displays['screen']).center().toPoint()
    event = QtGui.QHelpEvent(
        QtCore.QEvent.Type.ToolTip, screen, canvas.mapToGlobal(screen)
    )
    application.sendEvent(canvas, event)
    assert shown == ['<p>Doom launcher</p>']


def test_replay_controls_require_recording_before_save(
    application: QtWidgets.QApplication,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    session = CapturedSession()
    actions: list[bool | Path] = []
    monkeypatch.setattr(session, 'record_replay', actions.append)
    monkeypatch.setattr(session, 'write_replay', actions.append)
    window = EmulatorWindow(session)
    window.timer.stop()
    path = tmp_path / 'replay.toml'
    monkeypatch.setattr(window, 'save_path', lambda *_: str(path))
    assert not window.recording.isChecked()
    assert not window.replay.isEnabled()
    window.recording.click()
    wait_for(window.replay.isEnabled)
    window.recording.click()
    window.replay.click()
    wait_for(lambda: window.request is None)
    assert actions == [True, False, path]
    window.close()
    wait_for(lambda: window.session_closed)


def test_save_and_host_dialogs_use_the_pedals_language(
    application: QtWidgets.QApplication,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = CapturedSession()
    session.language = 'fr'
    window = EmulatorWindow(session)
    window.timer.stop()

    def save_dialog(dialog: QtWidgets.QFileDialog) -> int:
        assert dialog.windowTitle() == 'Enregistrer une capture de l’émulateur'
        assert (
            dialog.labelText(QtWidgets.QFileDialog.DialogLabel.Accept) == 'Enregistrer'
        )
        assert (
            dialog.labelText(QtWidgets.QFileDialog.DialogLabel.FileName)
            == 'Nom du fichier :'
        )
        assert dialog.testOption(QtWidgets.QFileDialog.Option.DontUseNativeDialog)
        assert QtCore.QCoreApplication.translate('QFileSystemModel', 'Name') == 'Nom'
        assert (
            QtCore.QCoreApplication.translate('QFileDialog', 'Go back') == 'Précédent'
        )
        return 0

    def host_dialog(dialog: QtWidgets.QInputDialog) -> int:
        assert dialog.windowTitle() == 'Entrée MIDI de l’hôte'
        assert dialog.okButtonText() == 'OK'
        assert dialog.cancelButtonText() == 'Annuler'
        return 0

    monkeypatch.setattr(QtWidgets.QFileDialog, 'exec', save_dialog)
    monkeypatch.setattr(QtWidgets.QInputDialog, 'exec', host_dialog)
    assert window.save_path('screenshot_title', 'controller.png', 'png') == ''
    assert not window.host_choice('host_input', 'DIN', ['Port 1'])[1]
    wait_for(window.close)


def test_clock_ticks_repaint_the_controller_only_when_pixels_change(
    application: QtWidgets.QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = CapturedSession()
    window = EmulatorWindow(session)
    window.timer.stop()
    paints = []
    monkeypatch.setattr(window.canvas, 'update', lambda: paints.append(session.time_us))
    for tick in range(1, 101):
        session.time_us = tick * 10000
        if tick == 50:
            session.frames['screen'] = b'\\0' * 64
        window.display_updates()
    assert window.canvas.frames == session.frames
    assert window.clock_label.text() == '1.000 s'
    assert paints == [500000]
    wait_for(window.close)


def test_empty_project_add_config_and_cli_edit_round_trip(
    application: QtWidgets.QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    folder = tmp_path / 'show'
    folder.mkdir()
    monkeypatch.chdir(folder)
    monkeypatch.setattr('sys.argv', ['cntrl', 'project', 'create', 'mc6-pro'])
    cli.main()
    source = folder / 'keys.toml'
    original = (
        'brightness = 123\n'
        '[instruments.keys]\noutput = "din"\nchannel = 1\n'
        '[instruments.keys.controllers]\nvolume = 11\nexpression = 21\n'
    )
    source.write_text(original)
    window = DesktopWindow(
        tmp_path / 'preferences.toml', Path(__file__).resolve().parents[1]
    )
    window.open_project(folder)
    assert window.folder == folder.resolve()
    assert window.preview is None
    monkeypatch.setattr(
        QtWidgets.QInputDialog, 'getItem', lambda *args: ('setup', True)
    )
    monkeypatch.setattr(
        QtWidgets.QFileDialog, 'getOpenFileName', lambda *args: (str(source), '')
    )
    monkeypatch.setattr(
        QtWidgets.QInputDialog, 'getText', lambda *args, **kwargs: ('Live', True)
    )
    window.add_config()
    assert window.setup_key == 'Live'
    monkeypatch.setattr('sys.argv', ['cntrl', '--offline', 'setup.Encore={}'])
    cli.main()
    monkeypatch.setattr(
        'sys.argv', ['cntrl', '--offline', 'setup.current.brightness=100']
    )
    cli.main()
    window.open_project(folder)
    assert window.setup_key == 'Encore'
    assert project.current_settings(folder, project.load(folder)).brightness == 100
    monkeypatch.setattr(
        QtWidgets.QInputDialog, 'getItem', lambda *args: ('device', True)
    )
    monkeypatch.setattr(
        QtWidgets.QInputDialog, 'getText', lambda *args: ('language', True)
    )
    monkeypatch.setattr(
        QtWidgets.QInputDialog, 'getMultiLineText', lambda *args: ('"fr"', True)
    )
    window.edit_state()
    assert project.device_document(folder, project.load(folder))['language'] == 'fr'
    monkeypatch.setattr(
        'sys.argv',
        ['cntrl', '--offline', 'instr.keys.controllers.volume', '=', '7'],
    )
    cli.main()
    window.open_project(folder)
    monkeypatch.setattr(
        QtWidgets.QInputDialog, 'getItem', lambda *args: ('instr', True)
    )
    monkeypatch.setattr(
        QtWidgets.QInputDialog, 'getText', lambda *args: ('keys.controllers.pan', True)
    )
    monkeypatch.setattr(
        QtWidgets.QInputDialog, 'getMultiLineText', lambda *args: ('10', True)
    )
    window.edit_state()
    instrument = project.current_settings(folder, project.load(folder)).instruments[
        'keys'
    ]
    assert instrument['controllers'] == {'volume': 7, 'expression': 21, 'pan': 10}
    capsys.readouterr()
    monkeypatch.setattr('sys.argv', ['cntrl', 'instr.keys.controllers'])
    cli.main()
    assert tomlkit.parse(capsys.readouterr().out) == instrument['controllers']
    assert source.read_text() == original
    window.close()


def test_get_changes_from_pedal_reviews_all_setups_and_selection(
    application: QtWidgets.QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from contextlib import nullcontext
    from unittest.mock import Mock

    from cntrl.browser import backups, project_sync, songs, transport
    from cntrl.browser.setup_sync_store import Choice
    from cntrl.firmware.distribution import controller_directory

    folder = tmp_path / 'show'
    project.create(folder, 'Show', 'mc6-pro')
    project.add_setup(folder, 'One')
    value = project.add_setup(folder, 'Two')
    target = controller_directory(value.controller) / 'target.toml'
    for name, duration in [('One', 0.2), ('Two', 0.4)]:
        value = project.with_changes(
            folder, value, name, {'scrolling.horizontal_duration': duration}, removed=[]
        )
    pedal = project_sync.compiled_state(folder, value, target)
    client = Mock()
    client.request.return_value = 'CNTRL STATUS model=mc6-pro'
    client.current.return_value = 'One'
    client.catalogue.return_value = [
        transport.SetupEntry(name=n, valid=True, modified=0, length=len(d), checksum=0)
        for n, d in pedal.items()
    ]
    client.download.side_effect = pedal.__getitem__
    monkeypatch.setattr(transport, 'SerialConnection', lambda port: nullcontext())
    monkeypatch.setattr(transport, 'SetupClient', lambda connection: client)
    remote = songs.Library.model_validate(
        {'songs': [{'name': 'Opening', 'patches': [{'scene': {}}]}]}
    )
    payload = songs.encode(remote, backups.read_target(target))
    monkeypatch.setattr(songs, 'download', lambda client: payload)
    device = devices.Device(port=Path('test'), name=value.controller)
    window = DesktopWindow(
        tmp_path / 'preferences.toml', Path(__file__).resolve().parents[1]
    )
    monkeypatch.setattr(window, 'choose_pedal', lambda: device)
    window.open_project(folder)
    window.get_pedal_changes()
    review = window.pedal_review
    assert review is not None, window.statusBar().currentMessage()
    labels = [review.table.item(i, 0).text() for i in range(review.table.rowCount())]
    assert 'One / Horizontal scroll time' in labels
    assert 'Two / Horizontal scroll time' in labels
    assert 'Selected setup' in labels
    assert 'songs / Opening' in labels
    assert not review.apply.isEnabled()
    for box in review.selections:
        box.setCurrentIndex(box.findData(Choice.pedal.value))
    review.apply.click()
    assert window.setup_key == 'One', window.statusBar().currentMessage()
    assert (
        project.load(folder).setup['Two'].edits['scrolling.horizontal_duration'] == 0.4
    )
    window.close()


def test_desktop_pedal_menu_shows_cli_compatibility(
    application: QtWidgets.QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from contextlib import nullcontext
    from unittest.mock import Mock

    from cntrl.browser import transport

    device = devices.Device(port=Path('test'), name='CNTRL')
    monkeypatch.setattr(devices, 'connected', lambda: [device])
    connection = Mock()
    connection.line.side_effect = [
        'CNTRL READY 47 0 00000000 git=123abcd model=mc6-pro',
        'CNTRL FORMAT 32814 1 2 3',
    ] * 3
    monkeypatch.setattr(
        transport, 'SerialConnection', lambda port, **kwargs: nullcontext(connection)
    )
    expected = cli.Version().report()
    shown = []
    monkeypatch.setattr(
        QtWidgets.QMessageBox, 'exec', lambda box: shown.append(box.text())
    )
    window = DesktopWindow(tmp_path / 'preferences.toml', tmp_path)
    menu = next(a.menu() for a in window.menuBar().actions() if a.text() == 'Pedal')
    next(a for a in menu.actions() if a.text() == 'Check Compatibility…').trigger()
    assert shown == [expected]
    assert 'incompatible (setup schema 47' in expected
    folder = tmp_path / 'show'
    project.create(folder, 'Show', 'mc6-pro')
    window.open_project(folder)
    window.copy_to_pedal()
    assert 'setup schema 47' in window.statusBar().currentMessage()
    assert window.preferences.pedal_copy is None
    window.close()


def test_copy_empty_state_from_desktop_confirms_and_verifies_removals(
    application: QtWidgets.QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from contextlib import nullcontext
    from unittest.mock import Mock

    from cntrl.browser import (
        backups,
        global_overlay,
        project_copy,
        songs,
        storage_info,
        transport,
    )
    from cntrl.firmware.distribution import controller_directory

    folder = tmp_path / 'show'
    value = project.create(folder, 'Show', 'mc6-pro')
    old = tmp_path / 'old'
    project.create(old, 'Before', value.controller)
    previous = project.add_setup(old, 'Retired')
    target = controller_directory(value.controller) / 'target.toml'
    options = project_copy.prepare(old, previous, target)
    remote = songs.Library.model_validate(
        {'songs': [{'name': 'Opening', 'patches': [{'scene': {}}]}]}
    )
    live = songs.encode(remote, backups.read_target(target))
    client = Mock()
    client.request.side_effect = lambda command: (
        'CNTRL READY model=mc6-pro device_globals=1'
        if command == 'CNTRL STATUS'
        else 'CNTRL END'
    )
    client.catalogue.return_value = [
        transport.SetupEntry(
            name='Retired', valid=True, modified=0, length=1, checksum=0
        )
    ]
    client.download.return_value = options.image.setups['Retired']
    client.download_source.return_value = options.archive
    client.download_bundle.return_value = options.bundle
    client.current.return_value = 'Retired'
    client.global_settings.return_value = global_overlay.Overlay(values={0: 100})
    monkeypatch.setattr(transport, 'SerialConnection', lambda port: nullcontext(client))
    monkeypatch.setattr(transport, 'SetupClient', lambda connection: client)
    report = storage_info.StorageInfo(
        capacity_bytes=10**8,
        allocation_unit_bytes=4096,
        usable_bytes=10**8,
        free_bytes=10**8,
        used_bytes=0,
    )
    monkeypatch.setattr(storage_info, 'scan', lambda client: report)
    monkeypatch.setattr(
        songs, 'download', lambda client, undo=False: b'' if undo else live
    )
    upload = Mock()
    monkeypatch.setattr(songs, 'upload', upload)

    def commit(bundle: bytes, library: bytes) -> None:
        nonlocal live
        assert bundle == b''
        assert not songs.decode(library).songs
        live = library
        client.catalogue.return_value = []
        client.current.return_value = ''
        client.global_settings.return_value = global_overlay.Overlay()

    device = devices.Device(port=Path('test'), name=value.controller)
    monkeypatch.setattr(devices, 'connected', lambda: [device])
    window = DesktopWindow(
        tmp_path / 'preferences.toml', Path(__file__).resolve().parents[1]
    )
    window.open_project(folder)
    confirm = Mock(return_value=False)
    monkeypatch.setattr(window, 'confirm', confirm)
    button = next(
        b
        for b in window.findChildren(QtWidgets.QPushButton)
        if b.text() == 'Copy to Pedal…'
    )
    assert not button.isHidden()
    button.click()
    assert confirm.called, window.statusBar().currentMessage()
    message = confirm.call_args.args[1]
    assert all(n in message for n in ('Remove', 'Opening', 'Retired', 'brightness'))
    client.begin_deployment.assert_not_called()
    confirm.return_value = True
    client.commit_deployment.side_effect = transport.UsbReplyError('disconnected')
    button.click()
    assert window.preferences.pedal_copy is not None, (
        window.statusBar().currentMessage()
    )
    assert window.preferences.pedal_copy.upload.backup.is_file()
    client.recover_deployment.assert_called_once()
    window.check_pedal_copy()
    assert 'Previous State active' in window.statusBar().currentMessage()
    client.commit_deployment.side_effect = commit
    button.click()
    assert 'Copied and verified' in window.statusBar().currentMessage()
    assert window.preferences.pedal_copy is None
    client.copy_bundle.assert_not_called()
    client.select.assert_not_called()
    assert not client.replace_globals.call_args.args[0].values
    assert not songs.decode(upload.call_args.args[1]).songs
    window.close()
