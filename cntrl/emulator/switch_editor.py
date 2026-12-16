"""Assign a sound or an alternating pair of sounds on the Switches page."""

from pydantic import BaseModel
from PySide6 import QtWidgets

from ..browser import models, project


class SwitchDraft(BaseModel, frozen=True):
    switch: str
    first: str
    second: str
    focus: str = ''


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
        self.first = QtWidgets.QComboBox()
        self.first.setObjectName('first')
        self.first.addItems(list(settings.patches))
        form.addRow('Play', self.first)
        self.second = QtWidgets.QComboBox()
        self.second.setObjectName('second')
        self.second.addItem('Play one sound', '')
        for sound in settings.patches:
            self.second.addItem(sound, sound)
        form.addRow('Alternate with', self.second)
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
        return SwitchDraft(
            switch=self.switch.currentText(),
            first=self.first.currentText(),
            second=str(self.second.currentData()),
            focus=focus.objectName() if focus is not None else '',
        )

    def restore(self, draft: SwitchDraft) -> None:
        self.switch.setCurrentText(draft.switch)
        self.first.setCurrentText(draft.first)
        index = self.second.findData(draft.second)
        if index >= 0:
            self.second.setCurrentIndex(index)
        if draft.focus and (widget := self.findChild(QtWidgets.QWidget, draft.focus)):
            widget.setFocus()

    def show_assignment(self, button: str) -> None:
        name, assignment = project.find_switch(self.settings, button)
        self.first.setCurrentIndex(0)
        self.second.setCurrentIndex(0)
        if not assignment:
            self.current.setText('Unassigned')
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
            and len(steps) == 2
            and all(isinstance(s, str) and s in self.settings.patches for s in steps)
        ):
            self.current.setText(f'Alternate {steps[0]} and {steps[1]}')
            self.first.setCurrentText(steps[0])
            self.second.setCurrentIndex(self.second.findData(steps[1]))
            return
        self.current.setText(str(assignment.get('display_name') or name))
