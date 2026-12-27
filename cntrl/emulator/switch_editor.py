"""Assign a patch or an ordered cycle of patches on the Switches page."""

from pydantic import BaseModel, Field
from PySide6 import QtWidgets

from ..browser import models, project
from .controller_picker import ControllerPicker
from .sequence_editor import SequenceEditor


class SwitchDraft(BaseModel, frozen=True):
    switch: str
    first: str
    second: str
    additional: list[str] = Field(default_factory=list)
    focus: str = ''
    instrument: str = ''
    controller: str = ''
    value: int = 0


class SwitchEditor(QtWidgets.QDialog):
    def __init__(
        self, settings: models.Setup, switches: list[str], parent: QtWidgets.QWidget
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle('Edit Switches')
        self.settings = settings
        form = QtWidgets.QFormLayout(self)
        self.switch = QtWidgets.QComboBox()
        self.switch.setObjectName('switch')
        self.switch.addItems(switches)
        form.addRow('Switch', self.switch)
        self.current = QtWidgets.QLabel()
        self.current.setWordWrap(True)
        form.addRow('Current action', self.current)
        self.controller = ControllerPicker(settings)
        self.controller.insertItem(0, 'Play a patch')
        self.controller.setCurrentIndex(0)
        self.controller.setObjectName('controller')
        self.value = QtWidgets.QSpinBox()
        self.value.setRange(0, 127)
        self.value.setObjectName('value')
        if self.controller.count() > 1:
            form.addRow('MIDI controller', self.controller)
            form.addRow('Value', self.value)
        self.first = QtWidgets.QComboBox()
        self.first.setObjectName('first')
        self.first.addItems(list(settings.patches))
        form.addRow('Play', self.first)
        self.second = QtWidgets.QComboBox()
        self.second.setObjectName('second')
        self.second.addItem('Play one patch', '')
        for patch in settings.patches:
            self.second.addItem(patch, patch)
        form.addRow('Alternate with', self.second)
        self.additional: list[str] = []
        self.more = QtWidgets.QPushButton()
        self.more.setObjectName('more')
        self.more.clicked.connect(self.edit_more)
        form.addRow(self.more)

        def action_changed() -> None:
            named = self.controller.currentData() is not None
            for field in (self.first, self.second, self.more):
                field.setEnabled(not named)
            self.value.setEnabled(named)

        self.controller.currentIndexChanged.connect(action_changed)
        action_changed()
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok
            | QtWidgets.QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        self.switch.currentTextChanged.connect(self.show_assignment)
        self.show_assignment(self.switch.currentText())

    def draft(self) -> SwitchDraft:
        focus = self.focusWidget()
        instrument, controller = self.controller.currentData() or ('', '')
        return SwitchDraft(
            switch=self.switch.currentText(),
            first=self.first.currentText(),
            second=str(self.second.currentData()),
            additional=self.additional,
            focus=focus.objectName() if focus is not None else '',
            instrument=instrument,
            controller=controller,
            value=self.value.value(),
        )

    def restore(self, draft: SwitchDraft) -> None:
        self.switch.setCurrentText(draft.switch)
        self.first.setCurrentText(draft.first)
        index = self.second.findData(draft.second)
        if index >= 0:
            self.second.setCurrentIndex(index)
        self.set_more(draft.additional)
        self.controller.select(draft.instrument, draft.controller)
        self.value.setValue(draft.value)
        if draft.focus and (widget := self.findChild(QtWidgets.QWidget, draft.focus)):
            widget.setFocus()

    def show_assignment(self, button: str) -> None:
        name, assignment = project.find_switch(self.settings, button)
        self.first.setCurrentIndex(0)
        self.second.setCurrentIndex(0)
        self.controller.setCurrentIndex(0 if self.settings.patches else 1)
        self.value.setValue(0)
        self.set_more([])
        if not assignment:
            self.current.setText('Unassigned')
            return
        if isinstance(action := assignment.get('on'), dict) and isinstance(
            name := action.get('controller'), str
        ):
            self.controller.select(str(action.get('instrument', '')), name)
            self.value.setValue(int(action.get('value', 0)))
            self.current.setText(name)
            return
        if (
            isinstance(first := assignment.get('on'), str)
            and first in self.settings.patches
            and assignment.get('mode', 'press') == 'press'
        ):
            self.current.setText(first)
            self.first.setCurrentText(first)
            return
        if (
            isinstance(steps := assignment.get('steps'), list)
            and len(steps) >= 2
            and all(isinstance(s, str) and s in self.settings.patches for s in steps)
        ):
            self.current.setText(' → '.join(steps))
            self.first.setCurrentText(steps[0])
            self.second.setCurrentIndex(self.second.findData(steps[1]))
            self.set_more(steps[2:])
            return
        self.current.setText(str(assignment.get('display_name') or name))

    def set_more(self, states: list[str]) -> None:
        self.additional = states
        self.more.setText(f'More States… ({len(states)})' if states else 'More States…')

    def edit_more(self) -> None:
        selected = {self.first.currentText(), self.second.currentData()}
        available = [n for n in self.settings.patches if n not in selected]
        if not available and not self.additional:
            QtWidgets.QMessageBox.information(
                self, 'More Switch States', 'Add another patch to this setup first.'
            )
            return
        dialog = SequenceEditor('More Switch States', available, self, ask_name=False)
        dialog.entries.addItems(self.additional)
        if dialog.exec():
            self.set_more(dialog.sequence())
