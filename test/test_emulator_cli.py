"""The short emulator invocation selects one source of controller geometry."""

from collections.abc import Callable
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock

import pytest
import tyro

from cntrl import crashes
from cntrl.browser import cli, transport
from cntrl.browser.cli import compile_to_file
from cntrl.emulator import mirror
from cntrl.emulator.cli import Emulate, emulate, prepare
from cntrl.emulator.errors import EmulatorError
from cntrl.emulator.layout import EmulatorLayout
from cntrl.emulator.replay import Scenario


def test_short_invocation_parses_the_setup_as_a_positional_argument() -> None:
    command = tyro.cli(Emulate, args=['performance.toml', '--controller', 'example'])
    assert command.setup == Path('performance.toml')
    assert command.controller == 'example'
    assert command.storage is None
    assert command.caret_blink_interval == 500


def test_packaged_emulator_must_match_installed_revision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    command = Emulate(setup=tmp_path / 'show.toml', storage=tmp_path)
    (tmp_path / 'target_capabilities.h').write_text('profile')
    executable = tmp_path / 'emulator'
    executable.touch()
    monkeypatch.setattr(
        'cntrl.emulator.cli.prepare',
        Mock(return_value=(None, None, tmp_path / 'setup.bin', tmp_path)),
    )
    monkeypatch.setattr(
        'cntrl.emulator.cli.bundled_profile', Mock(return_value=tmp_path)
    )
    monkeypatch.setattr('cntrl.emulator.cli.header', Mock(return_value='profile'))
    monkeypatch.setattr(crashes, 'installed_ref', lambda: 'a' * 40)
    monkeypatch.setattr(crashes, 'native_emulator_ref', '')
    probe = Mock(side_effect=[Mock(stdout=b'aaaaaaa\n'), Mock(stdout=b'bbbbbbb\n')])
    monkeypatch.setattr('cntrl.emulator.native_revision.subprocess.run', probe)
    session = Mock(return_value=nullcontext(Mock()))
    monkeypatch.setattr('cntrl.emulator.cli.Session', session)
    monkeypatch.setattr(
        'cntrl.emulator.gui.run_window', Mock(side_effect=[True, False])
    )
    with pytest.raises(EmulatorError, match='bbbbbbb.*expected aaaaaaa'):
        emulate(command, compile_to_file)
    assert probe.call_args.args[0] == [str(executable.resolve()), '--build-gitref']
    session.assert_called_once()


def test_caret_period_accepts_a_duration_with_units() -> None:
    command = tyro.cli(
        Emulate,
        args=[
            'setup.toml',
            '--controller',
            'example',
            '--caret-blink-period',
            '750 ms',
        ],
    )
    assert command.caret_blink_interval == 375


@pytest.mark.parametrize(
    'selection',
    [
        {'layout': Path('layout.toml')},
        {'target': Path('target.toml')},
        {'controller': 'example', 'target': Path('target.toml')},
    ],
)
def test_incomplete_or_conflicting_profile_choices_are_rejected(
    selection: dict[str, object],
) -> None:
    with pytest.raises(ValueError, match='--layout and --target'):
        Emulate.model_validate({'setup': 'setup.toml', **selection})


def test_unknown_profile_does_not_create_a_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ValueError, match='unknown emulator controller'):
        prepare(
            Emulate(setup=Path('unused.toml'), controller='missing'), compile_to_file
        )
    assert not (tmp_path / '.cntrl-emulator').exists()


@pytest.mark.parametrize('load', [EmulatorLayout.load, Scenario.load])
def test_invalid_emulator_input_names_its_file(
    tmp_path: Path,
    load: Callable[[Path], EmulatorLayout | Scenario],
) -> None:
    path = tmp_path / 'input.toml'
    path.write_text('[invalid')
    with pytest.raises(EmulatorError, match='input.toml'):
        load(path)


@pytest.mark.parametrize('error_type', [ValueError, OSError])
def test_emulator_cli_preserves_unexpected_failures(
    monkeypatch: pytest.MonkeyPatch, error_type: type[Exception]
) -> None:
    failure = error_type('unexpected emulator failure')
    monkeypatch.setattr(cli, 'emulate', Mock(side_effect=failure))
    monkeypatch.setattr(
        'sys.argv', ['cntrl', 'emulate', 'setup.toml', '--controller', 'mc6-pro']
    )
    with pytest.raises(error_type) as caught:
        cli.main()
    assert caught.value is failure


def test_mirror_preserves_unexpected_host_file_failures(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    failure = FileNotFoundError('unexpected host file missing')
    client = Mock(spec=transport.SetupClient)
    client.request.return_value = 'CNTRL MIRROR 1'
    client.download_state.side_effect = failure
    path = '/cntrl/setups/bundle/0.bin'
    monkeypatch.setattr(
        mirror, 'storage_manifest', Mock(return_value={path: (path, 12)})
    )
    with pytest.raises(FileNotFoundError) as caught:
        mirror.capture(client, tmp_path, 'CNTRL READY')
    assert caught.value is failure


def test_replay_accepts_multiline_inline_events_with_durations(tmp_path: Path) -> None:
    scenario = tmp_path / 'take.toml'
    scenario.write_text(
        "until = '1 s'\nevents = [{\n"
        "at = '20 ms', kind = 'button', target = 'a', value = 1,\n}]\n"
    )
    (event,) = Scenario.load(scenario).events
    assert event.at == 0.02 and event.target == 'a' and event.value == 1


def test_preview_preserves_a_large_saved_movie_with_a_different_tail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    storage = tmp_path / 'session'
    setup = tmp_path / 'setup.bin'
    original = tmp_path / 'movies' / '12345678.cnsa'
    saved = storage / 'cntrl/movies' / original.name
    original.parent.mkdir()
    saved.parent.mkdir(parents=True)
    prefix = bytes(1024 * 1024)
    original.write_bytes(prefix + b'A')
    saved.write_bytes(prefix + b'B')
    command = Emulate(setup=setup, storage=storage)
    monkeypatch.setattr(
        'cntrl.emulator.cli.prepare', Mock(return_value=(None, None, setup, storage))
    )
    with pytest.raises(EmulatorError, match='asset differs'):
        emulate(command, compile_to_file)
    assert saved.read_bytes() == prefix + b'B'
