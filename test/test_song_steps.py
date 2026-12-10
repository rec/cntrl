"""Song steps share the firmware input, binding and performance UI paths."""

import subprocess
from pathlib import Path

import tomlkit

from cntrl.fonts import ui
from cntrl.patch_chooser import (
    binary_format,
    compiler,
    compiler_inputs,
    models,
    resolved,
    songs,
)
from scripts.native_tests import NativePrograms


def test_scene_opens_from_browser_and_plays_in_songs(
    tmp_path: Path, native_programs: NativePrograms
) -> None:
    target = models.Target.model_validate(
        compiler_inputs.read_document(Path('firmware/test/target.json'))
    )
    patches = {
        'tap': {'operation': 'tap-tempo', 'scene_status': '{tempo} BPM'},
        'accent': {'controller': 7, 'value': 100},
        'verse': {
            'scene': {'a': 'tap', 'f': 'accent'},
            'cleanup': {'controller': 7, 'value': 0},
        },
    }
    instruments = {'synth': {'output': 'din', 'channel': 1}}
    library = songs.Library(
        instruments=instruments,
        patches=patches,
        songs=[
            songs.Song(
                name='Song',
                patches=[{'patch': p} for p in ('verse', 'accent', 'verse')],
            )
        ],
        setlists=[songs.Setlist(name='Set', songs=['Song'])],
    )
    encoded = songs.encode(library, target)
    verse = songs.decode(encoded).patches['verse']
    assert isinstance(verse, dict)
    assert verse['scene'] == patches['verse']['scene']
    fixture = tmp_path / 'songs.bin'
    fixture.write_bytes(encoded)
    setup = tmp_path / 'setup.bin'
    compiled = compiler.compile_show(
        {
            'instruments': instruments,
            'patches': patches,
            'patch_cycles': {'Live': ['accent', 'verse']},
            'pages': {'Live': {'type': 'patch-chooser'}},
        },
        {},
        [],
        target,
    )
    exported = tomlkit.parse(resolved.export(compiled)).unwrap()
    assert exported['patches']['verse']['scene'] == patches['verse']['scene']
    assert exported['patches']['verse']['cleanup']['value'] == 0
    assert compiler.compile_show(exported, {}, [], target) == compiled
    setup.write_bytes(compiled)
    runner = native_programs.build('test/test_song_steps.cpp')
    subprocess.run(
        [str(runner), str(fixture), str(setup), '--browser-scene'], check=True
    )


def test_song_step_navigation_and_boundaries(
    tmp_path: Path, native_programs: NativePrograms
) -> None:
    target = models.Target.model_validate(
        compiler_inputs.read_document(Path('firmware/test/target.json'))
    )
    font = tmp_path / 'Arimo.cfont'
    font.write_bytes(
        ui.prepare('Arimo', [16], characters=' ABCFcontrol-change0123456789')
    )
    target = target.model_copy(update={'font_sources': {'Arimo': str(font)}})
    common = {
        'A': {
            'mode': 'momentary',
            'on': {'controller': 64, 'value': 127},
            'off': {'controller': 64},
        },
        'B': {'controller': 7, 'value': 100},
        'C': {'name': 'Accent', 'on': {'controller': 99, 'value': 1}},
        'F': {'controller': 98, 'value': 1},
    }
    library = songs.Library(
        instruments={'synth': {'output': 'din', 'channel': 1}},
        patches={
            'forward': {'operation': 'next-song-step'},
            'backward': {'operation': 'previous-song-step'},
        },
        songs=[
            songs.Song(
                name='One',
                patches=[
                    {
                        'controller': 20,
                        'value': n,
                        'bindings': common,
                        'binding_view': {'status': 'A'},
                    }
                    for n in (1, 2, 3)
                ],
            ),
            songs.Song(
                name='Two',
                patches=[
                    {
                        'controller': 20,
                        'value': n,
                        'bindings': {k: v for k, v in common.items() if k != 'C'},
                        'binding_view': {'status': 'A'},
                    }
                    for n in (4, 5)
                ],
            ),
        ],
        setlists=[songs.Setlist(name='Set', songs=['One', 'Two', 'One'])],
    )
    encoded = songs.encode(library, target)
    restored = songs.decode(encoded)
    assert [len(s.patches) for s in restored.songs] == [3, 2]
    fixture = tmp_path / 'songs.bin'
    fixture.write_bytes(encoded)
    setup = tmp_path / 'setup.bin'
    pages = {
        'pages': {'Live': {'type': 'patch-chooser'}},
        'instruments': {'synth': {'output': 'din', 'channel': 1}},
    }
    setup.write_bytes(
        compiler.compile_show(pages, {}, [], target, setting_overrides={})
    )
    runner = native_programs.build('test/test_song_steps.cpp')
    subprocess.run([str(runner), str(fixture), str(setup)], check=True)
    edited = tmp_path / 'edited.bin'
    setup.write_bytes(
        compiler.compile_show(
            {
                **pages,
                'instruments': {
                    'synth': {'output': 'din', 'channel': 1},
                    'z-backup': {'output': 'din', 'channel': 6},
                },
                'page_settings': {'clock_timeout': 0.5},
            },
            {},
            [],
            target,
            setting_overrides={},
        )
    )
    subprocess.run(
        [str(runner), str(fixture), str(setup), '--quick-settings', str(edited)],
        check=True,
    )
    saved = tomlkit.parse(resolved.export(edited.read_bytes()))
    assert saved['instruments']['synth']['channel'] == 2
    assert saved['instruments']['synth']['output'] == 'din'
    assert saved['instruments']['z-backup']['channel'] == 6
    assert saved['page_settings']['clock_timeout'] == 0.5
    legacy = binary_format.unpack(encoded, binary_format.Kind.songs)
    legacy.records.extend(
        [
            binary_format.Record(
                tag=binary_format.SONG_APPEARANCE,
                data=songs.APPEARANCE.pack(0, 3, 0, 0x001F, 0, b'First song'),
            ),
            binary_format.Record(
                tag=binary_format.SETLIST_APPEARANCE,
                data=songs.APPEARANCE.pack(0, 1, 0, 0, 0, b'Friday set'),
            ),
        ]
    )
    fixture.write_bytes(legacy.pack())
    subprocess.run(
        [str(runner), str(fixture), str(setup), '--song-settings'], check=True
    )
    with_spare = library.model_copy(
        update={
            'setlists': [
                *library.setlists,
                songs.Setlist(name='Friday', songs=['One', 'Two', 'One']),
            ]
        }
    )
    fixture.write_bytes(songs.encode(with_spare, target))
    subprocess.run(
        [str(runner), str(fixture), str(setup), '--setlist-settings'], check=True
    )
    hooked = library.model_copy(
        update={
            'songs': [
                s.model_copy(
                    update={
                        'enter': {
                            'type': 'control-change',
                            'controller': 21,
                            'value': 11 + i * 10,
                        },
                        'exit': {
                            'type': 'control-change',
                            'controller': 21,
                            'value': 12 + i * 10,
                        },
                    }
                )
                for i, s in enumerate(library.songs)
            ]
        }
    )
    encoded = songs.encode(hooked, target)
    assert [
        (s.enter['value'], s.exit['value'])
        for s in songs.decode(encoded).songs
        if s.enter is not None and s.exit is not None
    ] == [(11, 12), (21, 22)]
    fixture.write_bytes(encoded)
    subprocess.run([str(runner), str(fixture), str(setup), '--hooks'], check=True)
    fixture.write_bytes(songs.encode(library, target))
    setup.write_bytes(
        compiler.compile_show(
            {**pages, 'navigation': {'song_forward': 'C+F'}}, {}, [], target
        )
    )
    subprocess.run(
        [str(runner), str(fixture), str(setup), '--shortcut-conflict'],
        check=True,
    )
