"""The saved pedal state of a project. Config paths are relative to the project."""

from enum import StrEnum, auto
from pathlib import Path
from typing import Self

import tomlkit
from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator
from tomlkit.exceptions import ParseError

from . import data_files
from .setup_sync_sources import assign
from .setup_sync_store import Value, digest, replace, write_record


class ProjectError(ValueError):
    """The project could not be opened or saved."""


class Section(StrEnum):
    setup = auto()
    song = auto()
    instr = auto()
    device = auto()


class Layer(BaseModel, frozen=True):
    configs: list[Path] = Field(default_factory=list)
    edits: dict[str, JsonValue] = Field(default_factory=dict)
    removed: list[str] = Field(default_factory=list)
    # Detect overlapping edits without saving the original values.
    fingerprints: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode='after')
    def valid_fields(self) -> Self:
        if set(self.removed) & self.edits.keys():
            raise ProjectError('A setting cannot be both edited and removed.')
        if len(set(self.configs)) != len(self.configs):
            raise ProjectError('A config file is listed twice.')
        return self

    def apply(self, document: dict[str, object]) -> None:
        for field in [*self.edits, *self.removed]:
            parts: list[str | int] = [*field.split('.', 1)]
            assign(document, parts, self.value(field))

    def value(self, field: str) -> Value:
        return (
            Value(present=True, value=self.edits[field])
            if field in self.edits
            else Value()
        )

    def edit(self, fields: dict[str, JsonValue], removed: list[str]) -> Self:
        # A table replacement supersedes earlier edits to its individual keys.
        replaced = {k for k in [*fields, *removed] if '.' not in k}
        keep = {
            k
            for k in [*self.edits, *self.removed]
            if '.' not in k or k.partition('.')[0] not in replaced
        }
        return self.model_copy(
            update={
                'edits': {
                    k: v
                    for k, v in self.edits.items()
                    if k in keep and k not in removed
                }
                | fields,
                'removed': sorted(
                    ((keep.intersection(self.removed)) | set(removed)) - fields.keys()
                ),
            }
        )

    model_config = ConfigDict(extra='forbid')


class InstrumentLayer(Layer, frozen=True):
    controller_edits: dict[str, dict[str, JsonValue]] = Field(default_factory=dict)

    def apply(self, document: dict[str, object]) -> None:
        super().apply(document)
        for instrument, controllers in self.controller_edits.items():
            for name, value in controllers.items():
                assign(
                    document,
                    [instrument, 'controllers', name],
                    Value(present=True, value=value),
                )

    def edit(self, fields: dict[str, JsonValue], removed: list[str]) -> Self:
        replaced = fields.keys() | set(removed)
        controllers = {
            instrument: dict(edits)
            for instrument, edits in self.controller_edits.items()
            if not replaced.intersection((instrument, f'{instrument}.controllers'))
        }
        ordinary = {}
        for field, value in fields.items():
            instrument, _, path = field.partition('.')
            if path.startswith('controllers.'):
                name = path.removeprefix('controllers.')
                controllers.setdefault(instrument, {})[name] = value
            else:
                ordinary[field] = value
        return (
            super()
            .edit(ordinary, removed)
            .model_copy(update={'controller_edits': controllers})
        )


class State(BaseModel, frozen=True):
    current: str = ''
    setup: dict[str, Layer] = Field(default_factory=dict)
    song: Layer = Field(default_factory=Layer)
    instr: InstrumentLayer = Field(default_factory=InstrumentLayer)
    device: Layer = Field(default_factory=Layer)

    @model_validator(mode='after')
    def valid_selection(self) -> Self:
        if (self.setup or self.current) and self.current not in self.setup:
            raise ProjectError('The selected setup is missing from the State.')
        if len({data_files.validate_name(k).casefold() for k in self.setup}) != len(
            self.setup
        ):
            raise ProjectError('Setup names must be distinct.')
        return self

    def encode(self, folder: Path) -> bytes:
        document = self.model_dump(
            mode='json', include=set(State.model_fields), exclude_defaults=True
        )
        for layer in [
            *document.get('setup', {}).values(),
            *(document[k] for k in ('song', 'instr', 'device') if k in document),
        ]:
            if 'configs' in layer:
                layer['configs'] = [Path(p).as_posix() for p in layer['configs']]
        snapshots = {}
        for name, layer in document.get('setup', {}).items():
            if hashes := layer.pop('fingerprints', None):
                snapshots[name] = hashes
        data = tomlkit.dumps(document).encode()
        if snapshots:
            cache = snapshot_file(folder, data)
            cache.parent.mkdir(parents=True, exist_ok=True)
            write_record(cache, snapshots)
        return data

    def save(self, folder: Path) -> None:
        replace(state_file(folder), self.encode(folder))

    model_config = ConfigDict(extra='forbid')


def state_file(folder: Path) -> Path:
    pointer = folder / 'state/file.txt'
    try:
        name = pointer.read_text().strip()
    except FileNotFoundError:
        return folder / 'state/state.toml'
    if not name or len(name.splitlines()) != 1:
        raise ProjectError(f'{pointer}: expected one State file path.')
    return (folder / Path(name).expanduser()).resolve()


def snapshot_file(folder: Path, data: bytes) -> Path:
    return folder / '.cntrl' / 'state' / f'{digest(data)}.toml'


def read(folder: Path, path: Path | None = None) -> State:
    if path is None:
        path = state_file(folder)
    try:
        data = path.read_bytes()
        document = tomlkit.parse(data.decode()).unwrap()
        cache = snapshot_file(folder, data)
        if cache.is_file():
            for name, hashes in tomlkit.parse(cache.read_text()).unwrap().items():
                document['setup'][name]['fingerprints'] = hashes
        return State.model_validate(document)
    except (OSError, ValueError, ParseError) as error:
        raise ProjectError(f'{path}: {error}') from error


def fingerprint(value: Value) -> str:
    return digest(value.model_dump_json().encode())
