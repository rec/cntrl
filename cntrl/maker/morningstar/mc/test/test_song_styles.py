"""Scene bands, song colors, artwork and navigation reach the shared renderer."""

import struct
from pathlib import Path
from zlib import crc32

import pytest
from PIL import Image
from pytest_regressions.file_regression import FileRegressionFixture

from cntrl.emulator import backend, cli
from cntrl.emulator.layout import EmulatorLayout
from cntrl.maker.morningstar.mc.emulator import profiles
from cntrl.patch_chooser import compiler, device_globals, setup_bundle, songs
from cntrl.patch_chooser.global_overlay import Overlay


def test_scene_reads_tapped_tempo_in_switch_label_and_status(tmp_path: Path) -> None:
    target = cli.load_target(profiles.export(None, 'mc6_pro', tmp_path / 'profile'))
    source = {
        'pages': {'empty': {'type': 'None'}},
        'use_animations': False,
    }
    raw = compiler.compile_show(source, {}, [], target)
    bundle = tmp_path / 'setup.bin'
    bundle.write_bytes(
        setup_bundle.build({'show': raw}, {'show': source}, target.memory).pack()
    )
    library = songs.Library.model_validate(
        {
            'patches': {
                'tap': {'operation': 'tap-tempo', 'name': 'Tap'},
                'verse': {
                    'scene': {
                        'a': {
                            'on': 'tap',
                            'trigger': {
                                'input': 'din',
                                'channel': 1,
                                'message': 'note-on',
                                'number': 60,
                                'consume': True,
                            },
                        }
                    },
                    'scene_status': '{a.name}: {tempo} BPM',
                },
            },
            'songs': [{'name': 'First', 'patches': ['verse']}],
            'setlists': [{'name': 'Tonight', 'songs': ['First']}],
        }
    )
    data = songs.encode(library, target)
    header = struct.pack('<4sIIII', b'CSG8', 1, len(data), crc32(data), 0)
    storage = tmp_path / 'session'
    folder = storage / 'cntrl/songs'
    folder.mkdir(parents=True)
    (folder / '0.bin').write_bytes(
        header + struct.pack('<I', crc32(header)) + data + b'DONE'
    )
    folder = storage / 'cntrl/global'
    folder.mkdir()
    (folder / '0.bin').write_bytes(
        device_globals.journal(Overlay(startup_set='Tonight'))
    )

    executable = backend.build(target, tmp_path / 'native', BASE.parents[3])
    layout = EmulatorLayout.load(BASE / 'emulator/mc6-pro.toml')
    with backend.Session(layout, target, executable, storage, bundle) as session:

        def press(button: str, interval: int) -> None:
            session.button(button, True)
            session.advance(session.time_us + 60_000)
            session.button(button, False)
            session.advance(session.time_us + interval - 60_000)

        session.advance(1_000_000)
        press('f', 750_000)
        first = dict(session.frames)
        session.midi('din', b'\x90\x3c\x60')
        session.advance(session.time_us + 750_000)
        assert session.frames == first
        press('a', 750_000)
        after = session.frames
        for start, end in [(64, 96), (96, 128)]:
            span = slice(start * 320, end * 320)
            assert after['lcd-1'][span] != first['lcd-1'][span]
        assert after['lcd-2'] == first['lcd-2']
        assert after['lcd-3'] == first['lcd-3']
        session.button('c', True)
        session.button('f', True)
        session.advance(session.time_us + 60_000)
        session.release_all()
        session.advance(session.time_us + 120_000)
        assert target.controls.previous is not None
        assert target.controls.confirm is not None
        assert target.controls.back is not None
        press(target.controls.previous, 180_000)  # Wrap to Inspect Scene.
        settings = dict(session.frames)
        press(target.controls.confirm, 180_000)
        assert session.frames != settings
        inspected = dict(session.frames)
        press(target.controls.previous, 180_000)
        assert session.frames == inspected
        press(target.controls.back, 180_000)
        assert session.frames == settings
        assert not [m for m in session.messages if m.kind in ('midi', 'error')]


@pytest.mark.parametrize('switches', [1, 2, 3, 6])
def test_scene_recorder_records_and_plays_latest(tmp_path: Path, switches: int) -> None:
    target = cli.load_target(profiles.export(None, 'mc6_pro', tmp_path / 'profile'))
    source = {'pages': {'empty': {'type': 'None'}}, 'use_animations': False}
    raw = compiler.compile_show(source, {}, [], target)
    bundle = tmp_path / 'setup.bin'
    bundle.write_bytes(
        setup_bundle.build({'show': raw}, {'show': source}, target.memory).pack()
    )
    library = songs.Library.model_validate(
        {
            'patches': {
                'take': {
                    'operation': 'midi-recorder',
                    'switches': switches,
                    'post_delay': 10,
                },
                'verse': {
                    'scene': {'a': 'take'}
                    | (
                        {
                            'b': {
                                'on': {'operation': 'finish-midi-file'},
                                'trigger': {
                                    'input': 'din',
                                    'channel': 1,
                                    'message': 'control-change',
                                    'number': 119,
                                    'value': 127,
                                    'consume': True,
                                },
                            }
                        }
                        if switches == 1
                        else {}
                    ),
                    'song_navigation': switches != 6,
                },
            },
            'songs': [{'name': 'First', 'patches': ['verse']}],
            'setlists': [{'name': 'Tonight', 'songs': ['First']}],
        }
    )
    data = songs.encode(library, target)
    header = struct.pack('<4sIIII', b'CSG8', 1, len(data), crc32(data), 0)
    storage = tmp_path / 'session'
    folder = storage / 'cntrl/songs'
    folder.mkdir(parents=True)
    (folder / '0.bin').write_bytes(
        header + struct.pack('<I', crc32(header)) + data + b'DONE'
    )
    folder = storage / 'cntrl/global'
    folder.mkdir()
    (folder / '0.bin').write_bytes(
        device_globals.journal(Overlay(startup_set='Tonight'))
    )
    midi = storage / 'cntrl/midi'
    midi.mkdir()
    executable = backend.build(target, tmp_path / 'native', BASE.parents[3])
    layout = EmulatorLayout.load(BASE / 'emulator/mc6-pro.toml')
    with backend.Session(layout, target, executable, storage, bundle) as session:

        def tap(button: str) -> None:
            session.button(button, True)
            session.advance(session.time_us + 60_000)
            session.button(button, False)
            session.advance(session.time_us + 60_000)

        def hold(button: str) -> None:
            session.button(button, True)
            session.advance(session.time_us + 600_000)
            session.button(button, False)
            session.advance(session.time_us + 60_000)

        def primary() -> None:
            tap('a')
            if switches == 1:
                session.advance(session.time_us + 350_000)

        def secondary() -> None:
            if switches == 1:
                tap('a')
                tap('a')
            else:
                tap('d')

        session.advance(1_000_000)
        tap('f')
        session.advance(session.time_us + 500_000)
        if switches < 3:
            hold('a' if switches == 1 else 'd')
        else:
            tap('b')  # Commands follows A and D.
        primary()
        primary()
        secondary()  # Record file.
        if switches == 6:
            tap('f')  # Recorder Save is inactive in this job. F must stay in the Scene.
            session.advance(session.time_us + 500_000)
        primary()
        session.midi('din', b'\x90\x3c\x60')
        session.advance(session.time_us + 100_000)
        session.midi('din', b'\x80\x3c\x00')
        session.advance(session.time_us + 100_000)
        if switches == 1:
            session.button('c', True)
            session.button('f', True)
            session.advance(session.time_us + 60_000)
            session.release_all()
            session.advance(session.time_us + 120_000)
            assert (
                target.controls.previous
                and target.controls.confirm
                and target.controls.back
            )
            tap(target.controls.previous)
            tap(target.controls.confirm)
            recording = dict(session.frames)
            session.midi('din', b'\xb0\x77\x7f')
            session.advance(session.time_us + 150_000)
            assert session.frames['lcd-1'] != recording['lcd-1']
            tap(target.controls.back)
            tap(target.controls.back)
        else:
            primary()
        (recorded,) = midi.glob('*.mid')
        assert b'\x90\x3c\x60' in recorded.read_bytes()
        start = len(session.messages)
        secondary()  # Play latest.
        session.advance(session.time_us + 1_000_000)
        note_on = b'\x90\x3c\x60'
        assert any(e.data == note_on for e in session.messages[start:])
        primary()  # Stop while the first playback is still in its post-delay.
        start = len(session.messages)
        primary()
        session.advance(session.time_us + 1_000_000)
        assert any(e.data == note_on for e in session.messages[start:])
        assert not [e for e in session.messages if e.kind == 'error']


def test_song_styles_supply_patch_defaults_and_preserve_overrides(
    tmp_path: Path, file_regression: FileRegressionFixture
) -> None:
    target = cli.load_target(profiles.export(None, 'mc6_pro', tmp_path / 'profile'))
    artwork = tmp_path / 'light.png'
    Image.new('RGB', (160, 64), 'red').save(artwork)
    source = {
        'pages': {
            'songs': {'type': 'songs-and-setlists'},
            'empty': {'type': 'None'},
            'patches': {'type': 'patch-chooser'},
        },
        'regions': {'main': {'pages': ['songs', 'empty', 'patches']}},
        'patch_cycles': {
            'Sounds': [
                {
                    'output': 'din',
                    'channel': 1,
                    'program': 99,
                    'style': {'image': str(artwork)},
                }
            ]
        },
        'use_animations': False,
        'navigation': {
            'song_forward': 'f',
            'song_backward': 'c',
            'page_forward': 'b+e',
            'page_back': 'a+d',
        },
    }
    raw = compiler.compile_show(source, {}, [], target)
    bundle = tmp_path / 'setup.bin'
    bundle.write_bytes(
        setup_bundle.build({'show': raw}, {'show': source}, target.memory).pack()
    )
    programs = {
        f'Sound {i}': {
            'output': 'din',
            'channel': 1,
            'program': i,
            'name': f'Sound {i}',
        }
        for i in range(1, 7)
    }
    switches = dict(zip('abcdef', programs, strict=True))
    scene = {
        'display_name': 'Song controls',
        'scene': switches,
        'binding_view': {'status': 'Ready'},
    }
    mixed_artwork = tmp_path / 'mixed.png'
    mixed = Image.new('RGB', (160, 64), 'red')
    mixed.paste('blue', (80, 0, 160, 64))
    mixed.save(mixed_artwork)
    library = songs.Library.model_validate(
        {
            'patches': {
                **programs,
                'controls': scene | {'style': {'image': str(mixed_artwork)}},
                'override': scene
                | {
                    'style': {'foreground_color': 'red', 'font_name': 'CaveatBold'},
                    'navigation': {'page_forward': 'a+e'},
                },
                'ordinary': {
                    'patches': [],
                    'bindings': switches,
                    'style': {'foreground_color': 'red'},
                },
            },
            'songs': [
                {
                    'name': 'Our song',
                    'display_name': 'Our show',
                    'navigation': {'page_forward': 'd+e'},
                    'enter': {'output': 'din', 'channel': 1, 'program': 11},
                    'exit': {'output': 'din', 'channel': 1, 'program': 12},
                    'patches': ['controls', 'override', 'ordinary'],
                    'style': {
                        'image': str(artwork),
                        'foreground_color': 'navy',
                        'background_color': '0xFFFFF0',
                        'font_name': 'CourierPrime',
                    },
                },
                {
                    'name': 'Next song',
                    'patches': ['controls'],
                    'style': {
                        'foreground_color': 'white',
                        'background_color': 'navy',
                        'font_name': 'CaveatBold',
                    },
                },
                {
                    'name': 'Final song',
                    'display_name': 'Final song',
                    'patches': ['controls'],
                    'style': {
                        'image': str(mixed_artwork),
                        'background_color': 'blue',
                        'font_name': 'CourierPrime',
                    },
                },
            ],
            'setlists': [
                {
                    'name': 'Tonight',
                    'display_name': 'Tonight',
                    'style': {'image': str(mixed_artwork)},
                    'songs': ['Our song', 'Next song', 'Final song'],
                }
            ],
        }
    )
    with pytest.warns(UserWarning, match='configured title color has low contrast'):
        data = songs.encode(library, target)
    header = struct.pack('<4sIIII', b'CSG8', 1, len(data), crc32(data), 0)
    storage = tmp_path / 'session'
    folder = storage / 'cntrl/songs'
    folder.mkdir(parents=True)
    (folder / '0.bin').write_bytes(
        header + struct.pack('<I', crc32(header)) + data + b'DONE'
    )
    executable = backend.build(target, tmp_path / 'native', BASE.parents[3])
    layout = EmulatorLayout.load(BASE / 'emulator/mc6-pro.toml')
    image = Image.new('RGB', (480, 768))
    with backend.Session(layout, target, executable, storage, bundle) as session:

        def press(button: str) -> None:
            session.button(button, True)
            session.advance(session.time_us + 60000)
            session.button(button, False)
            session.advance(session.time_us + 120000)

        def snapshot(row: int) -> None:
            directory = tmp_path / f'view-{row}'
            cli.save(session, directory)
            for i in range(3):
                with Image.open(directory / f'lcd-{i + 1}.png') as panel:
                    image.paste(panel, (i * 160, row * 128))

        session.advance(1000000)
        press('c')  # Songs and setlists.
        press('b')
        press('c')  # Setlists.
        press('c')  # Choose Tonight.
        press('d')  # Set edit menu.
        for _ in range(7):
            press('b')
        press('c')  # Save Tonight as the device-wide startup set.
        assert not [m for m in session.messages if m.kind in ('midi', 'error')]

    with backend.Session(layout, target, executable, storage, bundle) as session:
        session.advance(1000000)
        assert not [m for m in session.messages if m.kind in ('midi', 'error')]
        snapshot(0)
        press('f')  # First song step installs the scene.
        assert [m.data for m in session.messages if m.kind == 'midi'] == [b'\xc0\x0a']
        snapshot(1)
        first = dict(session.frames)
        song_body = first['lcd-2'][32 * 160 * 2 : 96 * 160 * 2]
        assert {pixel for (pixel,) in struct.iter_unpack('>H', song_body)} == {
            0xF800,
            0x0010,
        }
        left = first['lcd-1']
        assert left[(48 * 160 + 28) * 2 :][:2] == b'\xf8\x00'
        assert first['lcd-3'][(48 * 160 + 8) * 2 :][:2] == b'\xf8\x00'
        assert left[:2] == b'\0\0'  # The rounded corner is clipped.
        upper_edge = (32 * 160 + 8) * 2
        lower_edge = (96 * 160 + 8) * 2
        assert left[upper_edge - 320 :][:2] == b'\0\x10'
        assert left[upper_edge:][:2] != b'\0\x10'
        assert left[lower_edge - 320 :][:2] != b'\0\x10'
        assert left[lower_edge:][:2] == b'\0\x10'
        assert left[(8 * 160 + 151) * 2 :][:2] == b'\0\x10'
        assert left[(119 * 160 + 151) * 2 :][:2] == b'\0\x10'
        assert left[(48 * 160 + 8) * 2 :][:2] != b'\0\x10'

        def chord(a: str, b: str) -> None:
            session.button(a, True)
            session.advance(session.time_us + 60000)
            press(b)
            session.button(a, False)
            session.advance(session.time_us + 120000)

        count = len([m for m in session.messages if m.kind == 'midi'])
        chord('d', 'e')
        assert session.frames != first
        chord('a', 'd')
        assert dict(session.frames) == first
        press('f')
        assert session.frames != first
        second = dict(session.frames)
        chord('a', 'e')
        assert session.frames != second
        chord('a', 'd')
        assert dict(session.frames) == second
        press('c')
        assert dict(session.frames) == first
        assert len([m for m in session.messages if m.kind == 'midi']) == count
        # The song's D+E override frees B from the setup's B+E chord.
        session.button('b', True)
        session.advance(session.time_us + 10000)
        assert [m.data for m in session.messages if m.kind == 'midi'][count:] == [
            b'\xc0\x01'
        ]
        session.button('b', False)
        session.advance(session.time_us + 120000)
        assert len([m for m in session.messages if m.kind == 'midi']) == count + 1
        # A is still part of A+D. A by itself fires when released.
        session.button('a', True)
        session.advance(session.time_us + 60000)
        assert len([m for m in session.messages if m.kind == 'midi']) == count + 1
        session.button('a', False)
        session.advance(session.time_us + 120000)
        assert [m.data for m in session.messages if m.kind == 'midi'][count:] == [
            b'\xc0\x01',
            b'\xc0\x00',
        ]
        press('f')  # Explicit patch colors style the scene around the song title.
        snapshot(2)
        assert session.frames != first
        press('f')  # Ordinary switch views inherit the same song defaults.
        snapshot(3)
        press('f')  # Empty position restores the overview and previews Next song.
        assert [m.data for m in session.messages if m.kind == 'midi'][-1] == b'\xc0\x0b'
        snapshot(4)
        press('f')  # The next song installs its controls with its own defaults.
        assert not [m for m in session.messages if m.kind == 'error']
        assert session.frames['lcd-2'][(48 * 160 + 8) * 2 :][:2] == b'\0\x10'
        press('f')  # The shared boundary separates the songs.
        press('f')  # Final song installs its own display defaults.
        song_body = session.frames['lcd-2'][32 * 160 * 2 : 96 * 160 * 2]
        assert {pixel for (pixel,) in struct.iter_unpack('>H', song_body)} == {
            0xF800,
            0x001F,
            0x0000,
            0xFFFF,
        }
        midi_count = len([m for m in session.messages if m.kind == 'midi'])
        chord('b', 'e')  # Browse to Songs and setlists from the active scene.
        press('c')
        press('a')  # The root wraps to Patch Chooser.
        press('c')
        press('a')  # Recall the chooser's patch using the pedal's physical label.
        snapshot(5)
        midi = [m.data for m in session.messages if m.kind == 'midi']
        assert len(midi) == midi_count + 1 and midi[-1] == b'\xc0\x62'
        chord('b', 'e')  # Use the setup's page-forward assignment to reach Songs.
        press('c')
        press('c')  # Resume performance without moving the cursor.
        assert len([m for m in session.messages if m.kind == 'midi']) == len(midi)
        assert not [m for m in session.messages if m.kind == 'error']
    path = tmp_path / 'rendered-song-styles.png'
    image.save(path)
    file_regression.check(
        path.read_bytes(), binary=True, extension='.png', basename='song-styles'
    )


BASE = Path(__file__).parents[1]
