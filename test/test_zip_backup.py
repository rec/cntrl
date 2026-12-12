from pathlib import Path
from zipfile import ZipFile

import pytest

from cntrl.browser import backups, zip_backup


def test_snapshot_round_trips_without_overwriting_an_archive(tmp_path: Path) -> None:
    snapshot = tmp_path / 'snapshot'
    (snapshot / 'setups/midi').mkdir(parents=True)
    (snapshot / 'backup-pending.toml').touch()
    (snapshot / 'setups/Show.bin').write_bytes(b'saved setup')
    (snapshot / 'setups/midi/intro.midi').write_bytes(b'saved MIDI')
    (snapshot / 'selected.txt').write_text('Show')
    backups.write_backup_manifest(snapshot, complete=True, raw_state=False)

    archive = tmp_path / 'show.zip'
    zip_backup.write_archive(archive, snapshot)
    with pytest.raises(FileExistsError):
        zip_backup.write_archive(archive, snapshot)

    restored = tmp_path / 'restored'
    zip_backup.read_archive(archive, restored)
    assert (restored / 'setups/Show.bin').read_bytes() == b'saved setup'
    assert (restored / 'setups/midi/intro.midi').read_bytes() == b'saved MIDI'
    assert (restored / 'selected.txt').read_text() == 'Show'


@pytest.mark.parametrize(
    'member', ['../setup.bin', 'setups/midi/firmware.hex', 'Morningstar/banks.bin']
)
def test_restore_rejects_files_outside_snapshot(tmp_path: Path, member: str) -> None:
    archive = tmp_path / 'invalid.zip'
    with ZipFile(archive, 'w') as zip_file:
        zip_file.writestr(member, b'unexpected file')
    with pytest.raises(backups.BackupError, match='unexpected or duplicate ZIP entry'):
        zip_backup.read_archive(archive, tmp_path / 'restored')


def test_backup_requires_a_zip_extension(tmp_path: Path) -> None:
    with pytest.raises(backups.BackupError, match='expected a .zip file'):
        zip_backup.run(zip_backup.ZipBackup(file=tmp_path / 'show.tar'))


def test_zip_sync_failure_cannot_publish_an_archive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot = tmp_path / 'snapshot'
    snapshot.mkdir()
    (snapshot / 'backup-pending.toml').touch()
    backups.write_backup_manifest(snapshot, complete=True, raw_state=False)

    def fail_sync(fd: int) -> None:
        raise OSError('sync failed')

    monkeypatch.setattr(zip_backup.os, 'fsync', fail_sync)
    path = tmp_path / 'show.zip'
    with pytest.raises(OSError, match='sync failed'):
        zip_backup.write_archive(path, snapshot)
    assert not path.exists()
