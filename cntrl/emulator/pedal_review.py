"""Choose which pedal edits to keep in a project."""

from PySide6 import QtWidgets

from ..browser.setup_sync_store import Choice, Review, Value


class PedalReview(QtWidgets.QDialog):
    def __init__(
        self,
        review: Review,
        parent: QtWidgets.QWidget,
        choices: list[str] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle('Review Pedal Changes')
        self.resize(800, 360)
        self.selections: list[QtWidgets.QComboBox] = []
        rows = QtWidgets.QVBoxLayout(self)
        table = self.table = QtWidgets.QTableWidget(len(review.changes), 5)
        table.setHorizontalHeaderLabels(
            ['Setting', 'Last Copy', 'Computer', 'Pedal', 'Keep']
        )
        table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        table.horizontalHeader().setSectionResizeMode(
            QtWidgets.QHeaderView.ResizeMode.Stretch
        )
        for row, change in enumerate(review.changes):
            duration = change.path == ['scrolling', 'horizontal_duration']
            field = (
                'Horizontal scroll time'
                if duration
                else ' / '.join(str(p).replace('_', ' ') for p in change.path)
            )
            values = [change.base, change.host, change.pedal]
            for column, value in enumerate(
                [field, *(shown_value(v, duration) for v in values)]
            ):
                table.setItem(row, column, QtWidgets.QTableWidgetItem(value))
            choice = QtWidgets.QComboBox()
            choice.addItem('Choose…', Choice.unresolved.value)
            choice.addItem('Computer', Choice.host.value)
            choice.addItem('Pedal', Choice.pedal.value)
            choice.setCurrentIndex(
                choice.findData(
                    choices[row]
                    if choices and row < len(choices)
                    else change.choice.value
                )
            )
            table.setCellWidget(row, 4, choice)
            self.selections.append(choice)
        rows.addWidget(table)
        actions = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Apply
            | QtWidgets.QDialogButtonBox.StandardButton.Cancel
        )
        self.apply = actions.button(QtWidgets.QDialogButtonBox.StandardButton.Apply)
        self.apply.clicked.connect(self.accept)
        actions.rejected.connect(self.reject)
        rows.addWidget(actions)
        for choice in self.selections:
            choice.currentIndexChanged.connect(self.validate_choices)
        self.validate_choices()

    def choices(self) -> list[Choice]:
        return [Choice(s.currentData() or Choice.unresolved) for s in self.selections]

    def validate_choices(self) -> None:
        self.apply.setEnabled(
            all(choice != Choice.unresolved for choice in self.choices())
        )


def shown_value(value: Value, duration: bool) -> str:
    if not value.present:
        return '—'
    if isinstance(value.value, bool):
        return 'On' if value.value else 'Off'
    if duration and isinstance(value.value, (int, float)):
        return f'{value.value * 1000:g} ms'
    return str(value.value)
