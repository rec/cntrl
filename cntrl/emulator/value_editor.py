"""Edit a named setup value, independently of its live performance value."""

from pydantic import JsonValue
from PySide6 import QtWidgets

from ..browser.models import ValueDefinition


class ValueEditor(QtWidgets.QDialog):
    def __init__(
        self, definitions: dict[str, ValueDefinition], parent: QtWidgets.QWidget
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle('Edit Values')
        form = QtWidgets.QFormLayout(self)
        self.name = QtWidgets.QComboBox()
        self.name.setEditable(True)
        self.name.addItems(sorted(definitions, key=str.casefold))
        self.name.setPlaceholderText('Enter a new name')
        form.addRow('Name', self.name)
        self.kind = QtWidgets.QComboBox()
        self.kind.addItems(['Number', 'On or off'])
        form.addRow('Type', self.kind)
        self.initial = QtWidgets.QSpinBox()
        self.minimum = QtWidgets.QSpinBox()
        self.maximum = QtWidgets.QSpinBox()
        for label, field in (
            ('Initial', self.initial),
            ('Minimum', self.minimum),
            ('Maximum', self.maximum),
        ):
            field.setRange(-32768, 32767)
            form.addRow(label, field)
        self.maximum.setValue(127)
        self.flag = QtWidgets.QCheckBox('Initially on')
        form.addRow(self.flag)
        self.offline = QtWidgets.QCheckBox('Save to project only')
        form.addRow(self.offline)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Save
            | QtWidgets.QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

        def display_kind(index: int) -> None:
            for field in (self.initial, self.minimum, self.maximum):
                form.setRowVisible(field, index == 0)
            form.setRowVisible(self.flag, index == 1)

        def select(name: str) -> None:
            if (item := definitions.get(name)) is None:
                return
            if isinstance(item.initial, bool):
                self.kind.setCurrentIndex(1)
                self.flag.setChecked(item.initial)
            else:
                self.kind.setCurrentIndex(0)
                self.initial.setValue(item.initial)
                assert item.minimum is not None and item.maximum is not None
                self.minimum.setValue(item.minimum)
                self.maximum.setValue(item.maximum)

        self.kind.currentIndexChanged.connect(display_kind)
        self.name.currentTextChanged.connect(select)
        display_kind(0)
        select(self.name.currentText())

    def definition(self) -> dict[str, JsonValue]:
        if self.kind.currentIndex() == 1:
            return {'initial': self.flag.isChecked()}
        return {
            'initial': self.initial.value(),
            'minimum': self.minimum.value(),
            'maximum': self.maximum.value(),
        }
