from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock
from zipfile import ZipFile

import pytest
from serial.tools.list_ports_common import ListPortInfo

from cntrl.browser import backups, transport, zip_backup
from cntrl.maker.morningstar.mc import factory


def test_cancelled_archive_never_opens_the_pedal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    select = Mock()
    monkeypatch.setattr(zip_backup, 'choose_file', lambda restore: None)
    monkeypatch.setattr(factory, 'select_pedal', select)
    with pytest.raises(factory.FactoryError, match='backup cancelled'):
        factory.run(factory.Archive())
    select.assert_not_called()


@pytest.mark.parametrize('stock', [False, True])
@pytest.mark.parametrize('valid', [False, True])
def test_factory_archive_only_cleans_after_zip_verification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stock: bool, valid: bool
) -> None:
    events: list[str] = []
    pedal = factory.Pedal(port=tmp_path / 'pedal', serial='12345', stock=stock)
    client = Mock(spec=transport.SetupClient)
    client.request.return_value = 'CNTRL READY model=mc6-pro'
    client.ok.side_effect = events.append
    upload = Mock()
    enter = Mock(return_value=pedal.model_copy(update={'stock': False}))
    monkeypatch.setattr(factory, 'select_pedal', lambda port: pedal)
    monkeypatch.setattr(factory, 'enter_cntrl', enter)
    monkeypatch.setattr(factory, 'writer_lock', lambda *args, **kwargs: nullcontext())
    monkeypatch.setattr(
        transport, 'SerialConnection', lambda *a, **k: nullcontext(None)
    )
    monkeypatch.setattr(transport, 'SetupClient', lambda connection: client)
    monkeypatch.setattr(factory, 'prepare_reset', lambda *args: upload)
    monkeypatch.setattr(
        factory, 'restore_stock', lambda image, port: events.append('flash')
    )

    def save(path: Path, port: Path, **options: object) -> None:
        snapshot = tmp_path / 'snapshot'
        snapshot.mkdir()
        (snapshot / 'backup-pending.toml').touch()
        (snapshot / 'selected.txt').write_text('Show')
        backups.write_backup_manifest(snapshot, complete=True, raw_state=False)
        if not valid:
            with ZipFile(path, 'w') as archive:
                archive.write(snapshot / 'backup.toml', 'backup.toml')
                archive.writestr('selected.txt', 'Tampered')
            events.append('save')
            return
        zip_backup.write_archive(path, snapshot)
        events.append('save')

    verify_archive = zip_backup.verify_archive

    def verify(path: Path) -> None:
        verify_archive(path)
        events.append('verified')

    monkeypatch.setattr(zip_backup, 'save_backup', save)
    monkeypatch.setattr(zip_backup, 'verify_archive', verify)
    archive = factory.Archive(file=tmp_path / 'backup.zip')
    if valid:
        factory.run(archive)
        assert events == ['save', 'verified', 'CNTRL FACTORY CLEAN', 'flash']
    else:
        with pytest.raises(backups.BackupError, match='checksum differs'):
            factory.run(archive)
        assert events == ['save']
    assert enter.call_count == int(stock)


@pytest.mark.parametrize(
    ('vid', 'pid', 'stock'), [(0x331B, 7, True), (0x16C0, 0x0489, False)]
)
def test_factory_accepts_generic_windows_serial_labels(
    monkeypatch: pytest.MonkeyPatch, vid: int, pid: int, stock: bool
) -> None:
    port = ListPortInfo('COM3')
    port.vid, port.pid = vid, pid
    port.serial_number = '12345'
    port.description = 'USB Serial Device (COM3)'
    monkeypatch.setattr(factory, 'comports', lambda: [port])
    assert factory.select_pedal(None) == factory.Pedal(
        port=Path('COM3'), serial='12345', stock=stock
    )
