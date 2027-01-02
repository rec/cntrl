"""Exercise path syntax through the CLI and the project's persisted State."""

import sys
from collections.abc import Callable
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock

import pytest
import tomlkit

from cntrl.browser import (
    cli,
    devices,
    global_config,
    global_overlay,
    project,
    project_cli,
    project_copy,
    project_history,
    project_songs,
    transport,
)
from cntrl.browser.assignment import match_name, parse


@pytest.fixture
def show(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(global_config, 'user_path', lambda: tmp_path / 'global.toml')
    monkeypatch.setattr(devices, 'connected', lambda: [])
    project.create(tmp_path, 'Show', 'mc6-pro')
    project.add_setup(tmp_path, 'Live')
    project.add_setup(tmp_path, 'Friday Set')
    return tmp_path


def invoke(monkeypatch: pytest.MonkeyPatch, *args: str) -> None:
    monkeypatch.setattr(sys, 'argv', ['cntrl', *args])
    cli.main()


@pytest.mark.parametrize(
    'args',
    [
        ['setup.current=live'],
        ['setup.current', '=', 'live'],
        ['setup.current=', 'live'],
        ['setup.current', '=live'],
    ],
)
def test_select(show: Path, monkeypatch: pytest.MonkeyPatch, args: list[str]) -> None:
    invoke(monkeypatch, *args)
    assert project.load(show).current == 'Live'


def test_named_values_keep_definition_bounds_and_other_entries(
    show: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    invoke(
        monkeypatch,
        'setup.current.values.Saved',
        '=',
        '{initial=80,minimum=0,maximum=127}',
    )
    invoke(monkeypatch, 'setup.current.values.solo={initial=false}')
    invoke(monkeypatch, 'setup.current.values.saved.initial=95')
    settings = project.current_settings(show, project.load(show))
    assert settings.values['Saved'].initial == 95
    assert settings.values['Saved'].maximum == 127
    assert settings.values['solo'].initial is False
    before = project.state_file(show).read_bytes()
    with pytest.raises(SystemExit):
        invoke(monkeypatch, 'setup.current.values.Saved.initial=128')
    assert project.state_file(show).read_bytes() == before
    invoke(monkeypatch, 'setup.current.values-=solo')
    assert list(project.current_settings(show, project.load(show)).values) == ['Saved']


def test_create_edit_and_remove_setup(
    show: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    invoke(monkeypatch, '--offline', 'setup.Encore={brightness=100}')
    assert capsys.readouterr().out == 'Encore\n'
    value = project.load(show)
    assert value.setup['Encore'].configs == []
    assert value.current == 'Encore'
    invoke(monkeypatch, '--offline', 'setup.Encore.brightness=145')
    assert project.current_settings(show, project.load(show)).brightness == 145
    invoke(monkeypatch, '--offline', 'setup', '-=', 'Encore')
    value = project.load(show)
    assert value.current == 'Friday Set'
    assert 'Encore' not in value.setup


def test_removing_last_setup_requires_moving_its_song_patches(
    show: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    invoke(monkeypatch, '--offline', 'song.Intro={patches=["Piano"]}')
    invoke(monkeypatch, '--offline', 'setup-=Friday Set')
    assert project.load(show).current == 'Live'
    before = project.state_file(show).read_bytes()
    with pytest.raises(SystemExit, match='Piano'):
        invoke(monkeypatch, '--offline', 'setup-=Live')
    assert project.state_file(show).read_bytes() == before
    invoke(monkeypatch, '--offline', 'song-=Intro')
    invoke(
        monkeypatch,
        '--offline',
        'song.Signal={patches=[{output="din",channel=1,controller=7,value=100}]}',
    )
    invoke(monkeypatch, '--offline', 'setup-=Live')
    assert project.load(show).current == ''
    assert not project.load(show).setup
    assert project_songs.load(show).songs[0].name == 'Signal'
    assert (show / 'setup/Live.toml').is_file()


def test_empty_setup_can_take_named_entries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(global_config, 'user_path', lambda: tmp_path / 'global.toml')
    project.create(tmp_path, 'Concert', 'mc6-pro')
    invoke(monkeypatch, '--offline', 'setup.Live={}')
    assert project.current_settings(tmp_path, project.load(tmp_path)).patch_lists == {}
    invoke(monkeypatch, '--offline', 'instr.keys={output="din",channel=1}')
    invoke(monkeypatch, '--offline', 'patch.Piano={instrument="keys",program=1}')
    invoke(monkeypatch, '--offline', 'setup.Live.patch_lists.Bass=["Piano"]')
    with pytest.raises(SystemExit, match='uses the default pages'):
        invoke(monkeypatch, '--offline', 'setup.Live.pages.Check={type="status"}')
    invoke(
        monkeypatch,
        '--offline',
        'setup.Live={pages={Check={type="midi-monitor"}},regions={traffic={pages=["Check"]}}}',
    )
    invoke(monkeypatch, '--offline', 'setup.Live.pages.Check={type="status"}')
    settings = project.current_settings(tmp_path, project.load(tmp_path))
    assert settings.patch_lists['Bass'] == ['Piano']
    assert settings.regions['traffic'].pages == ['Check']
    assert settings.pages['Check'].type == 'status'
    before = project.state_file(tmp_path).read_bytes()
    with pytest.raises(SystemExit, match='Piano'):
        invoke(monkeypatch, '--offline', 'patch-=Piano')
    assert project.state_file(tmp_path).read_bytes() == before
    invoke(monkeypatch, '--offline', 'setup.Live.patch_lists-=Bass')
    invoke(monkeypatch, '--offline', 'patch-=Piano')
    assert not project.current_settings(tmp_path, project.load(tmp_path)).patches


def test_add_and_remove_song_and_setlist(
    show: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    invoke(monkeypatch, '--offline', 'song.Intro={patches=["piano","Flute"]}')
    invoke(monkeypatch, '--offline', 'setlist.Show={songs=["intro"]}')
    library = project_songs.load(show)
    assert library.songs[0].patches[0]['patch'] == 'Piano'
    assert library.setlists[0].songs == ['Intro']
    before = project.state_file(show).read_bytes()
    with pytest.raises(SystemExit, match='Intro'):
        invoke(monkeypatch, '--offline', 'song-=Intro')
    assert project.state_file(show).read_bytes() == before
    invoke(monkeypatch, '--offline', 'setlist-=Show')
    invoke(monkeypatch, '--offline', 'song-=Intro')
    assert not project_songs.load(show).songs


def test_relative_selection_wraps(show: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    invoke(monkeypatch, '--offline', 'setup.current', '-=', '1')
    assert project.load(show).current == 'Live'
    invoke(monkeypatch, '--offline', 'setup.current+=1')
    assert project.load(show).current == 'Friday Set'
    with pytest.raises(SystemExit, match='Move one setup'):
        invoke(monkeypatch, '--offline', 'setup.current+=2')
    assert project.load(show).current == 'Friday Set'


def test_relative_selection_outside_project_is_atomic(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(global_config, 'user_path', lambda: tmp_path / 'global.toml')
    client = Mock()
    client.current.return_value = 'Live'
    monkeypatch.setattr(transport, 'SerialConnection', nullcontext)
    monkeypatch.setattr(transport, 'SetupClient', lambda connection: client)
    invoke(monkeypatch, 'setup.current-=1', '--port', 'unused')
    client.ok.assert_called_once_with('CNTRL SETUP BACKWARD')
    client.select.assert_not_called()
    assert capsys.readouterr().out == 'Live\n'


def test_lookup_requires_unique_fallback() -> None:
    names = ['Piano', 'PIANO']
    assert match_name('Piano', names, True) == 'Piano'
    with pytest.raises(project.ProjectError, match='Piano, PIANO'):
        match_name('piano', names, True)
    with pytest.raises(project.ProjectError, match='Unknown'):
        match_name('piano', ['Piano'], False)


def test_help_lists_paths_and_retained_project_commands(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(devices, 'connected', lambda: pytest.fail('USB discovery'))
    with pytest.raises(SystemExit) as result:
        invoke(monkeypatch, 'project', '--help')
    assert result.value.code == 0
    output = capsys.readouterr().out
    assert 'project.configs.setup.NAME += FILE' in output
    assert all(verb in output for verb in ['create', 'save-changes', 'copy', 'sync'])
    with pytest.raises(SystemExit) as result:
        invoke(monkeypatch, '--help')
    assert result.value.code == 0
    assert 'instr.keys.controllers' in capsys.readouterr().out


def test_path_and_value_are_separate() -> None:
    request = parse(['--folder', 'a=b', 'patch."piano.1".label=foo=bar'])
    assert request and request.path == ['patch', 'piano.1', 'label']
    assert request.value == 'foo=bar'
    assert request.folder == Path('a=b')
    assert parse(['compile', 'a=b']) is None
    for args in [
        ['setup.current='],
        ['device..language'],
        ['instr.keys.channel=1', 'more'],
    ]:
        with pytest.raises(project.ProjectError):
            parse(args)


def test_query_selection_and_duration(
    show: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    before = project.state_file(show).read_bytes()
    invoke(monkeypatch, 'setup.current')
    assert capsys.readouterr().out == 'Friday Set\n'
    invoke(monkeypatch, 'setup.live.scrolling.horizontal_duration')
    assert capsys.readouterr().out == '500 ms\n'
    assert project.state_file(show).read_bytes() == before
    (show / 'global.toml').write_text('case_friendly = false\n')
    with pytest.raises(SystemExit, match='Unknown'):
        invoke(monkeypatch, 'setup.live.brightness')
    invoke(monkeypatch, 'setup.Live.brightness')
    assert capsys.readouterr().out == '192\n'


def test_edit_and_read_properties(
    show: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def read(*args: str) -> str:
        invoke(monkeypatch, *args)
        return capsys.readouterr().out

    assert read('setup.live.scrolling.horizontal_duration=250 ms') == '250 ms\n'
    assert read('setup.current') == 'Friday Set\n'
    assert read('setup."Friday Set".brightness=123') == '123\n'
    assert read('setup.current.brightness') == '123\n'
    assert read('instr.KEYS.controllers.Volume=7') == '7\n'
    assert read('instr.keys.controllers.volume=9') == '9\n'
    assert tomlkit.parse(read('instr.keys.controllers')) == {'Volume': 9}
    assert read('device.language=fr') == 'fr\n'
    assert read('device.language=inherit') == 'inherit\n'
    assert read('device.brightness=145') == '145\n'
    assert read('device.scrolling.horizontal_duration=250 ms') == '250 ms\n'
    assert read('patch.piano.program=7') == '7\n'
    assert read('setup.Live.patches.Piano.program') == '7\n'
    assert read('setup.current.patches.Piano.program') == '7\n'
    assert read('setup.current.switch.A=piano') == 'Piano\n'
    assert read('setup.current.switch.A') == 'Piano\n'
    assert read('setup.current.switch.A=["Flute","Piano"]') == '["Flute", "Piano"]\n'
    assert tomlkit.parse(read('setup."Friday Set"'))['brightness'] == 123
    assert tomlkit.parse(read('device'))['brightness'] == 145


def test_configs_and_library(
    show: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (show / 'extra.toml').write_text('brightness = 77\n')
    invoke(monkeypatch, 'project.configs.setup.live', '+=', 'extra.toml')
    assert capsys.readouterr().out == '["setup/Live.toml", "extra.toml"]\n'
    invoke(monkeypatch, 'project.configs.setup.current')
    assert capsys.readouterr().out == '["setup/Live.toml", "extra.toml"]\n'
    target = project_cli.preview_target(show, project.load(show))
    project_songs.add_song(show, 'One', ['Piano', 'Flute'], target)
    project_songs.add_setlist(show, 'Main', ['One'], target)
    invoke(monkeypatch, 'setlist.main.songs=["one","One"]')
    invoke(monkeypatch, 'song.one.patches=["flute","piano"]')
    library = project_songs.load(show)
    assert library.setlists[0].songs == ['One', 'One']
    assert library.songs[0].patches[0]['patch'] == 'Flute'


def test_rejected_edits_are_atomic(show: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    invoke(monkeypatch, 'device.language=fr')
    before = project.state_file(show).read_bytes()
    revisions = project_history.revisions(show)
    for args in [
        ['setup.current=missing'],
        ['instr.keys.controllers.volume=128'],
        ['project.name=New'],
        ['setup.current.switch.A=[]'],
        ['project', 'scroll', '250 ms'],
        ['--port', 'missing', 'device.brightness=160'],
        ['--offline', 'device.status'],
        ['--offline', '--port', 'bad', 'setup'],
        ['project.configs.setup.Live+=setup/Live.toml'],
        ['patch.Piano.program=129'],
    ]:
        with pytest.raises(SystemExit):
            invoke(monkeypatch, *args)
    assert project.state_file(show).read_bytes() == before
    assert project_history.revisions(show) == revisions


def test_choose_port_and_offline(show: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(devices, 'connected', lambda: pytest.fail('USB discovery'))
    invoke(monkeypatch, '--offline', 'device.language=fr')
    invoke(monkeypatch, 'device.language')
    invoke(monkeypatch, 'device.status', '--help')
    pedals = [devices.Device(port=Path(n), name='CNTRL') for n in ('a', 'b')]
    monkeypatch.setattr(devices, 'connected', lambda: pedals)
    with pytest.raises(SystemExit, match='Multiple'):
        invoke(monkeypatch, 'device.language=de')

    def transfer(
        folder: Path,
        port: Path,
        confirm: object,
        *,
        assignment: tuple[project.Project, project.Project],
        on_saved: Callable[[], None],
        confirm_changes: bool,
    ) -> str:
        assert port == Path('b')
        assert not confirm_changes
        previous, changed = assignment
        assert project.load(folder) == previous
        assert project.device_document(folder, changed)['language'] == 'de'
        changed.save(folder)
        on_saved()
        return 'Verified'

    monkeypatch.setattr(project_copy, 'copy', transfer)
    invoke(monkeypatch, '--port=b', 'device.language=de')
    assert project.device_document(show, project.load(show))['language'] == 'de'


def test_pedal_preferences_outside_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(global_config, 'user_path', lambda: tmp_path / 'global.toml')
    client = Mock()
    blank = global_overlay.Overlay()
    bright = global_overlay.Overlay(values={0: 160})
    client.global_settings.side_effect = [blank, bright, bright, blank]
    monkeypatch.setattr(transport, 'SerialConnection', nullcontext)
    monkeypatch.setattr(transport, 'SetupClient', lambda connection: client)
    invoke(monkeypatch, 'device.brightness=160', '--port', 'unused')
    client.set_global.assert_called_once_with(0, 160)
    assert capsys.readouterr().out == '160\n'
    invoke(monkeypatch, 'device.brightness=inherit', '--port', 'unused')
    client.clear_global.assert_called_once_with(0)
    assert capsys.readouterr().out == 'inherit\n'


def test_reserved_and_ambiguous_names(
    show: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = project.state_file(show).read_bytes()
    for name in ['Current', 'bad=name']:
        with pytest.raises(project.ProjectError):
            project.add_setup(show, name)
    source = show / 'setup/Live.toml'
    with source.open('a') as stream:
        stream.write('\n[patches.PIANO]\ninstrument="keys"\nprogram=3\n')
    for key in ['patch.piano.program', 'patch.piano.program=7']:
        with pytest.raises(SystemExit, match='Ambiguous'):
            invoke(monkeypatch, key)
    assert project.state_file(show).read_bytes() == before
    (show / 'global.toml').write_text('case_friendly = false\n')
    with pytest.raises(SystemExit, match='Unknown'):
        invoke(monkeypatch, 'setup.current=live')
    assert project.state_file(show).read_bytes() == before


def test_replacing_scrolling_supersedes_a_saved_duration(
    show: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    invoke(monkeypatch, 'setup.current.scrolling.horizontal_duration=250 ms')
    invoke(monkeypatch, 'setup.current.scrolling={horizontal_duration="750 ms"}')
    capsys.readouterr()
    invoke(monkeypatch, 'setup.current.scrolling.horizontal_duration')
    assert capsys.readouterr().out == '750 ms\n'
    invoke(monkeypatch, 'setup.current.scrolling.vertical_duration=100 ms')
    settings = project.current_settings(show, project.load(show))
    assert settings.scrolling.horizontal_duration == 0.75
    assert settings.scrolling.vertical_duration == 0.1


def test_device_inherit_masks_a_config(
    show: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (show / 'device.toml').write_text('format=4\n[values]\n0=123\n')
    invoke(monkeypatch, 'project.configs.device+=device.toml')
    capsys.readouterr()
    invoke(monkeypatch, 'device.brightness')
    assert capsys.readouterr().out == '123\n'
    invoke(monkeypatch, 'device.brightness=inherit')
    invoke(monkeypatch, 'device.brightness')
    assert capsys.readouterr().out == 'inherit\ninherit\n'
