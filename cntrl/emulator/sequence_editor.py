"""Build an ordered list of sounds or songs."""

from typing import Literal

from pydantic import BaseModel
from PySide6 import QtWidgets


class SequenceDraft(BaseModel, frozen=True):
    kind: Literal['song', 'setlist']
    name: str
    available: str
    entries: list[str]
    selection: int
    scroll: int
    focus: str


class SequenceEditor(QtWidgets.QDialog):
    def __init__(
        self,
        title: str,
        names: list[str],
        parent: QtWidgets.QWidget,
        *,
        ask_name: bool = True,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        form = QtWidgets.QFormLayout(self)
        self.name = QtWidgets.QLineEdit()
        self.name.setObjectName('name')
        if ask_name:
            form.addRow('Name', self.name)
        else:
            self.name.hide()
        actions = QtWidgets.QHBoxLayout()
        self.available = QtWidgets.QComboBox()
        self.available.setObjectName('available')
        self.available.addItems(names)
        actions.addWidget(self.available, 1)
        add = QtWidgets.QPushButton('Add')
        add.setEnabled(bool(names))
        add.clicked.connect(self.add_entry)
        actions.addWidget(add)
        form.addRow(actions)
        self.entries = QtWidgets.QListWidget()
        self.entries.setObjectName('entries')
        form.addRow(self.entries)
        ordering = QtWidgets.QHBoxLayout()
        for label, amount in [('Move Up', -1), ('Move Down', 1)]:
            button = QtWidgets.QPushButton(label)
            button.clicked.connect(
                lambda checked=False, delta=amount: self.move_entry(delta)
            )
            ordering.addWidget(button)
        remove = QtWidgets.QPushButton('Remove')
        remove.clicked.connect(lambda: self.entries.takeItem(self.entries.currentRow()))
        ordering.addWidget(remove)
        form.addRow(ordering)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok
            | QtWidgets.QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def add_entry(self) -> None:
        self.entries.addItem(self.available.currentText())
        self.entries.setCurrentRow(self.entries.count() - 1)

    def move_entry(self, delta: int) -> None:
        row = self.entries.currentRow()
        if 0 <= row < self.entries.count() and 0 <= row + delta < self.entries.count():
            item = self.entries.takeItem(row)
            self.entries.insertItem(row + delta, item)
            self.entries.setCurrentItem(item)

    def sequence(self) -> list[str]:
        return [self.entries.item(row).text() for row in range(self.entries.count())]

    def draft(self, kind: Literal['song', 'setlist']) -> SequenceDraft:
        focus = self.focusWidget()
        return SequenceDraft(
            kind=kind,
            name=self.name.text(),
            available=self.available.currentText(),
            entries=self.sequence(),
            selection=self.entries.currentRow(),
            scroll=self.entries.verticalScrollBar().value(),
            focus=focus.objectName() if focus is not None else '',
        )

    def restore(self, draft: SequenceDraft) -> None:
        self.name.setText(draft.name)
        self.available.setCurrentText(draft.available)
        self.entries.addItems(draft.entries)
        self.entries.setCurrentRow(draft.selection)
        self.entries.verticalScrollBar().setValue(draft.scroll)
        if draft.focus and (widget := self.findChild(QtWidgets.QWidget, draft.focus)):
            widget.setFocus()
