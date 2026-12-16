"""Reopen a native preview from its initial disk and acknowledged requests."""

import struct
from collections.abc import Generator
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from shutil import copyfile, copyfileobj, copytree
from tempfile import SpooledTemporaryFile, TemporaryDirectory
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

from ..browser.setup_sync_store import atomic_output
from ..source_files import file_sha256
from .backend import Session
from .errors import EmulatorError


class PreviewCheckpoint:
    def __init__(
        self,
        archive: Path,
        baseline: Path,
        live: Path,
        record: SpooledTemporaryFile[bytes],
        key: str,
    ) -> None:
        self.archive = archive
        self.baseline = baseline
        self.live = live
        self.record = record
        self.key = key

    def append(self, payload: bytes) -> None:
        self.record.write(struct.pack('<I', len(payload)))
        self.record.write(payload)

    def replay(self, session: Session) -> bool:
        self.record.seek(0)
        while size := self.record.read(4):
            if len(size) != 4:
                raise EmulatorError('Saved preview has an incomplete request.')
            (length,) = struct.unpack('<I', size)
            if not 1 <= length <= 65536:
                raise EmulatorError('Saved preview has an invalid request.')
            payload = self.record.read(length)
            if len(payload) != length:
                raise EmulatorError('Saved preview has an incomplete request.')
            if payload[0] == 1 and length in (9, 10):
                (session.time_us,) = struct.unpack_from('<Q', payload, 1)
            session.request(payload)
            # The restored emulator starts with all external outputs disconnected.
            session.messages.clear()
        return self.record.tell() > 0

    def save(self) -> None:
        self.record.seek(0)
        with (
            atomic_output(self.archive) as path,
            ZipFile(path, 'w', ZIP_DEFLATED) as output,
        ):
            output.writestr('revision', self.key)
            for entry, directory in [('initial', self.baseline), ('live', self.live)]:
                for file in directory.rglob('*'):
                    if file.is_file():
                        output.write(
                            file, f'{entry}/{file.relative_to(directory).as_posix()}'
                        )
            with output.open('requests', 'w', force_zip64=True) as destination:
                copyfileobj(self.record, destination)
        self.record.seek(0, 2)


@contextmanager
def restore(
    storage: Path, executable: Path, setup: Path
) -> Generator[PreviewCheckpoint]:
    archive = storage / 'resume.zip'
    key = sha256(
        f'1:{file_sha256(executable)}:{file_sha256(setup)}'.encode()
    ).hexdigest()
    with (
        TemporaryDirectory(dir=storage, prefix='session-') as name,
        SpooledTemporaryFile(
            max_size=1024 * 1024, mode='w+b', dir=str(storage)
        ) as record,
    ):
        baseline = Path(name) / 'initial'
        baseline.mkdir()
        live = Path(name) / 'live'
        if archive.exists():
            try:
                with ZipFile(archive) as saved:
                    same = saved.read('revision').decode('ascii') == key
                    restore_disk(saved, 'initial' if same else 'live', baseline)
                    if same:
                        with saved.open('requests') as stream:
                            copyfileobj(stream, record)
            except (BadZipFile, KeyError, UnicodeError) as error:
                raise EmulatorError(f'{archive}: invalid preview checkpoint') from error
        else:
            if (storage / 'cntrl').is_dir():
                copytree(storage / 'cntrl', baseline / 'cntrl')
            if (previous := storage / 'setup-source.sha256').is_file():
                copyfile(previous, baseline / previous.name)
        # A newly compiled setup may refer to new generated assets.
        for kind in ('fonts', 'movies'):
            assets = storage / 'cntrl' / kind
            if assets.is_dir():
                copytree(assets, baseline / 'cntrl' / kind, dirs_exist_ok=True)
        copytree(baseline, live)
        yield PreviewCheckpoint(archive, baseline, live, record, key)


def restore_disk(archive: ZipFile, root: str, destination: Path) -> None:
    for member in archive.infolist():
        if member.filename.startswith(f'{root}/'):
            relative = Path(member.filename.split('/', 1)[1])
            if relative.is_absolute() or '..' in relative.parts:
                raise EmulatorError('Saved preview contains an invalid file path.')
            path = destination / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member) as source, path.open('xb') as output:
                copyfileobj(source, output)
