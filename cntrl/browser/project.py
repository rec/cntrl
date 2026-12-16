"""Load and edit the project shared by the desktop and command line."""

import re
from pathlib import Path
from typing import Self
from uuid import uuid4

import tomlkit
from pydantic import BaseModel, ConfigDict, Field, field_serializer, model_validator
from tomlkit.exceptions import ParseError

from ..file_lock import writer_lock
from . import data_files, global_config, models
from .setup_sync_store import atomic_output, write_record

PROJECT_FILE = 'cntrl-project.toml'


class ProjectError(ValueError):
    """The project could not be opened or saved."""


class Setup(BaseModel, frozen=True):
    name: str
    sources: list[Path] = Field(min_length=1)
    changes: dict[str, bool | str | int | float] = Field(default_factory=dict)

    @field_serializer('sources', when_used='json')
    def portable_paths(self, paths: list[Path]) -> list[str]:
        return [p.as_posix() for p in paths]

    model_config = ConfigDict(extra='forbid')


class Project(BaseModel, frozen=True):
    name: str
    controller: str
    current: str
    setups: dict[str, Setup]

    @model_validator(mode='after')
    def valid_selection(self) -> Self:
        if self.current not in self.setups:
            raise ProjectError('The selected setup is missing from the project.')
        if any(not re.fullmatch(r'[0-9a-f]{32}', key) for key in self.setups):
            raise ProjectError('The project contains an invalid setup identifier.')
        names = [
            data_files.validate_name(s.name).casefold() for s in self.setups.values()
        ]
        if len(set(names)) != len(names):
            raise ProjectError('Setup names must be distinct.')
        return self

    model_config = ConfigDict(extra='forbid')


def load(folder: Path) -> Project:
    path = folder / PROJECT_FILE
    try:
        return Project.model_validate(tomlkit.parse(path.read_text()))
    except (OSError, UnicodeError, ParseError) as error:
        raise ProjectError(f'{path}: {error}') from error


def create(
    folder: Path, name: str, controller: str, *, sources: list[Path] | None = None
) -> Project:
    folder.mkdir(parents=True, exist_ok=True)
    with writer_lock(folder / '.cntrl', operation='create project'):
        destination = folder / PROJECT_FILE
        if destination.exists():
            raise ProjectError(f'{folder} already contains a CNTRL project.')
        key = uuid4().hex
        starter = Path('setup/default.toml')
        project = Project(
            name=name,
            controller=controller,
            current=key,
            setups={key: Setup(name='default', sources=sources or [starter])},
        )
        if not sources:
            path = folder / starter
            path.parent.mkdir(parents=True, exist_ok=True)
            with atomic_output(path, exclusive=True) as temporary:
                temporary.write_text(tomlkit.dumps(STARTER))
        with atomic_output(destination, exclusive=True) as temporary:
            temporary.write_text(tomlkit.dumps(project.model_dump(mode='json')))
    return project


def select(folder: Path, key: str) -> Project:
    with writer_lock(folder / '.cntrl', operation='select setup'):
        project = load(folder)
        if key not in project.setups:
            raise ProjectError('The setup is no longer in the project.')
        changed = project.model_copy(update={'current': key})
        write_record(folder / PROJECT_FILE, changed.model_dump(mode='json'))
        return changed


def add_setup(folder: Path, name: str, *, copy_current: bool = False) -> Project:
    data_files.validate_name(name)
    with writer_lock(folder / '.cntrl', operation='add setup'):
        project = load(folder)
        if any(s.name.casefold() == name.casefold() for s in project.setups.values()):
            raise ProjectError(f'A setup named {name} already exists.')
        key = uuid4().hex
        if copy_current:
            setup = project.setups[project.current].model_copy(update={'name': name})
        else:
            starter = Path('setup') / f'{name}.toml'
            path = folder / starter
            path.parent.mkdir(parents=True, exist_ok=True)
            with atomic_output(path, exclusive=True) as temporary:
                temporary.write_text(tomlkit.dumps(STARTER))
            setup = Setup(name=name, sources=[starter])
        project = project.model_copy(
            update={'current': key, 'setups': project.setups | {key: setup}}
        )
        write_record(folder / PROJECT_FILE, project.model_dump(mode='json'))
        return project


def set_scroll_duration(folder: Path, key: str, duration: str) -> Project:
    scrolling = models.Scrolling.model_validate({'horizontal_duration': duration})
    with writer_lock(folder / '.cntrl', operation='save setup change'):
        project = load(folder)
        if key not in project.setups:
            raise ProjectError('The setup is no longer in the project.')
        setup = project.setups[key]
        changed = setup.model_copy(
            update={
                'changes': setup.changes
                | {'scrolling.horizontal_duration': scrolling.horizontal_duration}
            }
        )
        project = project.model_copy(update={'setups': project.setups | {key: changed}})
        write_record(folder / PROJECT_FILE, project.model_dump(mode='json'))
        return project


def source_inputs(
    folder: Path, project: Project, target: Path
) -> tuple[data_files.Sources, dict[Path, bytes]]:
    setup = project.setups[project.current]
    paths = [(folder / p).resolve() for p in setup.sources]
    overrides: dict[Path, bytes] = {}
    if setup.changes:
        overlay: dict[str, dict[str, object]] = {}
        for field, value in setup.changes.items():
            table, field_name = field.split('.', 1)
            overlay.setdefault(table, {})[field_name] = value
        edit_source = (folder / '.cntrl' / project.current / 'changes.toml').resolve()
        overrides[edit_source] = tomlkit.dumps(overlay).encode()
        paths.append(edit_source)
    name = setup.name.replace('=', '==')
    document = [f'{name}={str(paths[0]).replace("=", "==")}']
    for path in paths[1:]:
        document.extend(['+', str(path).replace('=', '==')])
    return data_files.Sources(document=document, target=[str(target)]), overrides


def current_settings(folder: Path, project: Project) -> models.Setup:
    sources, overrides = source_inputs(folder, project, folder / PROJECT_FILE)
    errors: list[str] = []
    document = global_config.load_setup(
        data_files.expressions(sources.document)[0],
        sources.avoid_confict,
        errors,
        overrides=overrides,
    )
    if errors:
        raise ProjectError('\n'.join(errors))
    return models.Setup.model_validate(document)


STARTER = {
    'instruments': {'keys': {'output': 'din', 'channel': 1}},
    'patches': {
        'Piano': {'instrument': 'keys', 'program': 1},
        'Flute': {'instrument': 'keys', 'program': 2},
    },
    'patch_lists': {'Live': ['Piano', 'Flute']},
}
