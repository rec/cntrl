"""Choose an instrument's named MIDI controller."""

from PySide6 import QtWidgets

from ..browser.compiler_inputs import instrument_from_source
from ..browser.models import Setup


class ControllerPicker(QtWidgets.QComboBox):
    def __init__(self, settings: Setup) -> None:
        super().__init__()
        for alias, raw in settings.instruments.items():
            for name in instrument_from_source(alias, raw).controllers:
                self.addItem(f'{name} ({alias})', (alias, name))

    def select(self, instrument: str, controller: str) -> None:
        for index in range(self.count()):
            if self.itemData(index) == (instrument, controller):
                self.setCurrentIndex(index)
                return
