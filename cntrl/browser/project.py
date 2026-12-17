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
from .setup_sync_sources import assign, lookup
from .setup_sync_store import Value, atomic_output, replace, write_record

PROJECT_FILE = 'cntrl-project.toml'


class ProjectError(ValueError):
    """The project could not be opened or saved."""


class FileChanges(ProjectError):
    def __init__(self, values: dict[str, Value]) -> None:
        super().__init__('Source files and saved edits changed the same settings.')
        self.values = values


class Setup(BaseModel, frozen=True):
    name: str
    sources: list[Path] = Field(min_length=1)
    changes: dict[str, JsonValue] = Field(default_factory=dict)
    removed: list[str] = Field(default_factory=list)
    base_values: dict[str, Value] = Field(default_factory=dict)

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


def set_scroll_duration(
    folder: Path, key: str, duration: str, *, target: models.Target | None = None
) -> Project:
    scrolling = models.Scrolling.model_validate({'horizontal_duration': duration})
    return save_changes(
        folder,
        key,
        {'scrolling.horizontal_duration': scrolling.horizontal_duration},
        target=target,
    )


def set_switch(
    folder: Path,
    key: str,
    button: str,
    first: str,
    second: str = '',
    *,
    additional: list[str] | None = None,
    control: models.ControlChange | None = None,
    target: models.Target | None = None,
) -> Project:
    value = load(folder)
    if key not in value.setups:
        raise ProjectError('The setup is no longer in the project.')
    setup = value.setups[key]
    settings = current_settings(folder, value.model_copy(update={'current': key}))
    states = [first, *([second] if second else []), *(additional or [])]
    if control is None and any(s not in settings.patches for s in states):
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
    if control is not None:
        assignment['on'] = control.model_dump(mode='json', exclude_unset=True)
    elif len(states) > 1:
        steps: list[JsonValue] = [*states]
        assignment.update(mode='cycle', steps=steps)
    else:
        assignment['on'] = first
    models.SwitchAssignment.model_validate(assignment)
    return save_changes(
        folder,
        key,
        setup.changes | {f'switches.{name}': assignment},
        previous=setup,
        target=target,
    )


def set_expression(
    folder: Path,
    key: str,
    jack: str,
    instrument: str,
    controller: str,
    *,
    target: models.Target,
) -> Project:
    value = load(folder)
    setup = value.setups[key]
    settings = current_settings(folder, value.model_copy(update={'current': key}))
    if settings.trs_ports.get(jack, 'expression') != 'expression':
        raise ProjectError(f'{jack} already has another role.')
    assignments = settings.page_settings.expression
    fields = (
        assignments[jack].model_dump(mode='json', exclude={'output', 'channel'})
        if jack in assignments
        else {}
    )
    updated = models.ExpressionAssignment.model_validate(
        fields | {'instrument': instrument, 'controller': controller}
    )
    assignments = assignments | {jack: updated}
    return save_changes(
        folder,
        key,
        setup.changes
        | {
            f'trs_ports.{jack}': 'expression',
            'page_settings.expression': {
                name: action.model_dump(mode='json', exclude_none=True)
                for name, action in assignments.items()
            },
        },
        previous=setup,
        target=target,
    )


def add_sound(
    folder: Path,
    key: str,
    name: str,
    patch: models.ProgramChange,
    instrument: models.Instrument | None = None,
    *,
    target: models.Target | None = None,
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
    return save_changes(
        folder, key, setup.changes | changes, previous=setup, target=target
    )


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
    removed: list[str] | None = None,
    target: models.Target | None = None,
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
        clear = (
            [f for f in setup.removed if f not in changes]
            if removed is None
            else removed
        )
        project = with_changes(folder, project, key, changes, removed=clear)
        selected = project.model_copy(update={'current': key})
        current_settings(folder, selected)
        if target is not None:
            validate_preview(folder, selected, target)
        write_record(folder / PROJECT_FILE, project.model_dump(mode='json'))
        return project


def validate_preview(folder: Path, value: Project, target: models.Target) -> None:
    from .setup_compiler import compile_inputs

    path = (folder / '.cntrl' / 'preview-target.toml').resolve()
    sources, overrides = source_inputs(folder, value, path)
    overrides[path] = tomlkit.dumps(
        target.model_dump(mode='json', exclude_none=True)
    ).encode()
    compile_inputs(sources, overrides=overrides)


def with_changes(
    folder: Path,
    value: Project,
    key: str,
    changes: dict[str, JsonValue],
    *,
    removed: list[str],
) -> Project:
    setup = value.setups[key]
    original = base_values(
        folder, value.model_copy(update={'current': key}), list(changes) + removed
    )
    expected = {
        field: setup.base_values.get(field, actual)
        for field, actual in original.items()
    }
    changed = setup.model_copy(
        update={'changes': changes, 'removed': removed, 'base_values': expected}
    )
    return value.model_copy(update={'setups': value.setups | {key: changed}})


def resolve_file_changes(
    folder: Path, key: str, reviewed: dict[str, Value], use_file: set[str]
) -> Project:
    with writer_lock(folder / '.cntrl', operation='review source files'):
        value = load(folder)
        if key not in value.setups:
            raise ProjectError('The setup is no longer in the project.')
        setup = value.setups[key]
        selected = value.model_copy(update={'current': key})
        if base_values(folder, selected, list(reviewed)) != reviewed:
            raise ProjectError(
                'The source files changed again. Review the current values.'
            )
        changes = {
            field: data
            for field, data in setup.changes.items()
            if field not in use_file
        }
        removed = [field for field in setup.removed if field not in use_file]
        expected = {
            field: snapshot
            for field, snapshot in (setup.base_values | reviewed).items()
            if field in changes or field in removed
        }
        updated = setup.model_copy(
            update={'changes': changes, 'removed': removed, 'base_values': expected}
        )
        changed = value.model_copy(update={'setups': value.setups | {key: updated}})
        current_settings(folder, changed.model_copy(update={'current': key}))
        write_record(folder / PROJECT_FILE, changed.model_dump(mode='json'))
        return changed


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
        if not setup.changes and not setup.removed:
            raise ProjectError('This setup has no changes to move to a source file.')
        current_settings(folder, project.model_copy(update={'current': key}))
        updated = setup.model_copy(
            update={
                'sources': [*setup.sources, relative],
                'changes': {},
                'removed': [],
                'base_values': {},
            }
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


def source_consumers(folder: Path, path: Path) -> list[str]:
    path = path.resolve()
    value = load(folder)
    names = []
    for key, setup in value.setups.items():
        trace = data_files.Trace()
        current_settings(
            folder,
            value.model_copy(update={'current': key}),
            trace=trace,
            check_files=False,
        )
        if path in trace.files:
            names.append(setup.name)
    return names


def promote_into_source(folder: Path, key: str, destination: Path) -> Path:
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
        if not setup.changes and not setup.removed:
            raise ProjectError('This setup has no changes to move to a source file.')
        if destination not in {(folder / p).resolve() for p in setup.sources}:
            raise ProjectError('Choose an existing source file in the selected setup.')
        before = destination.read_bytes()
        document = tomlkit.parse(before.decode())
        overlay = 'setup_changes' in document
        for field in [*setup.changes, *setup.removed]:
            parts = field.split('.', 1)
            table = 'setup_changes' if len(parts) == 2 else 'setup_root_values'
            path: list[str | int] = [table, *parts] if overlay else [*parts]
            assign(document, path, change_value(setup, field))
        after = tomlkit.dumps(document).encode()
        changed = project.model_copy(
            update={
                'setups': project.setups
                | {
                    key: setup.model_copy(
                        update={'changes': {}, 'removed': [], 'base_values': {}}
                    )
                }
            }
        )
        selected = changed.model_copy(update={'current': key})
        if current_settings(
            folder, selected, files={destination: after}
        ) != current_settings(folder, project.model_copy(update={'current': key})):
            raise ProjectError(
                'This file cannot hold the changes without changing the setup.'
            )
        if destination.read_bytes() != before:
            raise ProjectError('The source file changed. Review it and try again.')
        replace(destination, after)
        try:
            write_record(folder / PROJECT_FILE, changed.model_dump(mode='json'))
        except (OSError, ValueError):
            replace(destination, before)
            raise
    return relative


def source_inputs(
    folder: Path, project: Project, target: Path
) -> tuple[data_files.Sources, dict[Path, bytes]]:
    setup = project.setups[project.current]
    paths = [(folder / p).resolve() for p in setup.sources]
    overrides: dict[Path, bytes] = {}
    if setup.changes or setup.removed:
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
    root: dict[str, JsonValue] = {}
    for field, value in setup.changes.items():
        table, separator, name = field.partition('.')
        if not table or (separator and not name):
            raise ProjectError(f'Invalid setup change path {field!r}.')
        if separator:
            tables.setdefault(table, {})[name] = value
        else:
            root[table] = value
    result: dict[str, object] = {'setup_changes': tables}
    if root:
        result['setup_root_values'] = root
    if setup.removed:
        result['setup_removed'] = setup.removed
    return tomlkit.dumps(result).encode()


def change_value(setup: Setup, field: str) -> Value:
    return (
        Value(present=True, value=setup.changes[field])
        if field in setup.changes
        else Value()
    )


def current_settings(
    folder: Path,
    project: Project,
    *,
    trace: data_files.Trace | None = None,
    files: dict[Path, bytes] | None = None,
    check_files: bool = True,
) -> models.Setup:
    if check_files:
        expected = project.setups[project.current].base_values
        if expected:
            original = base_values(folder, project, list(expected), files=files)
            conflicts = {
                field: v for field, v in original.items() if v != expected[field]
            }
            if conflicts:
                raise FileChanges(conflicts)
    sources, overrides = source_inputs(folder, project, folder / PROJECT_FILE)
    errors: list[str] = []
    document = global_config.load_setup(
        data_files.expressions(sources.document)[0],
        sources.avoid_confict,
        errors,
        overrides=(files or {}) | overrides,
        trace=trace,
    )
    if errors:
        raise ProjectError('\n'.join(errors))
    return models.Setup.model_validate(document)


def base_values(
    folder: Path,
    value: Project,
    fields: list[str],
    *,
    files: dict[Path, bytes] | None = None,
) -> dict[str, Value]:
    if not fields:
        return {}
    key = value.current
    setup = value.setups[key].model_copy(
        update={'changes': {}, 'removed': [], 'base_values': {}}
    )
    base = value.model_copy(update={'setups': value.setups | {key: setup}})
    settings = current_settings(folder, base, check_files=False, files=files)
    document = settings.model_dump(mode='json', exclude_unset=True)
    result: dict[str, Value] = {}
    for field in fields:
        path: list[str | int] = [*field.split('.', 1)]
        result[field] = lookup(document, path)
    return result


STARTER = {
    'instruments': {'keys': {'output': 'din', 'channel': 1}},
    'patches': {
        'Piano': {'instrument': 'keys', 'program': 1},
        'Flute': {'instrument': 'keys', 'program': 2},
    },
    'patch_lists': {'Live': ['Piano', 'Flute']},
}
