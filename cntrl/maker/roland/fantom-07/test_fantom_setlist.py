"""Play the FANTOM example setlist through the shared firmware runtime."""

import struct
from pathlib import Path
from zlib import crc32

import tomlkit

from cntrl.browser import compiler, compiler_inputs, resolved, setup_bundle, songs
from cntrl.emulator import backend, cli
from cntrl.emulator.layout import EmulatorLayout
from cntrl.maker.morningstar.mc.emulator import profiles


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
        'definitions': profile['definitions'],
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
    instrument = profile['instruments']['fantom'] | {'programs': {'0': ['A001']}}
    source['instruments'] = {'fantom': instrument}
    source['patch_lists'] = {'Automatic': {'instrument': 'fantom'}}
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
