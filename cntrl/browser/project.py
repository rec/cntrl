"""Load and edit the project shared by the desktop and command line."""

from pathlib import Path
from typing import cast

import tomlkit
from pydantic import BaseModel, ConfigDict, JsonValue
from tomlkit.exceptions import ParseError

from ..file_lock import writer_lock
from . import data_files, device_globals, global_config, models, state
from .compiler_inputs import instrument_from_source
from .setup_sync_sources import assign, lookup
from .setup_sync_store import Value, atomic_output, replace
from .state import Layer, ProjectError, Section, State, fingerprint, state_file

PROJECT_FILE = 'cntrl-project.toml'


class FileChanges(ProjectError):
    def __init__(self, values: dict[str, Value]) -> None:
        super().__init__('Source files and saved edits changed the same settings.')
        self.values = values


class Metadata(BaseModel, frozen=True):
    name: str
    controller: str
    model_config = ConfigDict(extra='forbid')


class Project(State, Metadata, frozen=True):
    def selected(self) -> Layer:
        if not self.current:
            raise ProjectError('Add a setup first.')
        return self.setup[self.current]


def load(folder: Path, *, state_path: Path | None = None) -> Project:
    path = folder / PROJECT_FILE
    try:
        document = tomlkit.parse(path.read_text())
        if 'setups' in document:
            raise ProjectError(
                f'{path}: old project format. Create a new project and add '
                'your original config files.'
            )
        metadata = Metadata.model_validate(document)
    except (OSError, UnicodeError, ParseError) as error:
        raise ProjectError(f'{path}: {error}') from error
    saved = state.read(folder, state_path)
    return Project(**metadata.model_dump(), **saved.model_dump())


def create(
    folder: Path, name: str, controller: str, *, sources: list[Path] | None = None
) -> Project:
    folder.mkdir(parents=True, exist_ok=True)
    with writer_lock(folder / '.cntrl', operation='create project'):
        destination = folder / PROJECT_FILE
        if destination.exists():
            raise ProjectError(f'{folder} already contains a CNTRL project.')
        metadata = Metadata(name=name, controller=controller)
        project = Project(name=name, controller=controller)
        if sources:
            project = project.model_copy(
                update={
                    'current': 'default',
                    'setup': {'default': Layer(configs=sources)},
                }
            )
            check_setup_identifiers(current_settings(folder, project), 'default')
        path = state_file(folder)
        path.parent.mkdir(parents=True, exist_ok=True)
        with atomic_output(path, exclusive=True) as temporary:
            temporary.write_bytes(project.encode(folder))
        try:
            with atomic_output(destination, exclusive=True) as temporary:
                temporary.write_text(tomlkit.dumps(metadata.model_dump()))
        except OSError:
            path.unlink()
            raise
    return project


def select(folder: Path, key: str) -> Project:
    with writer_lock(folder / '.cntrl', operation='select setup'):
        project = load(folder)
        if key not in project.setup:
            raise ProjectError('The setup is no longer in the project.')
        changed = project.model_copy(update={'current': key})
        current_settings(folder, changed)
        changed.save(folder)
        return changed


def check_identifier(name: str, source: str) -> None:
    if '=' in name:
        raise ProjectError(f'{source}: name {name!r} cannot contain "=".')


def check_setup_identifiers(settings: models.Setup, key: str) -> None:
    for table in ('patches', 'patch_lists', 'instruments', 'switches', 'values'):
        for name in getattr(settings, table):
            check_identifier(name, f'{key}.{table}')


def check_setup_name(name: str) -> None:
    if name.casefold() == 'current' or '=' in name:
        raise ProjectError('Choose a setup name other than current and without "=".')


def add_setup(
    folder: Path,
    name: str,
    *,
    copy_current: bool = False,
    sources: list[Path] | None = None,
) -> Project:
    check_setup_name(name)
    data_files.validate_name(name)
    if copy_current and sources:
        raise ProjectError('Choose an existing setup or setup files to start from.')
    with writer_lock(folder / '.cntrl', operation='add setup'):
        project = load(folder)
        if name.casefold() in {k.casefold() for k in project.setup}:
            raise ProjectError(f'A setup named {name} already exists.')
        if copy_current:
            layer = project.selected()
        elif sources:
            layer = Layer(configs=sources)
        else:
            starter = Path('setup') / f'{name}.toml'
            path = folder / starter
            path.parent.mkdir(parents=True, exist_ok=True)
            document = dict(STARTER)
            if 'keys' in instruments(folder, project):
                document.pop('instruments')
            with atomic_output(path, exclusive=True) as temporary:
                temporary.write_text(tomlkit.dumps(document))
            layer = Layer(configs=[starter])
        changed = project.model_copy(
            update={'current': name, 'setup': project.setup | {name: layer}}
        )
        try:
            check_setup_identifiers(current_settings(folder, changed), name)
            changed.save(folder)
        except (OSError, ValueError, ParseError):
            if not copy_current and not sources:
                path.unlink()
            raise
        return changed


def new_state_setup(
    folder: Path, value: Project, name: str, fields: dict[str, JsonValue]
) -> Project:
    check_setup_name(name)
    data_files.validate_name(name)
    if name.casefold() in {k.casefold() for k in value.setup}:
        raise ProjectError(
            f'A setup named {name} already exists. Edit one of its fields.'
        )
    changed = value.model_copy(
        update={'current': name, 'setup': value.setup | {name: Layer(edits=fields)}}
    )
    return validate_state(folder, changed)


def without_setup(folder: Path, value: Project, name: str) -> Project:
    if name not in value.setup:
        raise ProjectError('The setup is no longer in the project.')
    remaining = {k: v for k, v in value.setup.items() if k != name}
    selection = (
        min(remaining, key=str.casefold, default='')
        if value.current == name
        else value.current
    )
    changed = value.model_copy(update={'setup': remaining, 'current': selection})
    return validate_state(folder, changed)


def instruments(
    folder: Path, value: Project, files: dict[Path, bytes] | None = None
) -> dict[str, object]:
    result: dict[str, object] = {}
    origins: dict[str, str] = {}
    errors: list[str] = []
    snapshots: dict[Path, bytes] = {}
    seen: set[Path] = set()
    for layer in [value.instr, *value.setup.values(), value.song]:
        for config in layer.configs:
            if config in seen:
                continue
            seen.add(config)
            for path, document in data_files.source_documents(
                folder / config, snapshots=snapshots, overrides=files
            ):
                if layer is value.instr and document.keys() - {'instruments'}:
                    raise ProjectError(
                        f'{path}: use a setup config for fields outside instruments.'
                    )
                if 'instruments' in document:
                    data_files.merge(
                        result,
                        {'instruments': document['instruments']},
                        origins,
                        str(path),
                        '',
                        False,
                        errors,
                    )
    if errors:
        raise ProjectError('\n'.join(errors))
    table = result.get('instruments', {})
    if not isinstance(table, dict):
        raise ProjectError('Expected an instruments table.')
    value.instr.apply(table)
    for name, raw in table.items():
        if isinstance(raw, dict) and {'channel', 'output'} <= raw.keys():
            instrument_from_source(name, raw)
        elif not isinstance(raw, dict):
            raise ProjectError(f'{name}: expected an instrument table.')
    return table


def device_document(folder: Path, value: Project) -> dict[str, object]:
    result: dict[str, object] = {}
    for path in value.device.configs:
        document = tomlkit.parse((folder / path).read_text()).unwrap()
        device_globals.Snapshot.model_validate(document)
        settings = cast(dict[str, object], result.setdefault('values', {}))
        settings.update(document.pop('values', {}))
        result.update(document)
    result['format'] = 4
    value.device.apply(result)
    device_globals.Snapshot.model_validate(result)
    return result


def edit_field(
    folder: Path, section: Section, field: str, expression: str, *, name: str = ''
) -> Project:
    if (
        section in (Section.setup, Section.song)
        and field.split('.')[0] == 'instruments'
    ):
        raise ProjectError('Edit instruments in the instr section.')
    if not field or any(not part for part in field.split('.')):
        raise ProjectError('Enter a field name.')
    try:
        document = tomlkit.parse('value = ' + expression).unwrap()
    except ParseError as error:
        raise ProjectError(f'Enter a TOML value. {error}') from error
    if set(document) != {'value'}:
        raise ProjectError('Enter exactly one TOML value.')
    return update_state(folder, section, edits={field: document['value']}, name=name)


def update_state(
    folder: Path,
    section: Section,
    *,
    configs: list[Path] | None = None,
    edits: dict[str, JsonValue] | None = None,
    removed: list[str] | None = None,
    name: str = '',
) -> Project:
    with writer_lock(folder / '.cntrl', operation='edit State'):
        value = updated_state(
            folder,
            load(folder),
            section,
            configs=configs,
            edits=edits,
            removed=removed,
            name=name,
        )
        value.save(folder)
        return value


def updated_state(
    folder: Path,
    value: Project,
    section: Section,
    *,
    configs: list[Path] | None = None,
    edits: dict[str, JsonValue] | None = None,
    removed: list[str] | None = None,
    name: str = '',
) -> Project:
    key = name or value.current
    if section == Section.setup:
        if not key and configs:
            key = configs[0].stem
        if not key:
            raise ProjectError('Add a setup config first.')
        if key not in value.setup:
            check_setup_name(key)
        data_files.validate_name(key)
        layer = value.setup.get(key, Layer())
    else:
        if name:
            raise ProjectError('Only setups take a setup name.')
        layer = getattr(value, section.value)
    paths = list(layer.configs)
    for config in configs or []:
        path = (folder / config).resolve()
        if path in {
            state_file(folder).resolve(),
            (folder / PROJECT_FILE).resolve(),
        }:
            raise ProjectError('Choose a config file, not the project or State file.')
        paths.append(
            path.relative_to(folder.resolve())
            if path.is_relative_to(folder.resolve())
            else path
        )
    layer = type(layer).model_validate(layer.model_dump() | {'configs': paths})
    fields = edits or {}
    clear = removed or []
    if section == Section.setup:
        if not paths and key not in value.setup:
            raise ProjectError('Add a setup config first.')
        value = value.model_copy(
            update={
                'setup': value.setup | {key: layer},
                'current': key if configs else value.current,
            }
        )
        if fields or clear:
            updated = layer.edit(fields, clear)
            value = with_changes(
                folder, value, key, updated.edits, removed=updated.removed
            )
    else:
        value = value.model_copy(update={section.value: layer.edit(fields, clear)})
    return validate_state(folder, value)


def validate_state(folder: Path, value: Project) -> Project:
    from . import project_songs

    Project.model_validate(value.model_dump())
    device_document(folder, value)
    for name, instrument in instruments(folder, value).items():
        check_identifier(name, 'instr')
        if isinstance(instrument, dict):
            for table in ('controllers', 'patches'):
                entries = instrument.get(table, {})
                if isinstance(entries, dict):
                    for entry in entries:
                        check_identifier(entry, f'instr.{name}.{table}')
    for setup in value.setup:
        check_setup_identifiers(
            current_settings(folder, value.model_copy(update={'current': setup})), setup
        )
    library = project_songs.resolve(folder, value)
    for row in [*library.songs, *library.setlists]:
        check_identifier(row.name, 'song library')
    for patch in library.patches:
        check_identifier(patch, 'song library')
    return value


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
    if key not in value.setup:
        raise ProjectError('The setup is no longer in the project.')
    fields = switch_changes(
        folder,
        value,
        key,
        button,
        first,
        second,
        additional=additional,
        control=control,
    )
    setup = value.setup[key]
    return save_changes(
        folder, key, setup.edits | fields, previous=setup, target=target
    )


def switch_changes(
    folder: Path,
    value: Project,
    key: str,
    button: str,
    first: str,
    second: str = '',
    *,
    additional: list[str] | None = None,
    control: models.ControlChange | None = None,
) -> dict[str, JsonValue]:
    settings = current_settings(folder, value.model_copy(update={'current': key}))
    states = [first, *([second] if second else []), *(additional or [])]
    if control is None and any(s not in settings.patches for s in states):
        raise ProjectError('Choose a patch that belongs to this setup.')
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
    return {f'switches.{name}': assignment}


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
    setup = value.setup[key]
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
        setup.edits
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
    if key not in value.setup:
        raise ProjectError('The setup is no longer in the project.')
    setup = value.setup[key]
    settings = current_settings(folder, value.model_copy(update={'current': key}))
    check_identifier(name, 'patch')
    if not name or len(name.encode()) > 63:
        raise ProjectError('Enter a patch name of 1 to 63 bytes.')
    if any(n.casefold() == name.casefold() for n in settings.patches):
        raise ProjectError(f'A patch named {name} already exists.')
    if not patch.instrument:
        raise ProjectError('Choose an instrument for this patch.')
    changes: dict[str, JsonValue] = {
        f'patches.{name}': patch.model_dump(mode='json', exclude_none=True)
    }
    if instrument is not None:
        check_identifier(patch.instrument, 'instr')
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
        folder, key, setup.edits | changes, previous=setup, target=target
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
    previous: Layer | None = None,
    removed: list[str] | None = None,
    target: models.Target | None = None,
) -> Project:
    with writer_lock(folder / '.cntrl', operation='save setup change'):
        project = load(folder)
        if key not in project.setup:
            raise ProjectError('The setup is no longer in the project.')
        setup = project.setup[key]
        if previous is not None and setup != previous:
            raise ProjectError(
                'The setup changed. Review the current setup and try again.'
            )
        changes = setup.edits | fields if previous is None else fields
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
        project.save(folder)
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
    setup = value.setup[key]
    shared = {
        k.removeprefix('instruments.'): v
        for k, v in changes.items()
        if k.startswith('instruments.')
    }
    clear = [
        k.removeprefix('instruments.') for k in removed if k.startswith('instruments.')
    ]
    if shared or clear:
        value = value.model_copy(update={'instr': value.instr.edit(shared, clear)})
        changes = {k: v for k, v in changes.items() if not k.startswith('instruments.')}
        removed = [k for k in removed if not k.startswith('instruments.')]
    original = base_values(
        folder, value.model_copy(update={'current': key}), list(changes) + removed
    )
    expected = {
        field: setup.fingerprints.get(field, fingerprint(actual))
        for field, actual in original.items()
    }
    changed = setup.model_copy(
        update={'edits': changes, 'removed': removed, 'fingerprints': expected}
    )
    return value.model_copy(update={'setup': value.setup | {key: changed}})


def resolve_file_changes(
    folder: Path, key: str, reviewed: dict[str, Value], use_file: set[str]
) -> Project:
    with writer_lock(folder / '.cntrl', operation='review source files'):
        value = load(folder)
        if key not in value.setup:
            raise ProjectError('The setup is no longer in the project.')
        setup = value.setup[key]
        selected = value.model_copy(update={'current': key})
        if base_values(folder, selected, list(reviewed)) != reviewed:
            raise ProjectError(
                'The source files changed again. Review the current values.'
            )
        changes = {
            field: data for field, data in setup.edits.items() if field not in use_file
        }
        removed = [field for field in setup.removed if field not in use_file]
        expected = {
            field: snapshot
            for field, snapshot in (
                setup.fingerprints | {k: fingerprint(v) for k, v in reviewed.items()}
            ).items()
            if field in changes or field in removed
        }
        updated = setup.model_copy(
            update={'edits': changes, 'removed': removed, 'fingerprints': expected}
        )
        changed = value.model_copy(update={'setup': value.setup | {key: updated}})
        current_settings(folder, changed.model_copy(update={'current': key}))
        changed.save(folder)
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
        if key not in project.setup:
            raise ProjectError('The setup is no longer in the project.')
        setup = project.setup[key]
        if not setup.edits and not setup.removed:
            raise ProjectError('This setup has no changes to move to a source file.')
        current_settings(folder, project.model_copy(update={'current': key}))
        updated = setup.model_copy(
            update={
                'configs': [*setup.configs, relative],
                'edits': {},
                'removed': [],
                'fingerprints': {},
            }
        )
        changed = project.model_copy(update={'setup': project.setup | {key: updated}})
        destination.parent.mkdir(parents=True, exist_ok=True)
        with atomic_output(destination, exclusive=True) as temporary:
            temporary.write_bytes(change_document(setup))
        try:
            current_settings(folder, changed.model_copy(update={'current': key}))
            changed.save(folder)
        except (OSError, ValueError, ParseError):
            destination.unlink()
            raise
    return relative


def source_consumers(folder: Path, path: Path) -> list[str]:
    path = path.resolve()
    value = load(folder)
    names = []
    for key in value.setup:
        trace = data_files.Trace()
        current_settings(
            folder,
            value.model_copy(update={'current': key}),
            trace=trace,
            check_files=False,
        )
        if path in trace.files:
            names.append(key)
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
        if key not in project.setup:
            raise ProjectError('The setup is no longer in the project.')
        setup = project.setup[key]
        if not setup.edits and not setup.removed:
            raise ProjectError('This setup has no changes to move to a source file.')
        if destination not in {(folder / p).resolve() for p in setup.configs}:
            raise ProjectError('Choose an existing source file in the selected setup.')
        before = destination.read_bytes()
        document = tomlkit.parse(before.decode())
        overlay = 'setup_changes' in document
        for field in [*setup.edits, *setup.removed]:
            parts = field.split('.', 1)
            table = 'setup_changes' if len(parts) == 2 else 'setup_root_values'
            path: list[str | int] = [table, *parts] if overlay else [*parts]
            assign(document, path, setup.value(field))
        after = tomlkit.dumps(document).encode()
        changed = project.model_copy(
            update={
                'setup': project.setup
                | {
                    key: setup.model_copy(
                        update={'edits': {}, 'removed': [], 'fingerprints': {}}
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
            changed.save(folder)
        except (OSError, ValueError):
            replace(destination, before)
            raise
    return relative


def state_inputs(
    folder: Path, value: Project, target: Path
) -> tuple[data_files.Sources, dict[Path, bytes]]:
    documents: list[str] = []
    overrides: dict[Path, bytes] = {}
    for key in value.setup:
        selected = value.model_copy(update={'current': key})
        current_settings(folder, selected)
        inputs, edits = source_inputs(folder, selected, target)
        documents.extend(inputs.document)
        overrides.update(edits)
    return data_files.Sources(
        document=documents, target=[str(target).replace('=', '==')]
    ), overrides


def sync_root(folder: Path) -> Path:
    return folder / '.cntrl' / 'setup-sync'


def source_inputs(
    folder: Path,
    project: Project,
    target: Path,
    *,
    files: dict[Path, bytes] | None = None,
) -> tuple[data_files.Sources, dict[Path, bytes]]:
    setup = project.selected()
    paths = [(folder / p).resolve() for p in setup.configs]
    shared = instruments(folder, project, files)
    if shared or project.instr.removed:
        setup = setup.model_copy(
            update={'edits': setup.edits | {'instruments': shared}}
        )
    overrides: dict[Path, bytes] = {}
    if setup.edits or setup.removed or not paths:
        edit_source = (folder / '.cntrl' / project.current / 'edits.toml').resolve()
        overrides[edit_source] = change_document(setup)
        paths.append(edit_source)
    document = global_config.expression_arguments(
        data_files.DataFile(name=project.current, paths=paths)
    )
    return (
        data_files.Sources(document=document, target=[str(target).replace('=', '==')]),
        overrides,
    )


def change_document(setup: Layer) -> bytes:
    tables: dict[str, dict[str, JsonValue]] = {}
    root: dict[str, JsonValue] = {}
    for field, value in setup.edits.items():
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


def current_settings(
    folder: Path,
    project: Project,
    *,
    trace: data_files.Trace | None = None,
    files: dict[Path, bytes] | None = None,
    check_files: bool = True,
) -> models.Setup:
    if check_files:
        expected = project.selected().fingerprints
        if expected:
            original = base_values(folder, project, list(expected), files=files)
            conflicts = {
                field: v
                for field, v in original.items()
                if fingerprint(v) != expected[field]
            }
            if conflicts:
                raise FileChanges(conflicts)
    sources, overrides = source_inputs(
        folder, project, folder / PROJECT_FILE, files=files
    )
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
    setup = value.setup[key].model_copy(
        update={'edits': {}, 'removed': [], 'fingerprints': {}}
    )
    base = value.model_copy(update={'setup': value.setup | {key: setup}})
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
