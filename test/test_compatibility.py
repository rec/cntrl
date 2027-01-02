"""Compatibility checks run before a transfer can change the pedal."""

import sys
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, call

import pytest

from cntrl.browser import (
    cli,
    compiler,
    compiler_inputs,
    devices,
    models,
    project,
    transport,
)
from cntrl.browser.binary_format import Kind


@pytest.mark.parametrize(
    ('status', 'formats', 'reason'),
    [
        ('CNTRL READY 47 0 00000000', 'CNTRL FORMAT 32814 1 2 3', 'setup schema 47'),
        ('CNTRL READY 48 0 00000000', 'CNTRL FORMAT 32813 1 2 3', 'storage d45'),
        ('CNTRL READY 48 0 00000000', 'CNTRL FORMAT 32814 1 2', 'no songs'),
        ('CNTRL READY 48 0 00000000', 'CNTRL FORMAT 32814 1 2 3', 'device_globals'),
        ('CNTRL READY bad 0 00000000', 'CNTRL FORMAT 32814 1 2 3', 'setup schema'),
        ('CNTRL READY 48 0 00000000', 'CNTRL FORMAT bad 1', 'Invalid CNTRL FORMAT'),
        (
            'CNTRL READY 48 0 00000000',
            'CNTRL ERROR unknown',
            'Cannot verify CNTRL FORMAT',
        ),
        (
            'CNTRL READY 48 0 00000000 persistent_format=32813',
            'CNTRL FORMAT 32814 1 2 3',
            'disagree',
        ),
    ],
)
def test_project_copy_rejects_incompatible_pedal_before_any_write(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    status: str,
    formats: str,
    reason: str,
) -> None:
    project.create(tmp_path, 'Show', 'mc6-pro')
    monkeypatch.chdir(tmp_path)
    connection = Mock()
    status += ' model=mc6-pro'
    connection.line.side_effect = [status, formats]
    monkeypatch.setattr(
        transport, 'SerialConnection', lambda port: nullcontext(connection)
    )
    monkeypatch.setattr(sys, 'argv', ['cntrl', 'project', 'copy', '--port', 'test'])
    with pytest.raises(SystemExit, match=reason):
        cli.main()
    assert connection.write.call_args_list == [
        call(b'CNTRL STATUS\n'),
        call(b'CNTRL FORMAT\n'),
    ]


@pytest.mark.parametrize(
    'assignment', ['setup.Encore={}', 'song.Intro={patches=["Piano"]}']
)
def test_assignments_reject_old_schema_before_saving_or_uploading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, assignment: str
) -> None:
    monkeypatch.chdir(tmp_path)
    project.create(tmp_path, 'Show', 'mc6-pro')
    project.add_setup(tmp_path, 'Live')
    before = project.state_file(tmp_path).read_bytes()
    pedal = devices.Device(port=Path('test'), name='CNTRL')
    monkeypatch.setattr(devices, 'connected', lambda: [pedal])
    connection = Mock()
    connection.line.side_effect = [
        'CNTRL READY 47 0 00000000 model=mc6-pro',
        'CNTRL FORMAT 32814 1 2 3',
    ]
    monkeypatch.setattr(
        transport, 'SerialConnection', lambda port: nullcontext(connection)
    )
    monkeypatch.setattr(sys, 'argv', ['cntrl', assignment, '--port', 'test'])
    with pytest.raises(SystemExit, match='setup schema 47'):
        cli.main()
    assert project.state_file(tmp_path).read_bytes() == before
    assert connection.write.call_args_list == [
        call(b'CNTRL STATUS\n'),
        call(b'CNTRL FORMAT\n'),
    ]


def test_values_require_support_before_the_first_write() -> None:
    target = models.Target.model_validate(
        compiler_inputs.read_document(
            Path(__file__).parents[1] / 'firmware/test/target.json'
        )
    )
    data = compiler.compile_show(
        {'values': {'solo': {'initial': False}}}, {}, [], target
    )
    connection = Mock()
    connection.line.side_effect = [
        'CNTRL READY 48 0 00000000',
        'CNTRL FORMAT 32814 1 2',
        'CNTRL ERROR unknown',
    ]
    client = transport.SetupClient(connection)
    with pytest.raises(transport.UsbReplyError, match='support for values'):
        client.copy('Live', data, False)
    assert connection.write.call_args_list == [
        call(b'CNTRL STATUS\n'),
        call(b'CNTRL FORMAT\n'),
        call(b'CNTRL VALUES\n'),
    ]


def test_setup_transfer_does_not_need_song_or_device_features() -> None:
    connection = Mock()
    connection.line.side_effect = [
        'CNTRL READY 48 0 00000000 git=0000000',
        'CNTRL FORMAT 32814 1 2',
    ]
    transport.SetupClient(connection).require_transfer(Kind.setup, Kind.bundle)


@pytest.mark.parametrize('recovery', [False, True])
def test_staging_checks_format_without_requiring_a_valid_selection(
    recovery: bool,
) -> None:
    connection = Mock()
    connection.line.side_effect = [
        f'CNTRL DEPLOY 0 0 {int(not recovery)}',
        'CNTRL OK',
        'CNTRL FORMAT 32814 1 2 3',
        'CNTRL FORMAT 32813 1 2 3',
    ]
    client = transport.SetupClient(connection)
    client.begin_deployment(recovery=recovery)
    client.require_transfer(Kind.songs)
    with pytest.raises(transport.UsbReplyError, match='deployment document format'):
        client.require_transfer(Kind.setup)
