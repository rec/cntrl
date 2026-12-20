"""Play the FANTOM example setlist through the shared firmware runtime."""

import struct
from pathlib import Path
from zlib import crc32

import pytest
import tomlkit

from cntrl.browser import (
    compiler,
    compiler_errors,
    compiler_inputs,
    resolved,
    setup_bundle,
    songs,
)
from cntrl.browser.cli import compile_to_file
from cntrl.emulator import backend, cli
from cntrl.emulator.layout import EmulatorLayout
from cntrl.maker.morningstar.mc.emulator import profiles


def test_fantom_program_change_selects_and_rebinds_without_recall(
    tmp_path: Path,
) -> None:
    target = cli.load_target(profiles.export(None, 'mc6_pro', tmp_path / 'profile'))
    source = {
        'pages': {'browser': {'type': 'browser'}, 'monitor': {'type': 'midi-monitor'}},
        'regions': {'main': {'pages': ['browser', 'monitor']}},
        'use_animations': False,
        'midi': {'echo': {'from': 'din', 'to': 'din'}},
        'program_scenes': [
            {'input': 'din', 'channel': 16, 'program': 2, 'scene': 'River Road'},
            {'input': 'din', 'channel': 16, 'program': 1, 'scene': 'First Light'},
        ],
        'patches': {
            'First Light': {
                'patches': [{'program': 90, 'output': 'din', 'channel': 16}],
                'scene': {'A': 'soft'},
            },
            'River Road': {
                'patches': [{'program': 91, 'output': 'din', 'channel': 16}],
                'scene': {'A': 'loud'},
            },
            'soft': {'controller': 7, 'value': 30, 'output': 'din', 'channel': 1},
            'loud': {'controller': 7, 'value': 80, 'output': 'din', 'channel': 1},
        },
        'patch_lists': {'Rehearsal': ['First Light', 'River Road']},
    }
    data = compiler.compile_show(source, {}, [], target)
    exported = tomlkit.parse(resolved.export(data)).unwrap()
    assert exported['program_scenes'] == source['program_scenes']
    assert compiler.compile_show(exported, {}, [], target) == data
    duplicate = [source['program_scenes'][0]] * 2
    with pytest.raises(
        compiler_errors.CompilationError, match='duplicate Program Change'
    ):
        compiler.compile_show(source | {'program_scenes': duplicate}, {}, [], target)

    setup = tmp_path / 'setup.bin'
    setup.write_bytes(
        setup_bundle.build({'show': data}, {'show': source}, target.memory).pack()
    )
    root = Path(__file__).resolve().parents[4]
    executable = backend.build(target, tmp_path / 'native', root)
    layout = EmulatorLayout.load(
        root / 'cntrl/maker/morningstar/mc/emulator/mc6-pro.toml'
    )

    with backend.Session(
        layout, target, executable, tmp_path / 'session', setup
    ) as session:

        def press(button: str) -> None:
            session.button(button, True)
            session.advance(session.time_us + 60_000)
            session.button(button, False)
            session.advance(session.time_us + 400_000)

        def output_since(start: int) -> list[bytes]:
            messages = session.messages[start:]
            assert not [m for m in messages if m.kind == 'error']
            return [m.data for m in messages if m.kind == 'midi']

        session.advance(1_000_000)
        for endpoint, message, forwarded, volume in (
            ('din', b'\xcf\x00', [], 30),
            ('din', b'\xcf\x01', [], 80),
            ('din', b'\xcf\x01', [], 80),
            ('din', b'\xce\x00', [b'\xce\x00'], 80),
            ('din', b'\xcf\x20', [b'\xcf\x20'], 80),
            ('usb-device', b'\xcf\x00', [], 80),
        ):
            start = len(session.messages)
            session.midi(endpoint, message)
            session.advance(session.time_us + 400_000)
            assert output_since(start) == forwarded
            start = len(session.messages)
            press('a')
            assert output_since(start) == [bytes((0xB0, 7, volume))]

        press('f')
        start = len(session.messages)
        press('a')
        assert output_since(start) == [b'\xcf\x59']

        press('f')
        press('f')
        assert session.tooltip_context[0] == 'midi-monitor'
        start = len(session.messages)
        session.midi('din', b'\xcf\x01')
        session.advance(session.time_us + 400_000)
        assert output_since(start) == []


def test_rehearsal_preview_plays_and_cancels_the_bundled_phrase(tmp_path: Path) -> None:
    rehearsal = Path(__file__).with_name('rehearsal')
    command = cli.Emulate(
        setup=rehearsal / 'rehearsal.toml',
        storage=tmp_path / 'session',
        source_root=Path(__file__).resolve().parents[4],
    )
    layout, target, executable, storage, setup = cli.session_inputs(
        command, compile_to_file
    )
    compiled = setup_bundle.unpack(setup.read_bytes())['rehearsal']
    assert resolved.arm_memory(compiled)['arpeggiator'] == 0
    phrase = rehearsal / 'rehearsal-phrase.mid'
    assert phrase.read_bytes() == bytes.fromhex(
        phrase.with_suffix('.mid.txt').read_text()
    )
    assert (storage / 'cntrl/midi' / phrase.name).read_bytes() == phrase.read_bytes()
    cli.prepare(command, compile_to_file)

    with backend.Session(layout, target, executable, storage, setup) as session:

        def tap(button: str) -> None:
            session.button(button, True)
            session.advance(session.time_us + 60_000)
            session.button(button, False)
            session.advance(session.time_us + 60_000)

        def midi_since(start: int) -> list[bytes]:
            messages = session.messages[start:]
            assert not [m for m in messages if m.kind == 'error']
            return [m.data for m in messages if m.kind == 'midi']

        session.advance(1_000_000)
        session.midi('din', b'\xcf\0')
        session.advance(session.time_us + 100_000)
        start = len(session.messages)
        tap('b')
        assert b''.join(midi_since(start)) == bytes.fromhex(
            'f0 41 10 00 00 00 5b 12 01 00 00 13 00 00 00 01 6b f7'
        )

        start = len(session.messages)
        tap('d')
        session.advance(session.time_us + 1_000_000)
        assert midi_since(start) == [
            bytes((0xB0 + channel, 11, level))
            for level in (96, 64, 32, 0)
            for channel in (0, 1, 11)
        ]
        start = len(session.messages)
        tap('e')
        assert midi_since(start) == [bytes((0xB0 + c, 11, 127)) for c in (0, 1, 11)]

        start = len(session.messages)
        tap('c')
        assert midi_since(start) == [b'\x9b\x3c\x58']
        session.midi('din', b'\xcf\x01')
        session.advance(session.time_us + 1_500_000)
        assert midi_since(start) == [b'\x9b\x3c\x58', b'\x8b\x3c\x00']

        start = len(session.messages)
        tap('c')
        session.advance(session.time_us + 1_500_000)
        assert [m[1] for m in midi_since(start) if m[0] == 0x9B] == [60, 67, 64, 72]

        start = len(session.messages)
        tap('d')
        assert midi_since(start) == [b'\xb0\x5b\x46']

        for _ in range(5):
            if session.tooltip_context[0] == 'arpeggiator':
                break
            tap('f')
        assert session.tooltip_context[0] == 'arpeggiator'
        tap('b')
        start = len(session.messages)
        session.midi('din', bytes.fromhex('9e 3c 60 9e 40 60 9e 43 60'))
        session.advance(session.time_us + 750_000)
        assert {m[1] for m in midi_since(start) if m[0] == 0x9B} == {60, 64, 67}

        sounding = None
        for _ in range(25):
            start = len(session.messages)
            session.advance(session.time_us + 10_000)
            packets = midi_since(start)
            if packets and packets[-1][0] == 0x9B:
                sounding = packets[-1][1]
                break
        assert sounding is not None
        start = len(session.messages)
        session.midi('din', b'\xcf\x00')
        session.advance(session.time_us + 750_000)
        assert midi_since(start) == [bytes((0x8B, sounding, 0))]


def test_fantom_setlist_learns_and_recalls_a_new_scene(tmp_path: Path) -> None:
    target = cli.load_target(profiles.export(None, 'mc6_pro', tmp_path / 'profile'))
    source = {
        'pages': {'songs': {'type': 'songs-and-setlists'}},
        'use_animations': False,
    }
    setup = tmp_path / 'setup.bin'
    raw = compiler.compile_show(source, {}, [], target)
    setup.write_bytes(
        setup_bundle.build({'show': raw}, {'show': source}, target.memory).pack()
    )
    library = songs.Library.model_validate(
        compiler_inputs.read_document(Path(__file__).with_name('songs.toml'))
    )
    data = songs.encode(library, target)
    assert songs.encode(songs.decode(data), target) == data

    storage = tmp_path / 'session'
    folder = storage / 'cntrl' / 'songs'
    folder.mkdir(parents=True)
    header = struct.pack('<4sIIII', b'CSG8', 1, len(data), crc32(data), 0)
    (folder / '0.bin').write_bytes(
        header + struct.pack('<I', crc32(header)) + data + b'DONE'
    )

    root = Path(__file__).resolve().parents[4]
    executable = backend.build(target, tmp_path / 'native', root)
    layout = EmulatorLayout.load(
        root / 'cntrl/maker/morningstar/mc/emulator/mc6-pro.toml'
    )

    def press(session: backend.Session, button: str) -> None:
        session.button(button, True)
        session.advance(session.time_us + 60_000)
        session.button(button, False)
        session.advance(session.time_us + 400_000)

    with backend.Session(layout, target, executable, storage, setup) as session:
        session.advance(1_000_000)
        for button in 'cbbccbbcd':  # Songs, First Light, Edit patches, Learn Patch.
            press(session, button)

        session.midi('din', b'\xbf\x00\x55\xbf\x20\x00\xcf\x25')
        session.advance(session.time_us + 400_000)
        press(session, 'f')
        press(session, 'd')  # Arm again after cancelling the capture of A038.

        # A Tone bank, the wrong channel and a bare Program Change cannot be saved.
        for midi in (
            b'\xbf\x00\x57\xbf\x20\x01\xcf\x24',
            b'\xbe\x00\x55\xbe\x20\x01\xce\x24',
            b'\xcf\x24',
        ):
            session.midi('din', midi)
            press(session, 'c')
        assert not (folder / '1.bin').exists()

        # B037 is absent from both the active setup and the original song library.
        session.midi('din', b'\xbf\x00\x55\xf8\xbf\x20\x01\xcf\x24')
        session.advance(session.time_us + 400_000)
        press(session, 'c')
        assert not [m for m in session.messages if m.kind == 'error']

    saved = (folder / '1.bin').read_bytes()
    assert saved[-4:] == b'DONE'
    restored = songs.decode(saved[24:-4])
    learned = restored.songs[0].patches[1]
    assert (learned['bank'], learned['program']) == (1, 37)
    assert songs.decode(songs.encode(restored, target)).songs[0].patches[1] == learned

    with backend.Session(layout, target, executable, storage, setup) as session:
        session.advance(1_000_000)
        for button in 'cbcc':  # Songs and setlists, Setlists, FANTOM Rehearsal.
            press(session, button)
        assert not [m for m in session.messages if m.kind == 'error']
        assert not [m for m in session.messages if m.kind == 'midi']
        for scene in [(0, 0), (1, 36), (1, 1), (0, 0), None, (1, 0), (0, 1), (1, 0)]:
            start = len(session.messages)
            press(session, 'f')
            messages = session.messages[start:]
            assert not [m for m in messages if m.kind == 'error']
            midi = [m.data for m in messages if m.kind == 'midi']
            if scene is None:
                assert midi == []
                continue
            bank, program = scene
            assert midi == [
                b'\xbf\x00\x55',
                bytes([0xBF, 32, bank]),
                bytes([0xCF, program]),
            ]


def test_learn_patch_starts_a_song_and_builds_browser_lists_from_a_bank_map(
    tmp_path: Path,
) -> None:
    target = cli.load_target(profiles.export(None, 'mc6_pro', tmp_path / 'profile'))
    profile = tomlkit.parse(Path(__file__).with_name('songs.toml').read_text()).unwrap()
    source = {
        'pages': {
            'browser': {'type': 'browser'},
            'songs': {'type': 'songs-and-setlists'},
        },
        'regions': {'main': {'pages': ['songs', 'browser']}},
        'instruments': profile['instruments'],
        'use_animations': False,
    }
    raw = compiler.compile_show(source, {}, [], target)
    setup = tmp_path / 'setup.bin'
    setup.write_bytes(
        setup_bundle.build({'show': raw}, {'show': source}, target.memory).pack()
    )
    root = Path(__file__).resolve().parents[4]
    executable = backend.build(target, tmp_path / 'native', root)
    layout = EmulatorLayout.load(
        root / 'cntrl/maker/morningstar/mc/emulator/mc6-pro.toml'
    )
    storage = tmp_path / 'session'

    def press(session: backend.Session, buttons: str) -> None:
        for button in buttons:
            session.button(button, True)
            session.advance(session.time_us + 60_000)
            session.button(button, False)
            session.advance(session.time_us + 400_000)

    def start_learning(session: backend.Session) -> None:
        session.advance(1_000_000)
        if session.tooltip_context[0] == 'browser':
            press(session, 'f')
        assert session.tooltip_context[0] == 'songs-and-setlists'
        press(session, 'caac')  # Open Songs, browse backward to Learn Patch, arm.

    def select_sound(session: backend.Session, bank: int, program: int) -> None:
        session.midi('din', bytes([0xBF, 0, 85, 0xBF, 32, bank, 0xCF, program - 1]))
        session.advance(session.time_us + 400_000)

    def export_saved_show() -> str:
        slots = (storage / 'cntrl' / 'setups' / 'bundle').glob('*.bin')
        saved = max(
            (p.read_bytes() for p in slots),
            key=lambda b: struct.unpack_from('<I', b, 4)[0],
        )
        assert saved.endswith(b'DONE')
        return resolved.export(setup_bundle.unpack(saved[96:-4])['show'])

    with backend.Session(layout, target, executable, storage, setup) as session:
        start_learning(session)
        select_sound(session, 1, 37)
        press(session, 'ccf')  # Save to, New song, cancel naming.
        assert not session.editing_name
        press(session, 'cc')  # New song, confirm default name.
        assert not [m for m in session.messages if m.kind == 'error']
        press(session, 'ffbcccf')  # From Edit steps, create a setlist and add Song 1.

    song_slots = (storage / 'cntrl' / 'songs').glob('*.bin')
    journal = max(
        (p.read_bytes() for p in song_slots),
        key=lambda b: struct.unpack_from('<I', b, 4)[0],
    )
    library = songs.decode(journal[24:-4])
    assert [song.name for song in library.songs] == ['Song 1']
    assert [(p['bank'], p['program']) for p in library.songs[0].patches] == [(1, 37)]
    assert [entry.songs for entry in library.setlists] == [['Song 1']]

    for bank, program, buttons in [(0, 3, 'cbcc'), (1, 5, 'cbcc'), (1, 7, 'cbbc')]:
        with backend.Session(layout, target, executable, storage, setup) as session:
            start_learning(session)
            select_sound(session, bank, program)
            press(session, buttons)
            session.advance(session.time_us + 2_000_000)
            assert not [m for m in session.messages if m.kind == 'error']

    exported = tomlkit.parse(export_saved_show()).unwrap()
    assert {
        name: [(p['bank'], p['program']) for p in patches]
        for name, patches in exported['patch_lists'].items()
    } == {'Patch list 1': [(0, 3), (1, 7)], 'Patch list 2': [(1, 5)]}
    compiler.compile_show(exported, {}, [], target)

    with backend.Session(layout, target, executable, storage, setup) as session:
        session.advance(1_000_000)
        if session.tooltip_context[0] == 'songs-and-setlists':
            press(session, 'f')
        assert session.tooltip_context[0] == 'browser'
        press(session, 'abaea')  # Two patches from the first list, one from the next.
        assert [m.data for m in session.messages if m.kind == 'midi'] == [
            b'\xbf\x00\x55',
            b'\xbf\x20\x00',
            b'\xcf\x02',
            b'\xbf\x00\x55',
            b'\xbf\x20\x01',
            b'\xcf\x06',
            b'\xbf\x00\x55',
            b'\xbf\x20\x01',
            b'\xcf\x04',
        ]

    # Appending to an automatic list must export all its entries, including a
    # learned address outside the catalogue, as a recompilable explicit list.
    instrument = profile['instruments']['fantom07-scenes'] | {
        'programs': {'0': ['A001']}
    }
    source['instruments'] = {'fantom07-scenes': instrument}
    source['patch_lists'] = {'Automatic': {'instrument': 'fantom07-scenes'}}
    raw = compiler.compile_show(
        source, {}, [], target, include_patch_list_programs=True
    )
    setup.write_bytes(
        setup_bundle.build({'show': raw}, {'show': source}, target.memory).pack()
    )
    with backend.Session(layout, target, executable, storage, setup) as session:
        start_learning(session)
        select_sound(session, 1, 37)
        press(session, 'cbbc')
        assert not [m for m in session.messages if m.kind == 'error']
    exported = tomlkit.parse(export_saved_show()).unwrap()
    assert [
        (p['bank'], p['program']) for p in exported['patch_lists']['Automatic']
    ] == [(0, 1), (1, 37)]
    compiler.compile_show(exported, {}, [], target)
