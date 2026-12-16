"""Choose an instrument and program number for a named sound."""

from typing import Literal

from pydantic import BaseModel
from PySide6 import QtWidgets

from ..browser import models


class SoundDraft(BaseModel, frozen=True):
    kind: Literal['sound'] = 'sound'
    name: str
    instrument: str
    instrument_name: str
    output: str
    channel: str
    program: str
    bank: str
    focus: str = ''


class SoundEditor(QtWidgets.QDialog):
    def __init__(
        self, settings: models.Setup, target: models.Target, parent: QtWidgets.QWidget
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle('Add Sound')
        form = QtWidgets.QFormLayout(self)
        self.name = QtWidgets.QLineEdit()
        form.addRow('Sound name', self.name)
        self.instrument = QtWidgets.QComboBox()
        for name in settings.instruments:
            self.instrument.addItem(name, name)
        self.instrument.addItem('New Instrument…', '')
        form.addRow('Instrument', self.instrument)
        self.instrument_name = QtWidgets.QLineEdit()
        form.addRow('Instrument name', self.instrument_name)
        self.midi_output = QtWidgets.QComboBox()
        for endpoint in target.midi_endpoints:
            if endpoint.output:
                self.midi_output.addItem(endpoint.label, endpoint.name)
        self.midi_output.setCurrentIndex(
            max(0, self.midi_output.findData(target.default_midi_output))
        )
        form.addRow('MIDI output', self.midi_output)
        self.channel = QtWidgets.QSpinBox()
        self.channel.setRange(1, 16)
        form.addRow('MIDI channel', self.channel)
        self.program = QtWidgets.QSpinBox()
        self.program.setRange(1, 128)
        form.addRow('Program number', self.program)
        self.bank = QtWidgets.QSpinBox()
        self.bank.setRange(-1, 16383)
        self.bank.setSpecialValueText('Current Bank')
        self.bank.setValue(-1)
        form.addRow('Bank', self.bank)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok
            | QtWidgets.QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

        def show_instrument_fields() -> None:
            new = not self.instrument.currentData()
            form.setRowVisible(self.instrument_name, new)
            form.setRowVisible(self.channel, new)
            form.setRowVisible(self.midi_output, new)

        self.instrument.currentIndexChanged.connect(show_instrument_fields)
        show_instrument_fields()

    def sound(self) -> tuple[str, models.ProgramChange, models.Instrument | None]:
        for field in (self.channel, self.program, self.bank):
            field.interpretText()
        existing = str(self.instrument.currentData())
        alias = existing or self.instrument_name.text().strip()
        instrument = (
            None
            if existing
            else models.Instrument(
                instrument=alias,
                output=str(self.midi_output.currentData()),
                channel=self.channel.value(),
            )
        )
        bank = self.bank.value()
        patch = models.ProgramChange(
            type='program-change',
            instrument=alias,
            program=self.program.value(),
            bank=bank if bank >= 0 else None,
        )
        return self.name.text().strip(), patch, instrument

    def draft(self) -> SoundDraft:
        focus = self.focusWidget()
        return SoundDraft(
            name=self.name.text(),
            instrument=str(self.instrument.currentData()),
            instrument_name=self.instrument_name.text(),
            output=str(self.midi_output.currentData()),
            channel=self.channel.cleanText(),
            program=self.program.cleanText(),
            bank=self.bank.text(),
            focus=next(
                (
                    n
                    for n, field in self.fields.items()
                    if focus is not None
                    and (field is focus or field.isAncestorOf(focus))
                ),
                '',
            ),
        )

    def restore(self, draft: SoundDraft) -> None:
        self.name.setText(draft.name)
        if (index := self.instrument.findData(draft.instrument)) >= 0:
            self.instrument.setCurrentIndex(index)
        self.instrument_name.setText(draft.instrument_name)
        if (index := self.midi_output.findData(draft.output)) >= 0:
            self.midi_output.setCurrentIndex(index)
        self.channel.lineEdit().setText(draft.channel)
        self.program.lineEdit().setText(draft.program)
        self.bank.lineEdit().setText(draft.bank)
        if draft.focus in self.fields:
            self.fields[draft.focus].setFocus()

    @property
    def fields(self) -> dict[str, QtWidgets.QWidget]:
        return {
            'name': self.name,
            'instrument': self.instrument,
            'instrument_name': self.instrument_name,
            'output': self.midi_output,
            'channel': self.channel,
            'program': self.program,
            'bank': self.bank,
        }
