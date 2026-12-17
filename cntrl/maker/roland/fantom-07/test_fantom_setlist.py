"""Play the FANTOM example setlist through the shared firmware runtime."""

import struct
from pathlib import Path
from zlib import crc32

from cntrl.browser import compiler, compiler_inputs, setup_bundle, songs
from cntrl.emulator import backend, cli
from cntrl.emulator.layout import EmulatorLayout
from cntrl.maker.morningstar.mc.emulator import profiles


def test_fantom_setlist_sends_bank_select_before_each_program(tmp_path: Path) -> None:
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
    with backend.Session(layout, target, executable, storage, setup) as session:

        def press(button: str) -> None:
            session.button(button, True)
            session.advance(session.time_us + 60_000)
            session.button(button, False)
            session.advance(session.time_us + 400_000)

        session.advance(1_000_000)
        press('c')  # Songs and setlists.
        press('b')  # Browse to Setlists.
        press('c')  # Open Setlists.
        press('c')  # FANTOM Rehearsal.
        assert not [m for m in session.messages if m.kind == 'error']
        assert not [m for m in session.messages if m.kind == 'midi']
        for scene in [(0, 0), (1, 1), (0, 0), None, (1, 0), (0, 1), (1, 0)]:
            start = len(session.messages)
            press('f')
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
