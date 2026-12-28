"""Checkout selection and revision reporting through the installed command."""

import os
import sys
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from cntrl import crashes, entrypoint
from cntrl.browser import cli, devices, transport


@pytest.fixture
def checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / 'controller checkout'
    root.mkdir()
    (root / '.git').touch()
    (root / 'pyproject.toml').touch()
    monkeypatch.setattr(sys, 'prefix', str(root / '.venv'))
    origin = SimpleNamespace(
        url=root.as_uri(), dir_info=SimpleNamespace(editable=False)
    )
    monkeypatch.setattr(
        entrypoint, 'distribution', lambda name: SimpleNamespace(origin=origin)
    )
    monkeypatch.chdir(tmp_path)
    return root


@pytest.mark.parametrize(
    ('command', 'module', 'arguments'),
    [
        ('cntrl', 'cntrl.entrypoint', []),
        ('cntrl', 'cntrl.entrypoint', ['project']),
        ('cntrl', 'cntrl.entrypoint', ['emulate', 'My Setup.toml']),
        ('cntrl-desktop', 'cntrl.emulator.desktop', ['-style', 'Fusion']),
    ],
)
def test_bare_command_uses_installed_checkout_and_keeps_project_directory(
    checkout: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    command: str,
    module: str,
    arguments: list[str],
) -> None:
    monkeypatch.setattr(sys, 'argv', [command, *arguments])
    monkeypatch.setenv('UV', 'my-uv')
    monkeypatch.setenv('UV_PROJECT_ENVIRONMENT', str(tmp_path / 'other'))
    launch = Mock(side_effect=SystemExit(3))
    if os.name == 'nt':
        monkeypatch.setattr(entrypoint.subprocess, 'run', launch)
    else:
        monkeypatch.setattr(entrypoint.os, 'execve', launch)
    with pytest.raises(SystemExit) as stopped:
        if command == 'cntrl-desktop':
            entrypoint.launch_desktop()
        else:
            entrypoint.launch()
    assert stopped.value.code == 3
    assert Path.cwd() == tmp_path
    args = launch.call_args.args[0 if os.name == 'nt' else 1]
    assert args[:4] == ['my-uv', 'run', '--project', str(checkout)]
    assert '--locked' in args and '--no-editable' in args
    assert args[args.index('python') :] == [
        'python',
        '-I',
        '-m',
        module,
        *arguments,
    ]
    env = (
        launch.call_args.kwargs['env'] if os.name == 'nt' else launch.call_args.args[2]
    )
    assert env['UV_PROJECT_ENVIRONMENT'] == sys.prefix


def test_standalone_install_ignores_checkout_in_working_directory(
    checkout: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(checkout)
    monkeypatch.setattr(
        entrypoint, 'distribution', lambda name: SimpleNamespace(origin=None)
    )
    run = Mock()
    monkeypatch.setattr(entrypoint, 'main', run)
    monkeypatch.setattr(sys, 'argv', ['cntrl', 'project'])
    entrypoint.launch()
    run.assert_called_once_with()


def test_standalone_desktop_resumes_without_uv(monkeypatch: pytest.MonkeyPatch) -> None:
    desktop = Mock()
    monkeypatch.setitem(sys.modules, 'cntrl.emulator.desktop', desktop)
    monkeypatch.setattr(entrypoint, 'checkout', lambda: None)
    entrypoint.launch_desktop()
    desktop.main.assert_called_once_with()


def test_version_diagnoses_mismatch_without_refresh_or_usb(
    checkout: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(entrypoint, 'install', lambda binary: None)
    monkeypatch.setattr(crashes, 'installed_ref', lambda: 'a' * 40)
    monkeypatch.setattr(crashes, 'checkout_ref', lambda root: 'b' * 40)
    monkeypatch.setattr(devices, 'connected', lambda: pytest.fail('USB discovery'))
    monkeypatch.setattr(sys, 'argv', ['cntrl', '--verbose', 'version', '--local'])
    entrypoint.launch()
    output = capsys.readouterr().out
    assert f'Installed: {"a" * 40}' in output
    assert f'Checkout: {"b" * 40} ({checkout})' in output
    assert 'differs' in output


def test_version_reports_each_pedal_even_if_one_disconnects(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    pedals = [devices.Device(name='CNTRL', port=Path(f'COM{i}')) for i in range(1, 4)]
    monkeypatch.setattr(devices, 'connected', lambda: pedals)
    connection = Mock()
    connection.line.side_effect = [
        'CNTRL READY 48 10 deadbeef model=example git=123abcd '
        'device_globals=1 language=1 name_and_contact=1',
        'CNTRL FORMAT 32814 1 2 3',
        'CNTRL READY 47 10 deadbeef',
        'CNTRL FORMAT 32814 1 2 3',
    ]
    connect = Mock(
        side_effect=[
            transport.UsbConnectionError('unplugged'),
            nullcontext(connection),
            nullcontext(connection),
        ]
    )
    monkeypatch.setattr(transport, 'SerialConnection', connect)
    monkeypatch.setattr(sys, 'argv', ['cntrl', 'version'])
    cli.main()
    output = capsys.readouterr().out
    assert 'COM1]: unavailable (unplugged)' in output
    assert 'COM2]: 123abcd' in output
    assert 'COM3]: unknown' in output
    assert 'State transfer formats: compatible' in output
    assert 'incompatible (setup schema 47, expected 48' in output
    assert connect.call_args_list == [call(p.port, timeout=3) for p in pedals]
    assert (
        connection.write.call_args_list
        == [call(b'CNTRL STATUS\n'), call(b'CNTRL FORMAT\n')] * 2
    )


def test_version_without_pedal_or_checkout(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(entrypoint, 'checkout', lambda: None)
    monkeypatch.setattr(devices, 'connected', lambda: [])
    monkeypatch.setattr(sys, 'argv', ['cntrl', 'version'])
    cli.main()
    output = capsys.readouterr().out
    assert output.startswith('cntrl ')
    assert 'Checkout: none' in output
    assert 'Pedal: none connected' in output
