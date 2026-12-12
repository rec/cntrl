"""Deterministic TOML input scenarios using the interactive session protocol."""

from __future__ import annotations

import tomllib
from itertools import pairwise
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Literal, Self, TextIO

import tomlkit
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from reccy.configuration import units
from tomlkit.exceptions import ParseError

from .errors import EmulatorError, emulator_files

if TYPE_CHECKING:
    from .backend import Session


def validate_name_key(key: int) -> None:
    if key not in (8, 10, 27) and not 32 <= key <= 126:
        raise EmulatorError('name input requires printable ASCII or an editing key')


class Event(BaseModel, frozen=True):
    at: Annotated[
        float, Field(ge=0, allow_inf_nan=False), units.unit_validator('second')
    ]
    kind: Literal[
        'button',
        'key',
        'keyboard_connection',
        'midi',
        'block',
        'connection',
        'expression',
        'auxiliary',
        'text',
        'cleanup',
    ]
    target: str = ''
    value: int = 0
    data: list[Annotated[int, Field(ge=0, le=255)]] = Field(default_factory=list)
    text: str = ''

    @model_validator(mode='after')
    def valid_input(self) -> Self:
        if self.kind == 'key':
            validate_name_key(self.value)
        if self.kind in (
            'button',
            'block',
            'connection',
            'keyboard_connection',
            'text',
        ) and self.value not in (0, 1):
            raise EmulatorError(f'{self.kind} event value must be 0 or 1')
        if self.kind in ('button', 'midi', 'block', 'connection') and not self.target:
            raise EmulatorError(f'{self.kind} event requires a target')
        if self.kind == 'midi' and not self.data:
            raise EmulatorError('MIDI event requires message bytes')
        if self.kind == 'expression':
            if self.target not in ('0', '1', '2', '3') or not 0 <= self.value <= 1023:
                raise EmulatorError(
                    'expression requires a port 0..3 and raw value 0..1023'
                )
        if self.kind == 'auxiliary':
            if self.target not in ('0', '1', '2', '3') or not 0 <= self.value <= 3:
                raise EmulatorError(
                    'auxiliary requires a port 0..3 and contact mask 0..3'
                )
        if self.kind == 'text' and not self.text.isascii():
            raise EmulatorError('text message must contain ASCII characters')
        return self

    model_config = ConfigDict(extra='forbid')


def write_event(stream: TextIO, **fields: str | float | int | list[int]) -> None:
    """Stream one flat TOML event with finite numbers and byte arrays."""
    stream.write('\n[[events]]\n')
    for key, value in fields.items():
        literal = (
            tomlkit.string(value).as_string() if isinstance(value, str) else str(value)
        )
        stream.write(f'{key} = {literal}\n')


class Scenario(BaseModel, frozen=True):
    seed: int = Field(default=1, ge=0, le=0xFFFFFFFF)
    until: Annotated[
        float, Field(ge=0, allow_inf_nan=False), units.unit_validator('second')
    ]
    events: list[Event] = Field(default_factory=list)

    @model_validator(mode='after')
    def chronological(self) -> Self:
        if (self.events and self.events[-1].at > self.until) or any(
            a.at > b.at for a, b in pairwise(self.events)
        ):
            raise EmulatorError(
                'scenario events must be chronological and end by until'
            )
        return self

    @classmethod
    def load(cls, path: Path) -> Scenario:
        try:
            with emulator_files():
                text = path.read_text()
            try:
                document = tomllib.loads(text)
            except tomllib.TOMLDecodeError:
                # Python 3.13's reader lacks TOML 1.1 authoring syntax.
                document = tomlkit.loads(text).unwrap()
            return cls.model_validate(document)
        except (UnicodeDecodeError, ParseError, ValidationError) as error:
            raise EmulatorError(f'{path}: {error}') from error

    def run(self, session: Session) -> None:
        for event in self.events:
            if event.kind == 'button' and event.target not in session.target.buttons:
                raise EmulatorError(f'unknown button: {event.target}')
            if event.kind in ('midi', 'block', 'connection') and not any(
                e.name == event.target
                and (
                    True
                    if event.kind == 'connection'
                    else e.input
                    if event.kind == 'midi'
                    else e.output
                )
                for e in session.target.midi_endpoints
            ):
                raise EmulatorError(
                    f'unknown MIDI endpoint for {event.kind}: {event.target}'
                )
        session.seed(self.seed)
        for event in self.events:
            session.advance(round(event.at * 1000000), replay=True)
            if event.kind == 'button':
                session.button(event.target, bool(event.value))
            elif event.kind == 'key':
                session.key(event.value)
            elif event.kind == 'keyboard_connection':
                session.external_keyboard(bool(event.value))
            elif event.kind == 'midi':
                session.midi(event.target, bytes(event.data))
            elif event.kind == 'block':
                session.block(event.target, bool(event.value))
            elif event.kind == 'connection':
                session.connection(event.target, bool(event.value))
            elif event.kind == 'expression':
                session.expression(int(event.target), event.value)
            elif event.kind == 'auxiliary':
                session.auxiliary(int(event.target), event.value)
            elif event.kind == 'cleanup':
                session.cleanup()
            else:
                session.text(event.text, bool(event.value))
        session.advance(round(self.until * 1000000), replay=True)

    model_config = ConfigDict(extra='forbid')
