"""Reorder the pages already available on a project’s controller."""

from collections import Counter
from typing import Literal

from pydantic import BaseModel
from PySide6 import QtCore, QtWidgets

from ..browser.models import PageRegion


class PageDraft(BaseModel, frozen=True):
    kind: Literal['pages'] = 'pages'
    regions: dict[str, list[str]]
    region: str
    selection: int
    scroll: int
    focus: str


class PageEditor(QtWidgets.QDialog):
    def __init__(
        self, regions: dict[str, PageRegion], parent: QtWidgets.QWidget
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle('Reorder Pages')
        self.regions = {name: list(region.pages) for name, region in regions.items()}
        column = QtWidgets.QVBoxLayout(self)
        self.region = QtWidgets.QComboBox()
        self.region.setObjectName('region')
        for name in regions:
            self.region.addItem(name.replace('-', ' ').title(), name)
        column.addWidget(self.region)
        self.pages = QtWidgets.QListWidget()
        self.pages.setObjectName('pages')
        column.addWidget(self.pages)
        controls = QtWidgets.QHBoxLayout()
        for label, amount in [('Move Up', -1), ('Move Down', 1)]:
            button = QtWidgets.QPushButton(label)
            button.clicked.connect(
                lambda checked=False, delta=amount: self.move_page(delta)
            )
            controls.addWidget(button)
        column.addLayout(controls)
        actions = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok
            | QtWidgets.QDialogButtonBox.StandardButton.Cancel
        )
        actions.accepted.connect(self.accept)
        actions.rejected.connect(self.reject)
        column.addWidget(actions)
        self.region.currentIndexChanged.connect(self.show_region)
        self.show_region()

    def show_region(self) -> None:
        self.pages.clear()
        for name in self.regions[str(self.region.currentData())]:
            label = name if name != 'None' else '(Leave page area blank)'
            item = QtWidgets.QListWidgetItem(label)
            item.setData(QtCore.Qt.ItemDataRole.UserRole, name)
            self.pages.addItem(item)
        self.pages.setCurrentRow(0)

    def move_page(self, delta: int) -> None:
        row = self.pages.currentRow()
        destination = row + delta
        if not (
            0 <= row < self.pages.count() and 0 <= destination < self.pages.count()
        ):
            return
        pages = self.regions[str(self.region.currentData())]
        pages.insert(destination, pages.pop(row))
        item = self.pages.takeItem(row)
        self.pages.insertItem(destination, item)
        self.pages.setCurrentItem(item)

    def draft(self) -> PageDraft:
        focus = self.focusWidget()
        return PageDraft(
            regions=self.regions,
            region=str(self.region.currentData()),
            selection=self.pages.currentRow(),
            scroll=self.pages.verticalScrollBar().value(),
            focus=focus.objectName() if focus is not None else '',
        )

    def restore(self, draft: PageDraft) -> None:
        for region, pages in draft.regions.items():
            if region in self.regions and Counter(pages) == Counter(
                self.regions[region]
            ):
                self.regions[region] = list(pages)
        if (index := self.region.findData(draft.region)) >= 0:
            self.region.setCurrentIndex(index)
        self.show_region()
        self.pages.setCurrentRow(draft.selection)
        self.pages.verticalScrollBar().setValue(draft.scroll)
        if draft.focus and (widget := self.findChild(QtWidgets.QWidget, draft.focus)):
            widget.setFocus()
