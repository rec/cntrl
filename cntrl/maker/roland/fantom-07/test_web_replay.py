"""Exercise the browser demo replay through the native and WebAssembly hosts."""

from __future__ import annotations

import json
import struct
import subprocess
from pathlib import Path
from shutil import which

import pytest

from cntrl.browser import project
from cntrl.browser.cli import compile_to_file
from cntrl.browser.layout import PAGE_TYPES
from cntrl.emulator import backend, cli, web_demo, web_state
from cntrl.emulator.replay import Scenario


@pytest.fixture(scope='module')
def native_replay(
    tmp_path_factory: pytest.TempPathFactory,
) -> ReplayResult:
    root = Path(__file__).resolve().parents[4]
    work = tmp_path_factory.mktemp('scene-arp-replay')
    command = cli.Emulate(
        setup=REHEARSAL / 'browser-demo.toml',
        storage=work,
        source_root=root,
    )
    layout, target, binary, storage, setup = cli.session_inputs(
        command, compile_to_file
    )
    scenario = Scenario.load(REHEARSAL / 'scene-arp-replay.toml')
    requests: list[str] = []
    pages: list[int] = []
    with backend.Session(layout, target, binary, storage, setup) as session:

        def record(request: bytes) -> None:
            requests.append(request.hex())
            pages.append(PAGE_TYPES.index(session.tooltip_context[0]))

        session.request_record = record
        scenario.run(session)
        session.request_record = None
        assert not [m for m in session.messages if m.kind == 'error']
        routes = {e.name: e.route for e in target.midi_endpoints}
        midi = [
            (m.time_us, routes[m.endpoint], m.data.hex())
            for m in session.messages
            if m.kind == 'midi'
        ]
    return requests, pages, midi


def test_scene_arp_replay_on_desktop(native_replay: ReplayResult) -> None:
    requests, pages, midi = native_replay
    focus = {
        struct.unpack_from('<Q', bytes.fromhex(r), 1)[0]: PAGE_TYPES[p]
        for r, p in zip(requests, pages, strict=True)
        if r.startswith('01')
    }
    expected_focus = {
        2_900_000: 'arpeggiator',
        4_600_000: 'browser',
        5_100_000: 'midi-monitor',
        6_700_000: 'browser',
        7_100_000: 'switches',
        8_300_000: 'switches',
    }
    assert {t: focus[t] for t in expected_focus} == expected_focus

    def notes(start: int, end: int) -> list[str]:
        return [
            data for t, _, data in midi if start <= t < end and data.startswith('9b')
        ]

    assert {int(n[2:4], 16) for n in notes(3_300_000, 4_100_000)} == {60, 64, 67}
    assert notes(4_200_000, 4_600_000)  # Arpeggiator continues after leaving its page.
    assert notes(4_700_000, 5_100_000)  # It also continues with MIDI Monitor open.
    assert notes(6_050_000, 6_700_000)  # Returning to Browser leaves it running.

    synth_change = 7_830_000
    after_pedal_change = notes(6_850_000, synth_change)
    assert after_pedal_change
    assert any(
        6_700_000 <= t < 7_100_000 and data.startswith('b001') for t, _, data in midi
    )
    assert any(7_100_000 <= t < 7_200_000 and data == 'b00b7f' for t, _, data in midi)

    # The synth changes scene while the last arpeggiated note is sounding.
    pitch = after_pedal_change[-1][2:4]
    assert any(t == synth_change and data == f'8b{pitch}00' for t, _, data in midi)
    assert not notes(synth_change, 9_000_001)
    layer_sysex = ''.join(data for t, _, data in midi if 8_300_000 <= t < 8_400_000)
    assert layer_sysex == 'f041100000005b1201000013000000006cf7'


def test_web_gui_replays_the_desktop_scene_arp_inputs(
    native_replay: ReplayResult, tmp_path: Path
) -> None:
    emcc, node = which('em++'), which('node')
    if emcc is None or node is None:
        pytest.skip('Web replay requires Emscripten and Node.js')
    requests, pages, midi = native_replay
    output = tmp_path / 'web'
    web_demo.build(
        web_demo.WebDemo(
            setup=REHEARSAL / 'browser-demo.toml',
            output=output,
            title='CNTRL scene replay',
            emcc=emcc,
        )
    )
    web_demo.build(
        web_demo.WebDemo(
            setup=REHEARSAL / 'rehearsal.toml',
            output=output,
            demo='rehearsal',
            title='CNTRL rehearsal',
            emcc=str(tmp_path / 'unused-compiler'),
        )
    )
    assert len(list(output.rglob('emulator.wasm'))) == 1
    assert len(list(output.rglob('emulator.data'))) == 1
    result = subprocess.run(
        [node, str(REHEARSAL / 'replay-web.mjs'), str(output)],
        input=json.dumps(requests),
        text=True,
        encoding='utf-8',
        capture_output=True,
        check=False,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        'pages': pages,
        'midi': [list(m) for m in midi],
    }


def test_web_state_boots_selected_setup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    node = which('node')
    if node is None or which('em++') is None:
        pytest.skip('Web replay requires Emscripten and Node.js')
    project.create(tmp_path, 'Concert', 'mc6-pro')
    project.add_setup(tmp_path, 'Acoustic')
    project.add_setup(tmp_path, 'Keyboard', sources=[REHEARSAL / 'browser-demo.toml'])

    def replay(site: Path, name: str) -> None:
        subprocess.run(
            [node, str(REHEARSAL / 'check-web.mjs'), str(site / name)],
            check=True,
            timeout=120,
        )

    monkeypatch.setattr(web_state, 'preview', replay)
    web_state.run(tmp_path, project.state_file(tmp_path), publish=False)


type ReplayResult = tuple[list[str], list[int], list[tuple[int, int, str]]]
REHEARSAL = Path(__file__).with_name('rehearsal')
