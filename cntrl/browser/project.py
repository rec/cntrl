"""Load and edit the project shared by the desktop and command line."""

import re
from pathlib import Path
from typing import Self
from uuid import uuid4

import tomlkit
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    field_serializer,
    model_validator,
)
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
    changes: dict[str, JsonValue] = Field(default_factory=dict)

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


def add_setup(
    folder: Path,
    name: str,
    *,
    copy_current: bool = False,
    sources: list[Path] | None = None,
) -> Project:
    data_files.validate_name(name)
    if copy_current and sources:
        raise ProjectError('Choose an existing setup or setup files to start from.')
    with writer_lock(folder / '.cntrl', operation='add setup'):
        project = load(folder)
        if any(s.name.casefold() == name.casefold() for s in project.setups.values()):
            raise ProjectError(f'A setup named {name} already exists.')
        key = uuid4().hex
        if copy_current:
            setup = project.setups[project.current].model_copy(update={'name': name})
        elif sources:
            setup = Setup(name=name, sources=sources)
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
    return save_changes(
        folder, key, {'scrolling.horizontal_duration': scrolling.horizontal_duration}
    )


def set_switch(
    folder: Path, key: str, button: str, first: str, second: str = ''
) -> Project:
    value = load(folder)
    if key not in value.setups:
        raise ProjectError('The setup is no longer in the project.')
    setup = value.setups[key]
    settings = current_settings(folder, value.model_copy(update={'current': key}))
    if first not in settings.patches or (second and second not in settings.patches):
        raise ProjectError('Choose a sound that belongs to this setup.')
    name, previous = find_switch(settings, button)
    assignment: dict[str, JsonValue] = {
        'button': str(previous.get('button', button)),
        **{
            field: value
            for field in ('name', 'display_name', 'switch_label', 'style')
            if isinstance((value := previous.get(field)), (str, dict))
        },
    }
    if second:
        assignment.update(mode='cycle', steps=[first, second])
    else:
        assignment['on'] = first
    models.SwitchAssignment.model_validate(assignment)
    return save_changes(
        folder, key, setup.changes | {f'switches.{name}': assignment}, previous=setup
    )


def add_sound(
    folder: Path,
    key: str,
    name: str,
    patch: models.ProgramChange,
    instrument: models.Instrument | None = None,
) -> Project:
    value = load(folder)
    if key not in value.setups:
        raise ProjectError('The setup is no longer in the project.')
    setup = value.setups[key]
    settings = current_settings(folder, value.model_copy(update={'current': key}))
    if not name or len(name.encode()) > 63:
        raise ProjectError('Enter a sound name of 1 to 63 bytes.')
    if any(n.casefold() == name.casefold() for n in settings.patches):
        raise ProjectError(f'A sound named {name} already exists.')
    if not patch.instrument:
        raise ProjectError('Choose an instrument for this sound.')
    changes: dict[str, JsonValue] = {
        f'patches.{name}': patch.model_dump(mode='json', exclude_none=True)
    }
    if instrument is not None:
        if any(
            n.casefold() == patch.instrument.casefold() for n in settings.instruments
        ):
            raise ProjectError(
                f'An instrument named {patch.instrument} already exists.'
            )
        changes[f'instruments.{patch.instrument}'] = instrument.model_dump(
            mode='json', exclude_defaults=True
        )
    elif patch.instrument not in settings.instruments:
        raise ProjectError('Choose an instrument that belongs to this setup.')
    return save_changes(folder, key, setup.changes | changes, previous=setup)


def find_switch(settings: models.Setup, button: str) -> tuple[str, dict[str, object]]:
    for name, value in settings.switches.items():
        if (
            isinstance(value, dict)
            and isinstance(assigned := value.get('button'), str)
            and assigned.casefold() == button.casefold()
        ):
            return name, value
    names = settings.switches.keys()
    name = f'Switch {button.upper()}'
    while name in names:
        name += '_'
    return name, {}


def save_changes(
    folder: Path,
    key: str,
    fields: dict[str, JsonValue],
    *,
    previous: Setup | None = None,
) -> Project:
    with writer_lock(folder / '.cntrl', operation='save setup change'):
        project = load(folder)
        if key not in project.setups:
            raise ProjectError('The setup is no longer in the project.')
        setup = project.setups[key]
        if previous is not None and setup != previous:
            raise ProjectError(
                'The setup changed. Review the current setup and try again.'
            )
        changes = setup.changes | fields if previous is None else fields
        changed = setup.model_copy(update={'changes': changes})
        project = project.model_copy(update={'setups': project.setups | {key: changed}})
        current_settings(folder, project.model_copy(update={'current': key}))
        write_record(folder / PROJECT_FILE, project.model_dump(mode='json'))
        return project


def promote_changes(folder: Path, key: str, destination: Path) -> Path:
    if destination.suffix.lower() != '.toml':
        raise ProjectError('Choose a new .toml file for your setup changes.')
    folder = folder.resolve()
    destination = destination.resolve()
    try:
        relative = destination.relative_to(folder)
    except ValueError as error:
        raise ProjectError('Choose a file inside the project folder.') from error
    with writer_lock(folder / '.cntrl', operation='save changes to files'):
        project = load(folder)
        if key not in project.setups:
            raise ProjectError('The setup is no longer in the project.')
        setup = project.setups[key]
        if not setup.changes:
            raise ProjectError('This setup has no changes to move to a source file.')
        updated = setup.model_copy(
            update={'sources': [*setup.sources, relative], 'changes': {}}
        )
        changed = project.model_copy(update={'setups': project.setups | {key: updated}})
        destination.parent.mkdir(parents=True, exist_ok=True)
        with atomic_output(destination, exclusive=True) as temporary:
            temporary.write_bytes(change_document(setup))
        try:
            current_settings(folder, changed.model_copy(update={'current': key}))
            write_record(folder / PROJECT_FILE, changed.model_dump(mode='json'))
        except (OSError, ValueError, ParseError):
            destination.unlink()
            raise
    return relative


def source_inputs(
    folder: Path, project: Project, target: Path
) -> tuple[data_files.Sources, dict[Path, bytes]]:
    setup = project.setups[project.current]
    paths = [(folder / p).resolve() for p in setup.sources]
    overrides: dict[Path, bytes] = {}
    if setup.changes:
        edit_source = (folder / '.cntrl' / project.current / 'changes.toml').resolve()
        overrides[edit_source] = change_document(setup)
        paths.append(edit_source)
    document = global_config.expression_arguments(
        data_files.DataFile(name=setup.name, paths=paths)
    )
    return (
        data_files.Sources(document=document, target=[str(target).replace('=', '==')]),
        overrides,
    )


def change_document(setup: Setup) -> bytes:
    tables: dict[str, dict[str, JsonValue]] = {}
    for field, value in setup.changes.items():
        table, separator, name = field.partition('.')
        if not separator or not table or not name:
            raise ProjectError(f'Invalid setup change path {field!r}.')
        tables.setdefault(table, {})[name] = value
    return tomlkit.dumps({'setup_changes': tables}).encode()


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
