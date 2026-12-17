"""Play the FANTOM example setlist through the shared firmware runtime."""

import struct
from pathlib import Path
from zlib import crc32

from cntrl.browser import compiler, compiler_inputs, setup_bundle, songs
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
