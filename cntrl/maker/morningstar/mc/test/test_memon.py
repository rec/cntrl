"""Play and reopen Memon through the shared firmware emulator backend."""

import struct
from pathlib import Path
from typing import cast

import tomlkit

from cntrl.browser import compiler, compiler_inputs, resolved, setup_bundle
from cntrl.emulator import backend, cli
from cntrl.emulator.layout import EmulatorLayout
from cntrl.maker.morningstar.mc.emulator import profiles


def test_memon_uses_three_displays_and_recovers_high_score(tmp_path: Path) -> None:
    target = cli.load_target(profiles.export(None, 'mc6_pro', tmp_path / 'profile'))
    source = cast(
        'dict[str, object]', compiler_inputs.read_document(BASE / 'emulator/memon.toml')
    )
    assert isinstance(source, dict)
    pages = cast('dict[str, object]', source['pages'])
    pages['Time'] = {'type': 'time'}
    source['regions'] = {'main': {'pages': list(pages)}}
    source['page_settings'] = {
        'memon': {
            'channel': 3,
            'timeout': 1.0,
            'start_delay': '1.5 s',
            'round_delay': '1.5 s',
        }
    }
    raw = compiler.compile_show(source, {}, [], target)
    restored = tomlkit.parse(resolved.export(raw)).unwrap()
    assert restored['page_settings']['memon']['channel'] == 3
    assert restored['page_settings']['memon']['timeout'] == 1.0
    assert restored['page_settings']['memon']['start_delay'] == 1.5
    assert restored['page_settings']['memon']['round_delay'] == 1.5
    assert restored['page_settings']['memon']['note_duration'] == 0.5
    assert restored['page_settings']['memon']['gap_duration'] == 0.5
    assert restored['page_settings']['memon']['error_duration'] == 4.0
    assert restored['page_settings']['memon']['mono'] is True
    assert restored['pages']['Memon']['min_displays'] == 3
    bundle = tmp_path / 'setup.bin'
    bundle.write_bytes(
        setup_bundle.build({'memon': raw}, {'memon': source}, target.memory).pack()
    )
    executable = backend.build(target, tmp_path / 'native', BASE.parents[3])
    layout = EmulatorLayout.load(BASE / 'emulator/mc6-pro.toml')
    directory = tmp_path / 'session'
    with backend.Session(layout, target, executable, directory, bundle) as session:

        def tap(button: str) -> None:
            session.button(button, True)
            session.advance(session.time_us + 60_000)
            session.button(button, False)
            session.advance(session.time_us + 60_000)

        def packets() -> list[bytes]:
            return [
                m.data
                for m in session.messages
                if m.kind == 'midi' and m.endpoint == 'din'
            ]

        session.advance(1_000_000)
        idle = dict(session.frames)
        assert len(idle) == 3 and all(
            frame[:2] == b'\x00\x00' for frame in idle.values()
        )
        assert all(any(frame) for frame in idle.values())
        tap('c')
        session.advance(2_490_000)
        assert not packets()
        assert session.frames['lcd-3'] == idle['lcd-3']
        session.advance(2_600_000)
        cue, breath = packets()[-2:]
        assert cue[0] == 0x92 and cue[1] in (60, 64, 67, 70)
        assert breath == b'\xb2\x02\x64'
        note = next(m for m in session.messages if m.kind == 'memon-note')
        assert note.data == cue and note.value == 0
        assert session.frames['lcd-2'] != idle['lcd-2']
        session.advance(2_850_000)
        assert packets()[-2:] == [cue, breath]
        session.advance(3_050_000)
        assert packets()[-2:] == [bytes((0x82, cue[1], 0)), b'\xb2\x02\x00']
        assert session.frames['lcd-3'] == idle['lcd-3']
        answer = 'deab'[(60, 64, 67, 70).index(cue[1])]
        unlit = session.frames['lcd-2']
        session.button(answer, True)
        session.advance(session.time_us + 60_000)
        assert session.frames['lcd-2'] != unlit
        assert packets()[-2:] == [cue, breath]
        session.button(answer, False)
        session.advance(session.time_us + 60_000)
        assert any(
            struct.unpack_from('<I', f.read_bytes(), 4)[0] == 1
            for f in directory.glob('cntrl/memon-*.bin')
        )
        session.advance(5_490_000)
        assert [p for p in packets() if p[0] == 0x92] == [cue, cue]
        session.advance(5_650_000)
        assert [p for p in packets() if p[0] == 0x92] == [cue, cue, cue]
        session.advance(8_250_000)
        assert packets()[-2:] == [b'\x92\x3c\x64', b'\xb2\x02\x64']
        session.advance(9_250_000)
        assert packets()[-1] == b'\x92\x40\x64'
        assert [
            m.data for m in session.messages if m.kind == 'memon-note' and m.value
        ] == [b'\x92\x3c\x64', b'\x92\x40\x64']
        tap('f')
        assert packets()[-3:] == [b'\x82\x3c\x00', b'\x82\x40\x00', b'\xb2\x02\x00']
        assert session.tooltip_context[0] == 'status'
        for page in ('memon', 'time'):
            session.button('d', True)
            session.advance(session.time_us + 60_000)
            tap('f')
            session.button('d', False)
            session.advance(session.time_us + 60_000)
            assert session.tooltip_context[0] == page
        assert not [m.message for m in session.messages if m.kind == 'error']

    with backend.Session(layout, target, executable, directory, bundle) as session:
        session.advance(1_000_000)
        # A fresh run resets the score and round. The high score persists on the right.
        assert session.frames['lcd-1'] == idle['lcd-1']
        restored_frame = session.frames['lcd-3']
        assert (
            restored_frame[32 * 160 * 2 : 66 * 160 * 2]
            != idle['lcd-3'][32 * 160 * 2 : 66 * 160 * 2]
        )
        assert restored_frame[66 * 160 * 2 :] == idle['lcd-3'][66 * 160 * 2 :]


BASE = Path(__file__).parents[1]
