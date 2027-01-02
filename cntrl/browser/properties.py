"""Resolve public property names against the same project the desktop uses."""

import sys
from collections.abc import Callable, Mapping
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
from typing import cast

import tomlkit
from pydantic import JsonValue

from ..file_lock import writer_lock
from ..maker.morningstar.mc import factory
from . import (
    device_globals,
    device_settings,
    devices,
    history,
    models,
    project,
    project_cli,
    project_copy,
    project_history,
    project_songs,
    transport,
)
from .assignment import ROOTS, Assignment, case_friendly, match_name, parse_value
from .state import ProjectError, Section


def run(request: Assignment) -> None:
    friendly = case_friendly()
    root = match_name(request.path[0], ROOTS, friendly)
    path = request.path[1:]
    if request.help:
        explain(root, path)
        return
    rotating = (
        root == 'setup'
        and len(path) == 1
        and path[0].casefold() == 'current'
        and request.operator in ('+=', '-=')
    )
    if request.operator == '+=' and root != 'project' and not rotating:
        raise ProjectError('Use += to add a config file or advance setup.current.')
    if request.operator == '-=' and root not in (
        'setup',
        'song',
        'setlist',
        'instr',
        'patch',
    ):
        raise ProjectError('Use -= to remove a named entry.')
    if (
        root == 'project'
        and len(path) == 1
        and path[0].casefold() == 'name_and_contact'
    ):
        match_name(path[0], ['name_and_contact'], friendly)
        if request.value is not None:
            raise ProjectError('Use device.contact_sync to save and sync contact text.')
        print(device_globals.saved_contact() or '')
        return
    if root == 'device' and path and path[0].casefold() in LIVE:
        path[0] = match_name(path[0], LIVE, friendly)
        live(request, path)
        return
    folder = request.folder.resolve()
    if (
        root in ('device', 'setup')
        and 'folder' not in request.model_fields_set
        and not request.offline
        and not (folder / project.PROJECT_FILE).exists()
    ):
        direct(request, root, path, friendly)
        return
    value = project.load(folder)
    if (
        root == 'project'
        and path
        and path[0].casefold() == 'configs'
        and len(path) >= 2
    ):
        path[0] = match_name(path[0], ['configs'], friendly)
        section = Section(match_name(path[1], Section, friendly))
        path[1] = section.value
        key = ''
        if section == Section.setup and len(path) == 3:
            key = setup_name(path[2], value, friendly, create=request.operator == '+=')
            path[2] = key
        elif len(path) > 2:
            raise ProjectError(
                'Expected project.configs.SECTION or project.configs.setup.NAME.'
            )
        if request.operator == '+=':
            assert request.value is not None
            file = Path(request.value)
            changed = project.updated_state(
                folder, value, section, name=key, configs=[file]
            )
            finish(request, folder, value, changed, f'Add {file.name}')
            layer = (
                changed.selected()
                if section == Section.setup
                else getattr(changed, section.value)
            )
            print_value([str(p) for p in layer.configs], path)
            return
    if request.operator == '+=' and not rotating:
        raise ProjectError('Only config lists support +=.')
    if request.operator == '-=' and not rotating:
        remove_entry(request, folder, value, root, path, friendly)
        return
    if root == 'setup' and path:
        if (
            len(path) == 1
            and path[0].casefold() != 'current'
            and request.operator == '='
        ):
            assign_setup(request, folder, value, path[0], friendly)
            return
        name = setup_name(path[0], value, friendly)
        if path[0].casefold() == 'current' and len(path) == 1:
            if request.value is not None:
                name = (
                    rotated(value, rotation(request))
                    if rotating
                    else match_name(request.value, value.setup, friendly)
                )
                changed = value.model_copy(update={'current': name})
                project.current_settings(folder, changed)
                finish(request, folder, value, changed, 'Select setup')
            print(name)
            return
        if not name:
            raise ProjectError('Add or select a setup first.')
        path[0] = name
        if len(path) == 3 and path[1].casefold() == 'switch':
            match_name(path[1], ['switch'], friendly)
            switch(request, folder, value, name, path[2], friendly)
            return
    if (
        len(path) == 1
        and request.operator == '='
        and root in ('instr', 'patch', 'song', 'setlist')
    ):
        assign_entry(request, folder, value, root, path[0], friendly)
        return
    data = view(folder, value, root, path)
    parent = {}
    for index, key in enumerate(path):
        if not isinstance(data, dict):
            raise ProjectError(f'{key!r} is not a property of a scalar or list.')
        if root == 'instr' and index == 1:
            data.setdefault('controllers', {})
        create = (
            request.operator == '='
            and index == 2
            and (
                root == 'instr'
                and path[1] == 'controllers'
                or root == 'setup'
                and path[1] in SETUP_ENTRIES
            )
        )
        actual = match_name(key, data, friendly, create=create)
        path[index] = actual
        parent = data
        data = data.get(actual)
    if request.value is not None:
        if not path or root == 'project':
            raise ProjectError('This property is read-only.')
        new = parse_value(request.value, data)
        changed = edit(folder, value, root, path, parent, new, request.value, friendly)
        data = view(folder, changed, root, path)
        for key in path:
            if not isinstance(data, dict) or key not in data:
                raise ProjectError('The assignment would remove its own property.')
            data = data[key]
        finish(request, folder, value, changed, 'Edit ' + '.'.join([root, *path]))
    print_value(data, path)


def setup_name(
    name: str, value: project.Project, friendly: bool, *, create: bool = False
) -> str:
    if any(k.casefold() == 'current' for k in value.setup):
        raise ProjectError('A setup conflicts with the reserved name current.')
    key = match_name(name, [*value.setup, 'current'], friendly, create=create)
    return value.current if key == 'current' else key


def rotation(request: Assignment) -> int:
    if request.value != '1':
        raise ProjectError(
            'Move one setup with setup.current += 1 or setup.current -= 1.'
        )
    return -1 if request.operator == '-=' else 1


def rotated(value: project.Project, step: int) -> str:
    if not value.setup:
        raise ProjectError('Add a setup first.')
    names = sorted(value.setup, key=str.casefold)
    return names[(names.index(value.current) + step) % len(names)]


def assignment_table(raw: str | None) -> dict[str, JsonValue]:
    assert raw is not None
    data = parse_value(raw, None)
    if not isinstance(data, dict):
        raise ProjectError('Assign a TOML table, for example {}.')
    return data


def assign_setup(
    request: Assignment,
    folder: Path,
    value: project.Project,
    name: str,
    friendly: bool,
) -> None:
    name = setup_name(name, value, friendly, create=True)
    fields = assignment_table(request.value)
    if any(n.split('.', 1)[0] == 'instruments' for n in fields):
        raise ProjectError('Assign shared instruments with instr.NAME.')
    creating = name not in value.setup
    changed = (
        project.new_state_setup(folder, value, name, fields)
        if creating
        else project.updated_state(
            folder, value, Section.setup, name=name, edits=fields
        )
    )
    project.validate_preview(
        folder,
        changed.model_copy(update={'current': name}),
        project_cli.preview_target(folder, changed),
    )
    finish(
        request, folder, value, changed, f'{"Add" if creating else "Edit"} setup {name}'
    )
    print(name)


def assign_entry(
    request: Assignment,
    folder: Path,
    value: project.Project,
    root: str,
    name: str,
    friendly: bool,
) -> None:
    entries = view(folder, value, root, [])
    assert isinstance(entries, dict)
    name = match_name(name, entries, friendly, create=True)
    project.check_identifier(name, root)
    fields = assignment_table(request.value)
    if root == 'instr':
        if '.' in name:
            raise ProjectError('New instrument entries cannot contain a dot.')
        changed = project.updated_state(
            folder, value, Section.instr, edits={name: fields}
        )
        validate_setups(folder, changed)
    elif root == 'patch':
        changed = change_patch(folder, value, name, fields)
        validate_setups(folder, changed)
    else:
        changed = update_song_entry(folder, value, root, name, fields, friendly)
    result = view(folder, changed, root, [name])
    assert isinstance(result, dict)
    finish(request, folder, value, changed, f'Edit {root}.{name}')
    print_value(result[name], [name])


def remove_entry(
    request: Assignment,
    folder: Path,
    value: project.Project,
    root: str,
    path: list[str],
    friendly: bool,
) -> None:
    assert request.value is not None
    raw = parse_value(request.value, '')
    if not isinstance(raw, str):
        raise ProjectError('Give the name of the entry to remove.')
    if root == 'setup' and len(path) == 2:
        key = setup_name(path[0], value, friendly)
        collection = match_name(path[1], SETUP_ENTRIES, friendly)
        settings = project.current_settings(
            folder, value.model_copy(update={'current': key})
        )
        name = match_name(raw, getattr(settings, collection), friendly)
        changed = project.updated_state(
            folder, value, Section.setup, name=key, removed=[f'{collection}.{name}']
        )
        validate_setups(folder, changed)
        result = project.current_settings(
            folder, changed.model_copy(update={'current': key})
        ).model_dump(mode='json', include={collection})[collection]
    elif path:
        raise ProjectError('Use -= on a collection of named entries.')
    else:
        entries = view(folder, value, root, [])
        assert isinstance(entries, (dict, list))
        name = match_name(raw, entries, friendly)
        if root == 'setup':
            changed = project.without_setup(folder, value, name)
            validate_setups(folder, changed)
        elif root == 'patch':
            changed = change_patch(folder, value, name, None)
            validate_setups(folder, changed)
        elif root == 'instr':
            if '.' in name:
                raise ProjectError(
                    'This instrument name cannot be removed independently.'
                )
            changed = project.updated_state(
                folder, value, Section.instr, removed=[name]
            )
            validate_setups(folder, changed)
        else:
            changed = update_song_entry(folder, value, root, name, None, friendly)
        result = view(folder, changed, root, [])
    if isinstance(result, (dict, list)) and name in result:
        raise ProjectError(f'{name} is still supplied by the defaults.')
    finish(
        request, folder, value, changed, f'Remove {root} {name}', confirm_changes=True
    )
    print_value(result, path)


def validate_setups(folder: Path, value: project.Project) -> None:
    target = project_cli.preview_target(folder, value)
    for key in value.setup:
        project.validate_preview(
            folder, value.model_copy(update={'current': key}), target
        )
    project_songs.encode(folder, project_songs.resolve(folder, value), target)


def switch(
    request: Assignment,
    folder: Path,
    value: project.Project,
    name: str,
    button: str,
    friendly: bool,
) -> None:
    selected = value.model_copy(update={'current': name})
    settings = project.current_settings(folder, selected)
    target = project_cli.preview_target(folder, value)
    labels = {target.button_labels.get(b, b): b for b in target.buttons}
    actual = match_name(button, dict.fromkeys([*target.buttons, *labels]), friendly)
    button = labels.get(actual, actual)
    if request.value is None:
        _, assignment = project.find_switch(settings, button)
        if not assignment:
            raise ProjectError(f'No assignment for switch {button}.')
        print_value(assignment.get('steps', assignment.get('on')), [])
        return
    raw = (
        parse_value(request.value, None)
        if request.value.startswith('[')
        else request.value
    )
    names = raw if isinstance(raw, list) else [raw]
    if not names or not all(isinstance(n, str) for n in names):
        raise ProjectError('Expected a patch name or a nonempty array of patch names.')
    states = [match_name(n, settings.patches, friendly) for n in names]
    fields = project.switch_changes(
        folder, value, name, button, states[0], additional=states[1:]
    )
    changed = project.updated_state(
        folder, value, Section.setup, name=name, edits=fields
    )
    project.validate_preview(
        folder,
        changed.model_copy(update={'current': name}),
        target,
    )
    finish(request, folder, value, changed, f'Change switch {button}')
    print_value(states if len(states) > 1 else states[0], [])


def edit(
    folder: Path,
    value: project.Project,
    root: str,
    path: list[str],
    parent: dict[str, object],
    new: object,
    raw: str,
    friendly: bool,
) -> project.Project:
    name = ''
    field = '.'.join(path)
    if root == 'device':
        if field not in ('language', 'startup_set', 'name_and_contact'):
            target = project_cli.preview_target(folder, value)
            number = device_settings.field_id(field, target)
            field = f'values.{number}'
            if raw != 'inherit':
                new = device_settings.encode_value(
                    number, parse_value(raw, None), target
                )
        if raw == 'inherit':
            return project.updated_state(folder, value, Section.device, removed=[field])
    elif root == 'setup':
        name = path[0]
        if len(path) == 4 and path[1] == 'values':
            # State stores a named definition as one entry.
            new = {k: v for k, v in parent.items() if v is not None} | {path[3]: new}
            path = path[:3]
        if len(path) not in (2, 3) or path[1] in ('instruments', 'patches'):
            raise ProjectError('Choose a setup field, instr or patch.')
        if len(path) == 3 and path[1] == 'pages':
            selected = value.model_copy(update={'current': name})
            if (
                'pages'
                not in project.current_settings(folder, selected).model_fields_set
            ):
                raise ProjectError(
                    'This setup uses the default pages. Assign the page table and '
                    'regions together with setup.NAME = {pages={...}, regions={...}}.'
                )
        return edit_setup(folder, value, name, '.'.join(path[1:]), cast(JsonValue, new))
    elif root == 'instr':
        if (
            '.' in path[0]
            or len(path) > 2
            and (len(path) != 3 or path[1] != 'controllers')
        ):
            raise ProjectError('This path cannot be saved independently in State.')
    elif root in ('song', 'setlist', 'patch'):
        if len(path) != 2 or path[1] == 'name':
            raise ProjectError('Choose an editable field within the named entry.')
        if root == 'patch':
            if path[1] == 'instrument' and isinstance(new, str):
                new = match_name(new, project.instruments(folder, value), friendly)
            return change_patch(folder, value, path[0], parent | {path[1]: new})
        return update_song_entry(
            folder, value, root, path[0], parent | {path[1]: new}, friendly
        )
    return project.updated_state(
        folder, value, Section(root), name=name, edits={field: cast(JsonValue, new)}
    )


def edit_setup(
    folder: Path, value: project.Project, name: str, field: str, new: JsonValue
) -> project.Project:
    changed = project.updated_state(
        folder, value, Section.setup, name=name, edits={field: new}
    )
    if field.partition('.')[0] in (*SETUP_ENTRIES, 'layout'):
        project.validate_preview(
            folder,
            changed.model_copy(update={'current': name}),
            project_cli.preview_target(folder, changed),
        )
    return changed


def update_song_entry(
    folder: Path,
    value: project.Project,
    root: str,
    name: str,
    fields: Mapping[str, object] | None,
    friendly: bool,
) -> project.Project:
    if fields is not None:
        key, reference = ('patches', 'patch') if root == 'song' else ('songs', 'song')
        if isinstance(rows := fields.get(key), list) and any(
            isinstance(n, str) for n in rows
        ):
            choices = view(folder, value, reference, [])
            assert isinstance(choices, dict)
            fields = {
                **fields,
                key: [
                    match_name(n, choices, friendly) if isinstance(n, str) else n
                    for n in rows
                ],
            }
    return project_songs.updated_entry(
        folder,
        value,
        f'{root}s',
        name,
        fields,
        project_cli.preview_target(folder, value),
    )


def patch_sources(folder: Path, value: project.Project) -> dict[str, dict[str, object]]:
    sources = {
        name: project.current_settings(
            folder, value.model_copy(update={'current': name})
        ).patches
        for name in value.setup
    }
    library = project_songs.library_document(folder, value).get('patches', {})
    if not isinstance(library, dict):
        raise ProjectError('Expected a patch table.')
    sources[''] = library
    return sources


def change_patch(
    folder: Path, value: project.Project, name: str, patch: Mapping[str, object] | None
) -> project.Project:
    field = 'patches.' + name
    fields: dict[str, JsonValue] = {}
    removals: list[str] = []
    if patch is not None:
        models.patch_adapter.validate_python(models.infer_patch_type(dict(patch)))
        fields[field] = cast(JsonValue, dict(patch))
    else:
        removals.append(field)
    matched = False
    for setup, patches in patch_sources(folder, value).items():
        if name not in patches:
            continue
        matched = True
        if setup:
            layer = value.setup[setup].edit(fields, removals)
            value = project.with_changes(
                folder, value, setup, layer.edits, removed=layer.removed
            )
        else:
            value = value.model_copy(update={'song': value.song.edit(fields, removals)})
    if not matched:
        return project.updated_state(folder, value, Section.setup, edits=fields)
    return project.validate_state(folder, value)


def destination(request: Assignment) -> Path | None:
    if request.offline:
        return None
    attached = devices.connected()
    if request.port is not None:
        attached = [d for d in attached if d.port == request.port]
        if not attached:
            raise ProjectError(f'No CNTRL pedal on {request.port}.')
    return devices.choose_device(attached).port if attached else None


def finish(
    request: Assignment,
    folder: Path,
    previous: project.Project,
    value: project.Project,
    message: str,
    *,
    confirm_changes: bool = False,
) -> None:
    result = save_assignment(
        folder,
        previous,
        value,
        message,
        destination(request),
        project_cli.confirm,
        confirm_changes=confirm_changes,
    )
    if result:
        print(result, file=sys.stderr)


def save_assignment(
    folder: Path,
    previous: project.Project,
    value: project.Project,
    message: str,
    port: Path | None,
    confirm: Callable[[str], bool],
    *,
    confirm_changes: bool = False,
) -> str | None:

    def record() -> None:
        try:
            project_history.record(folder, message, [Path(project.PROJECT_FILE)])
        except (OSError, ValueError) as error:
            print(f'Saved. Local history is pending. {error}', file=sys.stderr)

    if port is None:
        with writer_lock(folder / '.cntrl', operation='assign property'):
            if project.load(folder) != previous:
                raise ProjectError(
                    'The project changed. Review it before assigning again.'
                )
            value.save(folder)
            record()
        return

    def saved() -> None:
        print('Project saved. Pedal verification pending.', file=sys.stderr)
        record()

    with redirect_stdout(sys.stderr):
        return project_copy.copy(
            folder,
            port,
            confirm,
            assignment=(previous, value),
            on_saved=saved,
            confirm_changes=confirm_changes,
        )


def view(folder: Path, value: project.Project, root: str, path: list[str]) -> object:
    if root == 'project':
        summary: dict[str, object] = {
            'name': value.name,
            'controller': value.controller,
            'folder': str(folder),
            'state_file': str(project.state_file(folder)),
            'current': value.current,
            'setup': list(value.setup),
            'configs': {
                'setup': {
                    k: [str(p) for p in v.configs] for k, v in value.setup.items()
                },
                **{
                    s.value: [str(p) for p in getattr(value, s.value).configs]
                    for s in Section
                    if s != Section.setup
                },
            },
        }
        if path and path[0].casefold() == 'history':
            summary['history'] = dict(project_history.revisions(folder))
        return summary
    if root == 'setup':
        if not path:
            return list(value.setup)
        if not path[0]:
            raise ProjectError('Add or select a setup first.')
        selected = value.model_copy(update={'current': path[0]})
        return {
            path[0]: project.current_settings(folder, selected).model_dump(mode='json')
        }
    if root == 'device':
        return preferences(folder, value)
    if root == 'instr':
        return project.instruments(folder, value)
    if root == 'patch':
        patches: dict[str, object] = {}
        origins = {}
        for setup, items in patch_sources(folder, value).items():
            for name, patch in items.items():
                source = setup or 'song library'
                if name in patches and patches[name] != patch:
                    raise ProjectError(
                        f'Conflicting patch {name!r} in {origins[name]} and {source}.'
                    )
                patches[name] = patch
                origins[name] = source
        return patches
    library = project_songs.resolve(folder, value)
    rows = library.songs if root == 'song' else library.setlists
    return {row.name: row.model_dump(mode='json') for row in rows}


def preferences(folder: Path, value: project.Project) -> dict[str, object]:
    target = project_cli.preview_target(folder, value)
    doc = project.device_document(folder, value)
    return decoded(doc, target)


def decoded(
    doc: dict[str, object], target: models.Target | None = None
) -> dict[str, object]:
    raw = doc.get('values', {})
    assert isinstance(raw, dict)
    result = {
        k: doc.get(k, 'inherit')
        for k in ('language', 'startup_set', 'name_and_contact')
    }
    for number, setting in enumerate(device_settings.SETTINGS):
        if setting is None:
            continue
        try:
            parts = device_settings.field_path(number, target)
        except device_settings.DeviceSettingError:
            continue
        group = result
        if len(parts) == 2:
            group = result.setdefault(parts[0], {})
            assert isinstance(group, dict)
        group[parts[-1]] = (
            device_settings.decode_value(number, raw[str(number)], target)
            if str(number) in raw
            else 'inherit'
        )
    return result


def direct(request: Assignment, root: str, path: list[str], friendly: bool) -> None:
    step = 0
    if request.operator in ('+=', '-='):
        if root != 'setup' or len(path) != 1 or path[0].casefold() != 'current':
            raise ProjectError('Open a project to add or remove a named State entry.')
        step = rotation(request)
    if root == 'setup' and path:
        if len(path) != 1:
            raise ProjectError('Open a project to inspect setup fields.')
        match_name(path[0], ['current'], friendly)
    with transport.SerialConnection(devices.select_port(request.port)) as connection:
        client = transport.SetupClient(connection)
        if root == 'setup':
            if not path:
                if request.value is not None:
                    raise ProjectError('Use setup.current=NAME.')
                for entry in client.catalogue():
                    stamp = 'unknown'
                    if entry.modified:
                        try:
                            stamp = datetime.fromtimestamp(entry.modified).strftime(
                                '%Y-%m-%d %H:%M:%S'
                            )
                        except (OverflowError, OSError, ValueError) as error:
                            raise transport.UsbReplyError(
                                f'{entry.name}: invalid commit '
                                f'timestamp {entry.modified}'
                            ) from error
                    print(
                        f'{entry.name}  {stamp}'
                        + ('' if entry.valid else ' (invalid setup)')
                    )
                return
            if request.value is not None:
                if step:
                    client.ok(
                        'CNTRL SETUP FORWARD' if step > 0 else 'CNTRL SETUP BACKWARD'
                    )
                    print(client.current())
                else:
                    selected = match_name(
                        request.value,
                        [e.name for e in client.catalogue() if e.valid],
                        friendly,
                    )
                    client.select(selected)
                    if client.current() != selected:
                        raise ProjectError(
                            'The pedal did not confirm the requested setup.'
                        )
                    print(selected)
            else:
                print(client.current())
            return
        data: object = decoded(
            client.global_settings().model_dump(mode='json', exclude_none=True)
        )
        for index, key in enumerate(path):
            if not isinstance(data, dict):
                raise ProjectError(f'Unknown device setting {key}.')
            path[index] = match_name(key, data, friendly)
            data = data[path[index]]
        if request.value is not None:
            raw = request.value
            field = '.'.join(path)
            expected: object = raw
            if field == 'language':
                if raw == 'inherit':
                    client.clear_language()
                else:
                    client.set_language(raw)
            elif field == 'name_and_contact':
                expected = parse_value(raw, '')
                if not isinstance(expected, str):
                    raise ProjectError('Expected contact text.')
                client.set_name_and_contact('' if raw == 'inherit' else expected)
            else:
                number = device_settings.field_id(field)
                if raw == 'inherit':
                    client.clear_global(number)
                else:
                    encoded = device_settings.encode_value(
                        number, parse_value(raw, None)
                    )
                    client.set_global(number, encoded)
                    expected = device_settings.decode_value(number, encoded)
            data = decoded(
                client.global_settings().model_dump(mode='json', exclude_none=True)
            )
            for key in path:
                assert isinstance(data, dict)
                data = data[key]
            if data != expected:
                raise ProjectError(f'The pedal did not confirm device.{field}.')
        print_value(data, path)


def live(request: Assignment, path: list[str]) -> None:
    if path == ['contact_sync']:
        if request.value is None:
            raise ProjectError(
                'Assign text to save the computer '
                'contact and update the connected pedal.'
            )
        contact = device_globals.save_contact(
            '' if request.value == 'inherit' else request.value
        )
        if not request.offline:
            device_globals.sync_contact(contact, port=request.port)
        print(contact)
        return
    if path == ['default_firmware'] and not request.offline:
        if request.value is not None:
            if request.value not in ('stock', 'cntrl'):
                raise ProjectError('Choose stock or cntrl.')
            factory.run(factory.Boot(port=request.port, firmware=request.value))
            return
        with transport.SerialConnection(
            devices.select_port(request.port)
        ) as connection:
            client = transport.SetupClient(connection)
            response = client.request('CNTRL BOOT DEFAULT')
            if response not in ('CNTRL BOOT DEFAULT stock', 'CNTRL BOOT DEFAULT cntrl'):
                raise transport.UsbReplyError(f'unexpected response: {response}')
            actual = response.split()[-1]
            print(actual)
        return
    if request.offline or request.value is not None:
        raise ProjectError('This property requires a connected pedal and is read-only.')
    if path == ['serial']:
        choices = [
            d
            for d in devices.connected()
            if request.port is None or d.port == request.port
        ]
        print(devices.choose_device(choices).serial)
    elif path[0] == 'status' and len(path) <= 2:
        report = transport.device_status(devices.select_port(request.port))
        if len(path) == 1:
            print(report)
        else:
            fields = dict(part.split('=', 1) for part in report.split() if '=' in part)
            print(fields[match_name(path[1], fields, case_friendly())])
    elif path == ['history']:
        with transport.SerialConnection(
            devices.select_port(request.port)
        ) as connection:
            client = transport.SetupClient(connection)
            for revision in history.state_revisions(client):
                print(
                    f'{revision.number}  {revision.label}  '
                    f'timestamp={revision.modified}  bytes={revision.length}'
                )
    else:
        raise ProjectError('Expected device.status, device.serial or device.history.')


def printable(data: object) -> object:
    if isinstance(data, dict):
        return {k: printable(v) for k, v in data.items() if v is not None}
    if isinstance(data, list):
        return [printable(v) for v in data]
    return data


def print_value(data: object, path: list[str]) -> None:
    if isinstance(data, dict):
        print(
            tomlkit.dumps({k: printable(v) for k, v in data.items() if v is not None}),
            end='',
        )
    elif isinstance(data, list):
        array = tomlkit.array()
        for item in data:
            if isinstance(item, dict):
                table = tomlkit.inline_table()
                table.update(
                    {k: printable(v) for k, v in item.items() if v is not None}
                )
                array.append(table)
            else:
                array.append(item)
        print(array.as_string())
    elif isinstance(data, bool):
        print(str(data).lower())
    elif (
        isinstance(data, float)
        and path
        and path[-1]
        in ('horizontal_duration', 'vertical_duration', 'hold_delay', 'repeat_interval')
    ):
        print(f'{data * 1000:g} ms')
    elif data is None:
        print('inherit')
    else:
        print(data)


def explain(root: str, path: list[str]) -> None:
    field = '.'.join(path).casefold()
    if root == 'device' and path and path[0].casefold() in LIVE:
        print(
            {
                'contact_sync': (
                    'Write text to the saved computer contact and the connected '
                    'pedal. Use inherit to clear or --offline for computer only.'
                ),
                'default_firmware': (
                    'Read or write the connected pedal '
                    'boot preference. Choose stock or cntrl.'
                ),
                'status': (
                    'Read-only pedal status. Append a field name to read one value.'
                ),
                'serial': 'Read-only USB serial number of the connected pedal.',
                'history': 'List State revisions stored on the connected pedal.',
            }[path[0].casefold()]
        )
        return
    if root == 'project':
        print(HELP[root])
        print('Use project.name_and_contact for the saved computer contact.')
        return
    if (
        root == 'device'
        and field
        and field not in ('language', 'name_and_contact', 'startup_set')
    ):
        setting = next(
            (s for s in device_settings.SETTINGS if s and s.name == field), None
        )
        if setting:
            choices = (
                ', '.join(setting.choices) or f'{setting.minimum}..{setting.maximum}'
            )
            print(f'{setting.name} accepts {setting.kind} ({choices}) or inherit.')
        else:
            print(HELP[root])
    elif root == 'setup' and field.endswith('_duration'):
        print('Duration from 1 ms to 65535 ms in whole milliseconds.')
    elif root == 'setup' and '.switch.' in field:
        print('Use a patch name or a TOML array of patch names in cycle order.')
    elif root == 'setup' and field.endswith('.brightness'):
        print('Brightness is an integer from 0 to 255.')
    else:
        print(HELP[root])
    print(
        'Read PATH or write PATH = VALUE. Project edits also '
        'update a connected pedal unless --offline is given.'
    )


SETUP_ENTRIES = ('patch_lists', 'pages', 'regions', 'values')
LIVE = ('status', 'serial', 'history', 'default_firmware', 'contact_sync')
HELP = {
    'setup': (
        'setup.current = NAME selects a setup. setup.NAME.FIELD '
        'reads or edits it. Use setup.NAME = {} to add a setup, setup -= NAME '
        'to remove it, or setup.current += 1 / -= 1 to move through the setups. '
        'Assign a table to setup.NAME to change several fields at once. '
        'Use setup.NAME.values.KEY.initial to change a starting value. '
        'Durations accept units such as "250 ms".'
    ),
    'instr': 'instr.NAME.channel = 1..16 or instr.NAME.controllers.NAME = 0..127',
    'patch': 'patch.NAME.program = 1..128 changes a shared patch.',
    'device': (
        'device.language = fr or device.brightness = '
        '0..255. Status, serial and history require a pedal.'
    ),
    'song': (
        'song.NAME.patches reads or sets an '
        'ordered array of patch names or inline actions. Assign a table to '
        'song.NAME to add a song, or use song -= NAME to remove it.'
    ),
    'setlist': 'setlist.NAME.songs reads or sets an ordered array of song names.',
    'project': (
        'project.history and project.state_file are read-only. '
        'Append files with project.configs.setup.NAME += FILE.'
    ),
}
