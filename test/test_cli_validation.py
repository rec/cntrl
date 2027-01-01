"""Validation errors keep actionable details at the cntrl command line."""

import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

from cntrl.browser import cli, devices, transport


@pytest.mark.parametrize(
    'arguments',
    [
        ['setup'],
        ['device.history'],
        ['backup', '--directory', 'saved-setups'],
    ],
)
def test_pedal_commands_discover_a_connected_pedal(
    arguments: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pedal = devices.Device(port=Path('COM11'), name='CNTRL', serial='101')
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(devices, 'connected', lambda: [pedal])
    connect = Mock(side_effect=transport.UsbReplyError('Stopped at USB open'))
    monkeypatch.setattr(transport, 'SerialConnection', connect)
    monkeypatch.setattr(sys, 'argv', ['cntrl', *arguments])

    with pytest.raises(SystemExit, match='Stopped at USB open'):
        cli.main()

    assert connect.call_args.args[0] == pedal.port
    assert connect.call_count == 1


def test_backup_prompts_among_pedals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pedals = [
        devices.Device(port=Path('COM4'), name='CNTRL Stage', serial='101'),
        devices.Device(port=Path('COM11'), name='CNTRL Spare', serial='102'),
    ]
    monkeypatch.setattr(devices, 'connected', lambda: pedals)
    monkeypatch.setattr(sys.stdin, 'isatty', lambda: True)
    monkeypatch.setattr('builtins.input', lambda: '2')
    connect = Mock(side_effect=transport.UsbReplyError('Stopped at USB open'))
    monkeypatch.setattr(transport, 'SerialConnection', connect)
    monkeypatch.setattr(
        sys, 'argv', ['cntrl', 'backup', '--directory', str(tmp_path / 'backup')]
    )

    with pytest.raises(SystemExit, match='Stopped at USB open'):
        cli.main()

    connect.assert_called_once_with(pedals[1].port, timeout=5)
    output = capsys.readouterr().err
    assert 'CNTRL Stage (101)' in output and 'CNTRL Spare (102)' in output


@pytest.mark.parametrize(
    'arguments',
    [
        ['setup', 'copy', 'live.toml'],
        ['songs', 'copy', 'songs.toml'],
        ['setup', 'del', 'Live', '--yes'],
        ['setup', 'history', 'Live', 'restore', '--revision', '1'],
    ],
)
def test_retired_commands_cannot_trigger_a_state_transfer(
    monkeypatch: pytest.MonkeyPatch, arguments: list[str]
) -> None:
    monkeypatch.setattr(devices, 'connected', lambda: pytest.fail('USB discovery'))
    monkeypatch.setattr(sys, 'argv', ['cntrl', *arguments])
    with pytest.raises(SystemExit) as result:
        cli.main()
    assert result.value.code != 0


def test_bare_cntrl_opens_the_project_window(monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip('PySide6')
    pytest.importorskip('middy')
    from cntrl.emulator import desktop

    calls: list[bool] = []
    monkeypatch.setattr(desktop, 'main', lambda *, from_cli: calls.append(from_cli))
    monkeypatch.setattr(sys, 'argv', ['cntrl'])
    cli.main()
    assert calls == [True]


@pytest.mark.parametrize('flags', [[], ['--verbose'], ['--verbose', '--no-verbose']])
def test_invalid_command_options_show_full_diagnostics_only_when_verbose(
    flags: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        'sys.argv',
        ['/path/to/cntrl', *flags, 'emulate', 'setup.toml', '--port', 'unused'],
    )
    with pytest.raises(SystemExit) as caught:
        cli.main()
    assert caught.value.code == 2
    error = capsys.readouterr().err
    assert 'supply a setup file or --port, not both' in error
    if flags == ['--verbose']:
        assert '1 validation error for Emulate' in error
        assert '[type=value_error,' in error
        assert 'input_type=dict' in error
    else:
        assert 'For full helptext, see cntrl --help' in error
        assert 'Value error,' not in error
        assert 'input_type' not in error
        assert 'pydantic.dev' not in error


@pytest.mark.parametrize('verbose', [False, True])
def test_invalid_restore_names_the_file_and_field(
    verbose: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / 'globals.toml'
    path.write_text('language = 123\n')
    flags = ['--verbose'] if verbose else []
    monkeypatch.setattr('sys.argv', ['cntrl', *flags, 'global', 'restore', str(path)])
    with pytest.raises(SystemExit) as caught:
        cli.main()
    error = str(caught.value)
    assert str(path) in error
    assert 'Input should be a valid string' in error
    assert ('input_value=123' in error) == verbose
    if not verbose:
        assert 'language: Input should be a valid string' in error


@pytest.mark.parametrize('verbose', [False, True])
def test_invalid_target_keeps_all_compiler_diagnostics(
    verbose: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / 'target.toml').write_text('buttons = ["A", "A"]\n')
    (tmp_path / 'setup.toml').write_text('')
    monkeypatch.chdir(tmp_path)
    flags = ['--verbose'] if verbose else []
    monkeypatch.setattr(
        'sys.argv',
        [
            'cntrl',
            *flags,
            'compile',
            'setup.toml',
            '--target',
            'target.toml',
            '--output',
            'setup.bin',
        ],
    )
    with pytest.raises(SystemExit) as caught:
        cli.main()
    error = str(caught.value)
    assert 'Configuration errors' in error
    assert 'input identifiers must be unique printable ASCII without +' in error
    assert ('input_value' in error) == verbose
    if not verbose:
        assert 'target.memory: Field required' in error
        assert 'target.buttons: input identifiers must be unique' in error
