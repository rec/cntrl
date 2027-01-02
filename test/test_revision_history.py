"""Revision comparisons use editable configuration, not compiled layout records."""

import struct
import sys
from pathlib import Path
from unittest.mock import Mock
from zlib import crc32

import pytest
import tomlkit

from cntrl.browser import (
    cli,
    compiler,
    compiler_inputs,
    device_globals,
    global_overlay,
    history,
    models,
    project_songs,
    resolved,
    songs,
    storage_info,
    transport,
)


def test_comparison_reports_configuration_paths_and_preserves_order() -> None:
    root = Path(__file__).parents[1] / 'firmware/test'
    before = bytes.fromhex((root / 'show.golden').read_text())
    source = tomlkit.parse(resolved.export(before)).unwrap()
    source['brightness'] = 23
    source['patch_lists']['wind'].reverse()
    target = models.Target.model_validate(
        compiler_inputs.read_document(root / 'target.json')
    )
    after = compiler.compile_show(source, {}, [], target)
    first = history.setup_document(before)
    second = history.setup_document(after)
    changes = history.differences(first, second)
    assert any(c.path == 'brightness' and c.after == 23 for c in changes)
    assert any('patch_lists.wind[' in c.path for c in changes)
    assert history.differences(first, first) == []
    source['patch_lists']['wind'].pop()
    shortened = history.setup_document(compiler.compile_show(source, {}, [], target))
    for old, new in ((first, shortened), (shortened, first)):
        changes = history.differences(old, new)
        assert any(
            'patch_lists.wind[' in c.path and (c.before is None or c.after is None)
            for c in changes
        )
        assert all(not c.path.startswith('.') for c in changes)


def test_history_command_accepts_the_documented_positional_action() -> None:
    import tyro

    command = tyro.cli(history.History, args=['save', '--port', '/unused'])
    assert command.action == history.Command.save


@pytest.mark.parametrize(
    ('action', 'options', 'message'),
    [
        ('download', ['--revision', '1'], 'download requires --output'),
        ('restore', [], 'choose --revision'),
        ('save', ['--yes'], 'only for restore'),
        ('clear', ['--revision', '1'], 'does not accept --revision'),
        ('download', ['--revision', '1', '--output', 'setup.bin'], 'FILE.zip'),
        ('save', ['--label', 'bad/name'], 'invalid setup name'),
    ],
)
def test_history_rejects_bad_arguments_before_usb(
    monkeypatch: pytest.MonkeyPatch, action: str, options: list[str], message: str
) -> None:
    connect = Mock(side_effect=AssertionError('unexpected USB open'))
    monkeypatch.setattr(transport, 'SerialConnection', connect)
    monkeypatch.setattr(
        sys,
        'argv',
        ['cntrl', 'history', action, '--port', '/unused', *options],
    )
    with pytest.raises(SystemExit, match=message):
        cli.main()
    connect.assert_not_called()


@pytest.mark.parametrize('error_type', [ValueError, OSError])
def test_history_cli_preserves_unexpected_failures(
    monkeypatch: pytest.MonkeyPatch, error_type: type[Exception]
) -> None:
    failure = error_type('unexpected history failure')
    monkeypatch.setattr(history, 'run', Mock(side_effect=failure))
    monkeypatch.setattr(
        sys,
        'argv',
        ['cntrl', 'history', 'save', '--port', '/unused'],
    )
    with pytest.raises(error_type) as caught:
        cli.main()
    assert caught.value is failure


def test_history_compare_reports_damaged_compiled_setup() -> None:
    with pytest.raises(
        history.HistoryError, match='cannot decode setup for comparison'
    ):
        history.setup_document(b'truncated')


def test_history_compare_preserves_unexpected_decoder_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    failure = ValueError('unexpected setup decoder failure')
    monkeypatch.setattr(resolved, 'export', Mock(side_effect=failure))
    with pytest.raises(ValueError) as caught:
        history.setup_document(b'before')
    assert caught.value is failure


def test_end_of_input_cancels_history_deletion_before_usb(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connect = Mock(side_effect=AssertionError('unexpected USB open'))
    monkeypatch.setattr(transport, 'SerialConnection', connect)
    monkeypatch.setattr(sys.stdin, 'isatty', lambda: True)
    monkeypatch.setattr('builtins.input', Mock(side_effect=EOFError))
    monkeypatch.setattr(
        sys,
        'argv',
        ['cntrl', 'history', 'clear', '--port', '/unused'],
    )
    with pytest.raises(SystemExit, match='Input ended; history deletion cancelled'):
        cli.main()
    connect.assert_not_called()


def make_revision(entries: list[tuple[str, bytes]], number: int = 2) -> bytes:
    payload = b''.join(
        history.ENTRY.pack(path.encode('ascii'), len(data)) + data
        for path, data in entries
    )
    record = (
        history.HEADER.pack(b'CST2', number, 100, len(payload), b'Practice') + payload
    )
    return record + history.FOOTER.pack(crc32(record), b'DONE')


def test_capture_uses_the_committed_journals_and_the_song_undo() -> None:
    initial = songs.encode(songs.Library(setlists=[songs.Setlist(name='Old')]))
    current = songs.encode(songs.Library(setlists=[songs.Setlist(name='New')]))
    current_record = struct.pack('<4sIIII', b'CSG8', 2, len(current), crc32(current), 1)
    current_record += struct.pack('<I', crc32(current_record)) + current + b'DONE'
    preferences = global_overlay.Overlay(
        values={0: 80}, startup_set='Old', name_and_contact='Éloïse'
    )
    rename = struct.pack('<4sII64s64s', b'CSR1', 1, crc32(initial), b'Old', b'New')
    captured = history.captured_state(
        2,
        make_revision(
            [
                ('/cntrl/songs/0.bin', project_songs.journal(initial)),
                ('/cntrl/songs/1.bin', current_record),
                ('/cntrl/songs/2.bin', b'CSG8 incomplete write'),
                ('/cntrl/global/0.bin', device_globals.journal(preferences)),
                (
                    '/cntrl/global/startup-rename-0.bin',
                    rename + struct.pack('<I', crc32(rename)),
                ),
            ],
        ),
    )
    assert captured.library == current
    assert captured.undo == initial
    assert captured.preferences == preferences.model_copy(update={'startup_set': 'New'})


@pytest.mark.parametrize(
    'bad_entry', ['/cntrl/selection/0.bin', '/cntrl/songs/../../outside']
)
def test_capture_rejects_duplicate_and_unknown_file_paths(bad_entry: str) -> None:
    data = make_revision([('/cntrl/selection/0.bin', b'x'), (bad_entry, b'y')])
    with pytest.raises(history.HistoryError, match='invalid file'):
        history.unpack_state(2, data)


def test_list_revisions_reads_firmware_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data = make_revision([])
    client = Mock(spec=transport.SetupClient)
    client.request_data.return_value = data
    report = Mock(spec=storage_info.StorageInfo)
    report.entries = [
        storage_info.CardEntry(
            path='/cntrl/states/0000000000000002.rev',
            size_bytes=len(data),
            directory=False,
            estimated_allocation_bytes=512,
        )
    ]
    monkeypatch.setattr(storage_info, 'scan', lambda _client: report)
    assert history.state_revisions(client) == [
        history.Revision(number=2, modified=100, length=0, label='Practice')
    ]
    client.ok.assert_called_once_with('CNTRL SOURCE REVISIONS')
    report.entries[0] = report.entries[0].model_copy(
        update={'size_bytes': len(data) - 1}
    )
    with pytest.raises(history.HistoryError, match='wrong length'):
        history.state_revisions(client)
