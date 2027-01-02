"""Verify that project edits stay layered over their original source."""

from pathlib import Path
from unittest.mock import Mock

import pytest
import tomlkit

from cntrl.browser import (
    backups,
    cli,
    device_settings,
    global_overlay,
    project,
    project_copy,
    project_history,
    project_songs,
    project_sync,
    setup_sync,
    songs,
)
from cntrl.browser.setup_compiler import compile_inputs
from cntrl.browser.setup_sync_store import Change, Choice, Review, Value, digest
from cntrl.browser.state import Section
from cntrl.firmware.distribution import controller_directory


@pytest.mark.parametrize(
    ('library', 'contact', 'state'),
    [
        (b'old', 'Owner', project_sync.UploadState.unchanged),
        (b'new', 'Owner', project_sync.UploadState.verified),
        (b'new', 'Other', project_sync.UploadState.changed),
    ],
)
def test_interrupted_copy_checks_songs_and_preferences_before_advancing_baseline(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    library: bytes,
    contact: str,
    state: project_sync.UploadState,
) -> None:
    backup = tmp_path / 'copy-example' / 'before.zip'
    backup.parent.mkdir()
    before = project_copy.Image(
        setups={},
        selected='',
        library=b'old',
        preferences=global_overlay.Overlay(name_and_contact='Owner'),
    )
    pending = project_copy.PendingCopy(
        controller='mc6-pro',
        backup=backup,
        before=before.checksum(),
        after=before.model_copy(update={'library': b'new'}).checksum(),
    )
    journal = tmp_path / 'copy-pending.toml'
    journal.write_text(tomlkit.dumps(pending.model_dump(mode='json')))
    client = Mock()
    client.request.return_value = 'CNTRL STATUS model=mc6-pro'
    client.catalogue.return_value = []
    client.current.return_value = ''
    client.global_settings.return_value = global_overlay.Overlay(
        name_and_contact=contact
    )
    monkeypatch.setattr(songs, 'download', Mock(return_value=library))
    assert pending.check(client) == state
    assert (tmp_path / 'base.toml').exists() == (
        state == project_sync.UploadState.verified
    )
    assert not journal.exists()


@pytest.mark.parametrize('inherit', [False, True])
def test_pedal_review_saves_a_brightness_edit_without_changing_the_source(
    tmp_path: Path, inherit: bool
) -> None:
    source = tmp_path / 'original.toml'
    original = 'brightness = 145\n'
    source.write_text(original)
    value = project.create(
        tmp_path, 'Rehearsal', 'mc6-pro', sources=[Path(source.name)]
    )
    target = controller_directory(value.controller) / 'target.toml'
    inputs, overrides = project.source_inputs(tmp_path, value, target)
    host = compile_inputs(inputs, overrides=overrides).setups['default']
    raw = setup_sync.canonical(host)
    brightness = Value(present=True, value=raw['brightness'])
    change = Change(
        setup='default',
        path=['brightness'],
        base=brightness,
        host=brightness,
        pedal=Value(present=True, value=83),
        choice=Choice.pedal,
        setting_override='inherit' if inherit else 'set',
        setting_field=0,
    )
    review = Review(
        root=tmp_path,
        recipe=inputs,
        baseline='',
        sources=[],
        host={'default': digest(host)},
        pedal={},
        changes=[change],
    )
    manifest = tmp_path / 'state/state.toml'
    files = project_sync.project_documents(tmp_path, value, review)
    manifest.write_bytes(files[manifest])
    assert source.read_text() == original
    value = project.load(tmp_path)
    inputs, overrides = project.source_inputs(tmp_path, value, target)
    edited = compile_inputs(inputs, overrides=overrides).setups['default']
    assert bool(device_settings.override_mask(edited) & 1) is (not inherit)
    assert project.current_settings(tmp_path, value).brightness == (
        192 if inherit else 83
    )
    promoted = tmp_path / 'setup' / 'adjustments.toml'
    project.promote_changes(tmp_path, value.current, promoted)
    value = project.load(tmp_path)
    assert project.current_settings(tmp_path, value).brightness == (
        192 if inherit else 83
    )


def test_project_undo_and_save_to_file_preserve_the_original_source(
    tmp_path: Path,
) -> None:
    source = tmp_path / 'my=setup.toml'
    original = '[scrolling]\nhorizontal_duration = "75 ms"\n'
    source.write_text(original)
    value = project.create(
        tmp_path, 'Rehearsal', 'mc6-pro', sources=[Path(source.name)]
    )
    key = value.current
    manifest = Path(project.PROJECT_FILE)
    project_history.record(
        tmp_path, 'Create default setup', [manifest, Path(source.name)]
    )
    value = project.set_scroll_duration(tmp_path, key, '250 ms')
    project_history.record(tmp_path, 'Set scroll time to 250 ms', [manifest])
    assert (
        project.current_settings(tmp_path, value).scrolling.horizontal_duration == 0.25
    )
    current = value.setup[key]
    original_setup, subject = project_history.prior_setup(tmp_path, key, current)
    assert subject == 'Create default setup'
    undone = project.save_changes(tmp_path, key, original_setup.edits, previous=current)
    assert (
        project.current_settings(tmp_path, undone).scrolling.horizontal_duration
        == 0.075
    )
    project.set_scroll_duration(tmp_path, key, '300 ms')
    destination = tmp_path / 'setup' / 'scrolling.toml'
    project.promote_changes(tmp_path, key, destination)
    promoted = project.load(tmp_path)
    assert not promoted.setup[key].edits
    assert promoted.setup[key].configs[-1] == destination.relative_to(tmp_path)
    assert (
        project.current_settings(tmp_path, promoted).scrolling.horizontal_duration
        == 0.3
    )
    assert source.read_text() == original


def test_project_song_library_compiles_for_preview_and_pedal(tmp_path: Path) -> None:
    project.create(tmp_path, 'Rehearsal', 'mc6-pro')
    project.add_setup(tmp_path, 'default')
    target = backups.read_target(controller_directory('mc6-pro') / 'target.toml')
    project_songs.add_song(tmp_path, 'First Light', ['Piano', 'Flute', 'Piano'], target)
    project_songs.add_setlist(tmp_path, 'Evening', ['First Light'], target)
    storage = tmp_path / 'preview'
    (storage / 'cntrl').mkdir(parents=True)
    record = project_songs.prepare(tmp_path, target, storage)
    assert record is not None
    assert record.startswith(b'CSG8') and record.endswith(b'DONE')
    library = songs.decode(record[24:-4])
    assert len(library.songs[0].patches) == 3
    assert library.setlists[0].songs == ['First Light']


def test_project_song_preserves_values_used_by_linked_patches(tmp_path: Path) -> None:
    project.create(tmp_path, 'Rehearsal', 'mc6-pro')
    project.add_setup(tmp_path, 'default')
    state = project.load(tmp_path)
    source = tmp_path / state.setup['default'].configs[0]
    with source.open('a') as file:
        file.write(
            '\n[values.saved]\ninitial = 80\nminimum = 0\nmaximum = 127\n'
            '\n[values.unused]\ninitial = false\n'
            '\n[patches.remember]\noperation = "set"\ntarget = "saved"\nvalue = 70\n'
        )
    target = backups.read_target(controller_directory('mc6-pro') / 'target.toml')
    project_songs.add_song(tmp_path, 'Solo', ['remember'], target)
    library = project_songs.load(tmp_path)
    assert list(library.values) == ['saved']
    restored = songs.decode(project_songs.encode(tmp_path, library, target))
    assert restored.values == library.values
    assert restored.patches['remember'] == {
        'operation': 'set',
        'target': 'saved',
        'value': 70,
    }


def test_project_reviews_file_edits_before_promoting_changes(tmp_path: Path) -> None:
    source = tmp_path / 'show.toml'
    source.write_text('[scrolling]\nhorizontal_duration = "75 ms" # rehearsal\n')
    value = project.create(
        tmp_path, 'Rehearsal', 'mc6-pro', sources=[Path(source.name)]
    )
    key = value.current
    value = project.set_scroll_duration(tmp_path, key, '250 ms')
    source.write_text(source.read_text().replace('75 ms', '125 ms'))
    with pytest.raises(project.FileChanges) as caught:
        project.current_settings(tmp_path, value)
    field = 'scrolling.horizontal_duration'
    assert caught.value.values[field].value == 0.125
    value = project.resolve_file_changes(tmp_path, key, caught.value.values, set())
    assert (
        project.current_settings(tmp_path, value).scrolling.horizontal_duration == 0.25
    )
    assert project.source_consumers(tmp_path, source) == ['default']
    project.promote_into_source(tmp_path, key, source)
    promoted = project.load(tmp_path)
    assert not promoted.setup[key].edits
    assert (
        project.current_settings(tmp_path, promoted).scrolling.horizontal_duration
        == 0.25
    )
    assert '# rehearsal' in source.read_text()


def test_empty_state_and_local_selection(tmp_path: Path) -> None:
    created = project.create(tmp_path, 'Show', 'mc6-pro')
    default = tmp_path / 'state/state.toml'
    assert not created.setup and default.read_bytes() == b''
    local = tmp_path / 'alternate.toml'
    local.touch()
    pointer = tmp_path / 'state/file.txt'
    pointer.write_text('alternate.toml\n')
    project.add_setup(tmp_path, 'Live')
    pointer.write_text(str(local))
    assert project.load(tmp_path).current == 'Live'
    assert default.read_bytes() == b''
    pointer.write_text('missing.toml')
    with pytest.raises(project.ProjectError, match='missing.toml'):
        project.load(tmp_path)
    assert not (tmp_path / 'missing.toml').exists()


def test_shared_instruments_and_sparse_edits(tmp_path: Path) -> None:
    project.create(tmp_path, 'Show', 'mc6-pro')
    (tmp_path / 'live.toml').write_text('[instruments.keys]\noutput="din"\nchannel=1\n')
    (tmp_path / 'other.toml').write_text('brightness=80\n')
    (tmp_path / 'device.toml').write_text('format=4\nlanguage="en"\n')
    (tmp_path / 'songs.toml').write_text(
        '[[songs]]\nname="Opening"\npatches=["Piano"]\n'
    )
    project.update_state(tmp_path, Section.setup, configs=[Path('live.toml')])
    project.update_state(
        tmp_path, Section.setup, configs=[Path('other.toml')], name='Other'
    )
    project.update_state(tmp_path, Section.device, configs=[Path('device.toml')])
    project.update_state(tmp_path, Section.song, configs=[Path('songs.toml')])
    project.edit_field(tmp_path, Section.instr, 'keys.channel', '2')
    project.edit_field(
        tmp_path, Section.song, 'setlists.Show', '{name="Show",songs=["Opening"]}'
    )
    project.edit_field(tmp_path, Section.device, 'language', '"fr"')
    project.edit_field(tmp_path, Section.setup, 'brightness', '105')
    saved = tomlkit.parse((tmp_path / 'state/state.toml').read_text()).unwrap()
    assert saved['setup']['Other'] == {
        'configs': ['other.toml'],
        'edits': {'brightness': 105},
    }
    assert saved['instr'] == {'edits': {'keys.channel': 2}}
    assert saved['device'] == {'configs': ['device.toml'], 'edits': {'language': 'fr'}}
    assert 'Piano' not in str(saved)
    for name in ['live', 'Other']:
        project.select(tmp_path, name)
        value = project.load(tmp_path)
        assert project.current_settings(tmp_path, value).instruments['keys'] == {
            'channel': 2,
            'output': 'din',
        }
        assert project.device_document(tmp_path, value)['language'] == 'fr'
        assert project_songs.load(tmp_path).setlists[0].songs == ['Opening']
    (tmp_path / 'live.toml').write_text('[instruments.keys]\noutput="usb"\nchannel=1\n')
    assert project.current_settings(tmp_path, project.load(tmp_path)).instruments[
        'keys'
    ] == {'channel': 2, 'output': 'usb'}


def test_instrument_conflict_preserves_saved_state(tmp_path: Path) -> None:
    project.create(tmp_path, 'Show', 'mc6-pro')
    for i, name in enumerate(['first', 'second'], 1):
        (tmp_path / f'{name}.toml').write_text(
            f'[instruments.keys]\noutput="din"\nchannel={i}\n'
        )
    before = project.update_state(tmp_path, Section.instr, configs=[Path('first.toml')])
    with pytest.raises(
        project.ProjectError, match=r'first.toml.*second.toml.*keys.channel'
    ):
        project.update_state(tmp_path, Section.setup, configs=[Path('second.toml')])
    assert project.load(tmp_path) == before


def test_pedal_song_and_device_edits_go_to_selected_state(tmp_path: Path) -> None:
    project.create(tmp_path, 'Show', 'mc6-pro')
    project.add_setup(tmp_path, 'Live')
    target_path = controller_directory('mc6-pro') / 'target.toml'
    target = backups.read_target(target_path)
    project_songs.add_song(tmp_path, 'Learned', ['Piano'], target)
    pedal = songs.decode(
        project_songs.encode(tmp_path, project_songs.load(tmp_path), target)
    )
    path = tmp_path / 'state/state.toml'
    other = tmp_path / 'state/other.toml'
    original = path.read_bytes()
    other.write_text('[setup.Live]\nconfigs=["setup/Live.toml"]\n')
    (tmp_path / 'state/file.txt').write_text('state/other.toml')
    with pytest.raises(project.ProjectError, match='selected setup'):
        project.load(tmp_path)
    other.write_text('current="Live"\n[setup.Live]\nconfigs=["setup/Live.toml"]\n')
    value = project.load(tmp_path)
    inputs, overrides = project.source_inputs(tmp_path, value, target_path)
    host = compile_inputs(inputs, overrides=overrides).setups['Live']
    changes = project_sync.song_changes(project_songs.load(tmp_path), pedal)
    assert ['songs', 'Learned'] in [c.path for c in changes]
    assert changes[0].choice == Choice.unresolved
    changes.append(
        Change(
            setup='device-global',
            scope='device-global',
            path=['language'],
            base=Value(),
            host=Value(),
            pedal=Value(present=True, value='fr'),
            choice=Choice.pedal,
        )
    )
    review = Review(
        root=tmp_path,
        recipe=inputs,
        baseline='',
        sources=[],
        host={'Live': digest(host)},
        pedal={},
        changes=[c.model_copy(update={'choice': Choice.pedal}) for c in changes],
    )
    documents = project_sync.project_documents(tmp_path, value, review)
    assert list(documents) == [other]
    other.write_bytes(documents[other])
    assert project_songs.load(tmp_path).songs[0].name == 'Learned'
    assert project.load(tmp_path).device.edits == {'language': 'fr'}
    assert path.read_bytes() == original
    assert not (tmp_path / 'device-globals.toml').exists()
    assert not (tmp_path / 'song/library.toml').exists()


def test_documented_project_commands_compile_shared_instruments(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    guide = (Path(__file__).resolve().parents[1] / 'doc/state.md').read_text()
    source = tmp_path / 'keys.toml'
    source.write_text(guide.split('```toml\n')[1].split('```')[0])
    for command in guide.split('```sh\n')[1].split('```')[0].splitlines():
        monkeypatch.setattr('sys.argv', command.split())
        cli.main()
    path = tmp_path / 'state/state.toml'
    assert tomlkit.parse(path.read_text()) == tomlkit.parse(
        guide.split('```toml\n')[2].split('```')[0]
    )
    (tmp_path / 'second.toml').write_text('brightness = 99\n')
    project.update_state(
        tmp_path, Section.setup, configs=[Path('second.toml')], name='Second'
    )
    for name in ['Live', 'Second']:
        value = project.select(tmp_path, name)
        inputs, overrides = project.source_inputs(
            tmp_path, value, controller_directory(value.controller) / 'target.toml'
        )
        data = compile_inputs(inputs, overrides=overrides).setups[name]
        assert setup_sync.canonical(data)['instruments']['keys']['channel'] == 2


def test_pedal_instrument_edit_applies_to_both_setups(tmp_path: Path) -> None:
    project.create(tmp_path, 'Show', 'mc6-pro')
    project.add_setup(tmp_path, 'Live')
    value = project.add_setup(tmp_path, 'Rehearsal')
    target = controller_directory(value.controller) / 'target.toml'
    inputs, overrides = project.state_inputs(tmp_path, value, target)
    hosts = compile_inputs(inputs, overrides=overrides).setups
    old = Value(present=True, value=1)
    change = Change(
        setup=value.current,
        path=['instruments', 'keys', 'channel'],
        base=old,
        host=old,
        pedal=Value(present=True, value=7),
        choice=Choice.pedal,
    )
    review = Review(
        root=tmp_path,
        recipe=inputs,
        baseline='',
        sources=[],
        host={n: digest(data) for n, data in hosts.items()},
        pedal={},
        changes=[change],
    )
    conflict = change.model_copy(
        update={'setup': 'Live', 'pedal': Value(present=True, value=8)}
    )
    with pytest.raises(project_sync.SyncError, match='Conflicting pedal edits'):
        project_sync.project_documents(
            tmp_path, value, review.model_copy(update={'changes': [change, conflict]})
        )
    for path, data in project_sync.project_documents(tmp_path, value, review).items():
        path.write_bytes(data)
    saved = project.select(tmp_path, 'Live')
    assert saved.instr.edits == {'keys.channel': 7}
    assert project.current_settings(tmp_path, saved).instruments['keys']['channel'] == 7
    assert not saved.setup['Rehearsal'].edits


def test_cli_edits_one_controller_mapping_and_keeps_other_mappings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    project.create(tmp_path, 'Show', 'mc6-pro')
    source = tmp_path / 'keys.toml'
    config = '[instruments.keys]\noutput = "din"\nchannel = 1\n'
    controllers = '[instruments.keys.controllers]\nvolume = 11\n'
    source.write_text(config + controllers + 'expression = 21\n')
    project.update_state(
        tmp_path, Section.setup, configs=[Path('keys.toml')], name='Live'
    )
    project.edit_field(tmp_path, Section.instr, 'keys.channel', '2')

    def edit_controller(value: str) -> None:
        monkeypatch.setattr(
            'sys.argv',
            ['cntrl', '--offline', 'instr.keys.controllers.volume', '=', value],
        )
        cli.main()

    edit_controller('7')
    assert source.read_text() == config + controllers + 'expression = 21\n'
    source.write_text(config + controllers + 'expression = 21\npan = 10\n')
    saved = project.load(tmp_path)
    instrument = project.current_settings(tmp_path, saved).instruments['keys']
    assert instrument['channel'] == 2
    assert instrument['controllers'] == {'volume': 7, 'expression': 21, 'pan': 10}

    state_path = project.state_file(tmp_path)
    before = state_path.read_bytes()
    with pytest.raises(SystemExit, match='127'):
        edit_controller('128')
    assert state_path.read_bytes() == before

    project.edit_field(tmp_path, Section.instr, 'keys.controllers', '{ volume = 8 }')
    saved = project.load(tmp_path)
    instrument = project.current_settings(tmp_path, saved).instruments['keys']
    assert instrument['controllers'] == {'volume': 8}
