"""Author and prepare a project's song library."""

import struct
from collections.abc import Mapping
from pathlib import Path
from typing import cast
from zlib import crc32

from pydantic import JsonValue

from ..file_lock import writer_lock
from . import data_files, device_globals, models, project, songs, values
from .setup_sync_store import digest, replace, save_asset
from .state import Layer, Section

LIBRARY_FILE = Path('song/library.toml')


def load(folder: Path) -> songs.Library:
    return resolve(folder, project.load(folder))


def library_document(folder: Path, value: project.Project) -> dict[str, object]:
    document: dict[str, object] = {'fill_in_styles': False}
    tracks: dict[str, dict[str, object]] = {'songs': {}, 'setlists': {}}
    for path in value.song.configs:
        source = data_files.read_document(folder / path)
        if not isinstance(source, dict):
            raise songs.SongLibraryError(f'{path}: expected song data')
        source.pop('instruments', None)
        entries = source.get('songs')
        if (
            isinstance(entries, list)
            and len(entries) == 1
            and isinstance(entries[0], dict)
        ):
            entries[0].setdefault('name', path.stem)
        for field, items in tracks.items():
            rows = source.pop(field, [])
            if not isinstance(rows, list):
                raise songs.SongLibraryError(f'{path}: expected a list of {field}')
            for item in rows:
                if not isinstance(item, dict) or not isinstance(item.get('name'), str):
                    raise songs.SongLibraryError(f'{path}: expected named {field}')
                items[item['name']] = item
        for field, item in source.items():
            existing = document.get(field)
            document[field] = (
                existing | item
                if isinstance(existing, dict) and isinstance(item, dict)
                else item
            )
    document.update(tracks)
    value.song.apply(document)
    return document


def resolve(folder: Path, value: project.Project) -> songs.Library:
    document = library_document(folder, value)
    for field in ('songs', 'setlists'):
        entries = document[field]
        if isinstance(entries, dict):
            document[field] = list(entries.values())
    document['instruments'] = project.instruments(folder, value)
    links = document.pop('sounds', {})
    if not isinstance(links, dict):
        raise songs.SongLibraryError('Expected setup names for song patches.')
    library = songs.Library.model_validate(document)
    if not all(isinstance(k, str) for k in links.values()):
        raise songs.SongLibraryError('Expected setup names for song patches.')
    # Old State files pin a patch to a particular setup. New songs reference
    # a shared patch by name, leaving the source definition editable.
    needed = (
        {
            name
            for row in library.songs
            for step in row.patches
            if isinstance(name := step.get('patch'), str)
        }
        - library.patches.keys()
        - links.keys()
    )
    origins: dict[str, str] = {}
    definitions: dict[str, object] = {}
    if needed:
        for key in value.setup:
            settings = project.current_settings(
                folder, value.model_copy(update={'current': key})
            )
            for name in settings.patches:
                if name not in needed:
                    continue
                patch = settings.patches[name]
                if name in definitions and definitions[name] != patch:
                    raise songs.SongLibraryError(
                        f'Conflicting patch {name!r} in {origins[name]} and {key}.'
                    )
                origins[name] = key
                definitions[name] = patch
        links.update(origins)
    for key in dict.fromkeys(links.values()):
        if key not in value.setup:
            raise songs.SongLibraryError(f'Unknown setup {key}.')
        settings = project.current_settings(
            folder, value.model_copy(update={'current': key})
        )
        patches = {
            name: settings.patches[name]
            for name, setup in links.items()
            if setup == key and name in settings.patches
        }
        if (
            missing := {name for name, setup in links.items() if setup == key}
            - patches.keys()
        ):
            raise songs.SongLibraryError(f'{key}: missing patches {sorted(missing)}.')
        if (
            library.definitions
            and settings.definitions
            and library.definitions != settings.definitions
        ):
            raise songs.SongLibraryError(
                'The setup and songs use different definitions.'
            )
        needed_values, needed_counters = values.sources(patches)
        library = library.model_copy(
            update={
                'patches': combine(library.patches, patches),
                'definitions': library.definitions or settings.definitions,
                'values': combine(
                    library.values,
                    {k: v for k, v in settings.values.items() if k in needed_values},
                ),
                'counters': combine(
                    library.counters,
                    {
                        k: v
                        for k, v in settings.counters.items()
                        if k in needed_counters
                    },
                ),
            }
        )
    return library


def add_song(folder: Path, name: str, steps: list[str], target: models.Target) -> None:
    project.check_identifier(name, 'song library')
    songs.text(name, 64)
    with writer_lock(folder / '.cntrl', operation='add song'):
        value = project.load(folder)
        library = resolve(folder, value)
        if any(s.name.casefold() == name.casefold() for s in library.songs):
            raise songs.SongLibraryError(f'A song named {name} already exists.')
        settings = project.current_settings(folder, value)
        if any(step not in settings.patches for step in steps):
            raise songs.SongLibraryError(
                'Choose patches that are in the current setup.'
            )
        combine(library.patches, {n: settings.patches[n] for n in steps})
        updated_entry(folder, value, 'songs', name, {'patches': steps}, target).save(
            folder
        )


def add_setlist(
    folder: Path, name: str, entries: list[str], target: models.Target
) -> None:
    project.check_identifier(name, 'song library')
    songs.text(name, 64)
    with writer_lock(folder / '.cntrl', operation='add setlist'):
        value = project.load(folder)
        library = resolve(folder, value)
        if any(s.name.casefold() == name.casefold() for s in library.setlists):
            raise songs.SongLibraryError(f'A setlist named {name} already exists.')
        if not entries or set(entries) - {s.name for s in library.songs}:
            raise songs.SongLibraryError('Choose songs that are in the library.')
        updated_entry(folder, value, 'setlists', name, {'songs': entries}, target).save(
            folder
        )


def updated_entry(
    folder: Path,
    value: project.Project,
    collection: str,
    name: str,
    fields: Mapping[str, object] | None,
    target: models.Target,
) -> project.Project:
    field = f'{collection}.{name}'
    entries: dict[str, JsonValue] = {}
    removals: list[str] = []
    if fields is None:
        if collection == 'songs':
            using_song = [
                s.name for s in resolve(folder, value).setlists if name in s.songs
            ]
            if using_song:
                raise songs.SongLibraryError(
                    f'Remove {name} from these setlists first: {", ".join(using_song)}.'
                )
        if (
            collection == 'setlists'
            and project.device_document(folder, value).get('startup_set') == name
        ):
            raise songs.SongLibraryError('Clear the startup set before removing it.')
        removals.append(field)
    else:
        project.check_identifier(name, 'song library')
        songs.text(name, 64)
        if fields.get('name', name) != name:
            raise songs.SongLibraryError('Use the name from the property path.')
        model = songs.Song if collection == 'songs' else songs.Setlist
        entry = model.model_validate({**fields, 'name': name})
        entries[field] = cast(
            JsonValue,
            entry.model_dump(mode='json', exclude_none=True, exclude_unset=True),
        )
    updated = project.updated_state(
        folder, value, Section.song, edits=entries, removed=removals
    )
    encode(folder, resolve(folder, updated), target)
    return updated


def preview_storage(folder: Path, kind: str) -> Path:
    """Keep simulated journals separate when the authored songs or device change."""
    value = project.load(folder)
    value.selected()
    preferences = project.device_document(folder, value)
    data = device_globals.Snapshot.model_validate(preferences).model_dump_json()
    if value.song != Layer():
        data += resolve(folder, value).model_dump_json()
    return folder / '.cntrl' / kind / value.current / digest(data.encode())


def prepare(folder: Path, target: models.Target, storage: Path) -> bytes | None:
    value = project.load(folder)
    if value.song == Layer():
        return None
    assets: dict[int, bytes] = {}
    movies: dict[int, bytes] = {}
    library = encode(folder, resolve(folder, value), target, assets, movies)
    for kind, extension, files in [
        ('fonts', 'cfont', assets),
        ('movies', 'cnsa', movies),
    ]:
        for key, data in files.items():
            path = storage / 'cntrl' / kind / f'{key:08x}.{extension}'
            if not path.exists():
                save_asset(path, data)
            elif path.read_bytes() != data:
                replace(path, data)
    return journal(library)


def journal(library: bytes) -> bytes:
    """Create the committed song journal record the native firmware boots."""
    prefix = struct.pack('<4sIIII', b'CSG8', 1, len(library), crc32(library), 0)
    return prefix + struct.pack('<I', crc32(prefix)) + library + b'DONE'


def combine[T](original: dict[str, T], added: dict[str, T]) -> dict[str, T]:
    for name in original.keys() & added.keys():
        if original[name] != added[name]:
            raise songs.SongLibraryError(
                f'{name} has a different definition in the library.'
            )
    return original | added


def encode(
    folder: Path,
    library: songs.Library,
    target: models.Target,
    assets: dict[int, bytes] | None = None,
    movies: dict[int, bytes] | None = None,
    *,
    trace: data_files.Trace | None = None,
) -> bytes:
    return songs.encode(
        library,
        target,
        assets=assets,
        movie_assets=movies,
        authoring=data_files.DataFile(name='Songs', paths=[folder / LIBRARY_FILE]),
        trace=trace,
    )
