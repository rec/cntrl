"""Author and prepare a project's song library."""

import struct
from pathlib import Path
from zlib import crc32

import tomlkit

from ..file_lock import writer_lock
from . import data_files, models, project, songs
from .setup_sync_store import replace, save_asset, write_record

LIBRARY_FILE = Path('song/library.toml')


def load(folder: Path) -> songs.Library:
    path = folder / LIBRARY_FILE
    if path.exists():
        return songs.Library.model_validate(tomlkit.parse(path.read_bytes().decode()))
    return songs.Library(fill_in_styles=False)


def add_song(folder: Path, name: str, steps: list[str], target: models.Target) -> None:
    songs.text(name, 64)
    with writer_lock(folder / '.cntrl', operation='add song'):
        library = load(folder)
        if any(s.name.casefold() == name.casefold() for s in library.songs):
            raise songs.SongLibraryError(f'A song named {name} already exists.')
        settings = project.current_settings(folder, project.load(folder))
        if any(step not in settings.patches for step in steps):
            raise songs.SongLibraryError('Choose sounds that are in the current setup.')
        instruments = combine(library.instruments, settings.instruments)
        patches = combine(library.patches, settings.patches)
        if (
            library.definitions is not None
            and settings.definitions is not None
            and library.definitions != settings.definitions
        ):
            raise songs.SongLibraryError(
                'The setup and song library use different definitions.'
            )
        song = songs.Song.model_validate({'name': name, 'patches': steps})
        updated = library.model_copy(
            update={
                'songs': [*library.songs, song],
                'instruments': instruments,
                'patches': patches,
                'definitions': library.definitions or settings.definitions,
            }
        )
        save(folder, updated, target)


def add_setlist(
    folder: Path, name: str, entries: list[str], target: models.Target
) -> None:
    songs.text(name, 64)
    with writer_lock(folder / '.cntrl', operation='add setlist'):
        library = load(folder)
        if any(s.name.casefold() == name.casefold() for s in library.setlists):
            raise songs.SongLibraryError(f'A setlist named {name} already exists.')
        if not entries or set(entries) - {s.name for s in library.songs}:
            raise songs.SongLibraryError('Choose songs that are in the library.')
        updated = library.model_copy(
            update={
                'setlists': [*library.setlists, songs.Setlist(name=name, songs=entries)]
            }
        )
        save(folder, updated, target)


def prepare(folder: Path, target: models.Target, storage: Path) -> bytes | None:
    if not (folder / LIBRARY_FILE).is_file():
        return None
    assets: dict[int, bytes] = {}
    movies: dict[int, bytes] = {}
    library = encode(folder, load(folder), target, assets, movies)
    for kind, extension, values in [
        ('fonts', 'cfont', assets),
        ('movies', 'cnsa', movies),
    ]:
        for key, data in values.items():
            path = storage / 'cntrl' / kind / f'{key:08x}.{extension}'
            if not path.exists():
                save_asset(path, data)
            elif path.read_bytes() != data:
                replace(path, data)
    # Use the same committed song journal record the native firmware boots.
    prefix = struct.pack('<4sIIII', b'CSG8', 1, len(library), crc32(library), 0)
    return prefix + struct.pack('<I', crc32(prefix)) + library + b'DONE'


def combine(original: dict[str, object], added: dict[str, object]) -> dict[str, object]:
    for name in original.keys() & added.keys():
        if original[name] != added[name]:
            raise songs.SongLibraryError(
                f'{name} has a different definition in the library.'
            )
    return original | added


def save(folder: Path, library: songs.Library, target: models.Target) -> None:
    encode(folder, library, target)
    (folder / LIBRARY_FILE).parent.mkdir(parents=True, exist_ok=True)
    write_record(
        folder / LIBRARY_FILE, library.model_dump(mode='json', exclude_none=True)
    )


def encode(
    folder: Path,
    library: songs.Library,
    target: models.Target,
    assets: dict[int, bytes] | None = None,
    movies: dict[int, bytes] | None = None,
) -> bytes:
    return songs.encode(
        library,
        target,
        assets=assets,
        movie_assets=movies,
        authoring=data_files.DataFile(name='Songs', paths=[folder / LIBRARY_FILE]),
    )
