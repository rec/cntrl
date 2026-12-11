"""Shared looper configuration, editable export and capacity accounting."""

import struct
from pathlib import Path

import pytest
import tomlkit

from cntrl.browser import (
    compiler,
    compiler_errors,
    compiler_inputs,
    compiler_wire,
    display,
    layout,
    looper,
    midi_processing,
    models,
    resolved,
)


@pytest.fixture
def target() -> models.Target:
    return models.Target.model_validate(
        compiler_inputs.read_document(
            Path(__file__).parents[1] / 'firmware/test/target.json'
        )
    )


@pytest.mark.parametrize(
    ('anchor', 'order'),
    [('a', 'ADBECF'), ('c', 'CFBEAD'), ('d', 'DAEBFC'), ('f', 'FCEBDA')],
)
@pytest.mark.parametrize('switches', range(1, 7))
def test_recorder_scene_round_trip(
    target: models.Target, anchor: str, order: str, switches: int
) -> None:
    source = {
        'patches': {
            'take': {
                'operation': 'midi-recorder',
                'switches': switches,
                'filename': 'take.mid',
                'channels': [2],
                'inputs': ['din'],
                'outputs': ['trs'],
                'loops': 2,
            },
            'verse': {'scene': {anchor: 'take'}},
        },
    }
    data = compiler.compile_show(source, {}, [], target)
    exported = tomlkit.parse(resolved.export(data)).unwrap()
    assert models.MidiRecorder.model_validate(exported['patches']['take']) == (
        models.MidiRecorder.model_validate(source['patches']['take'])
    )
    assert exported['patches']['verse']['scene'] == {anchor: 'take'}
    assert compiler.compile_show(exported, {}, [], target) == data
    graph = resolved.graph_offset(data)
    _, _, count, *_ = compiler_wire.GRAPH.unpack_from(data, graph)
    nodes = struct.unpack_from(f'<{count}I', data, graph + compiler_wire.GRAPH.size)
    scene = next(graph + n + 4 for n in nodes if data[graph + n] == 10)
    assert data[scene + 66] == switches
    assert (
        ''.join(
            target.buttons[data[scene + 220 + i * compiler_wire.BINDING_RECORD_SIZE]]
            for i in range(switches)
        )
        == order[:switches]
    )


@pytest.mark.parametrize(
    ('scene', 'message'),
    [
        ({'b': 'take'}, 'requires extend'),
        ({'a': 'take', 'd': 'tap'}, 'already assigned'),
    ],
)
def test_recorder_footprint_rejects_ambiguous_or_overlapping_layouts(
    target: models.Target, scene: dict[str, str], message: str
) -> None:
    with pytest.raises(compiler_errors.CompilationError, match=message):
        compiler.compile_show(
            {
                'patches': {
                    'take': {'operation': 'midi-recorder', 'switches': 3},
                    'tap': {'operation': 'tap-tempo'},
                    'verse': {'scene': scene},
                }
            },
            {},
            [],
            target,
        )


def test_looper_settings_round_trip_without_a_page(target: models.Target) -> None:
    source = {
        'pages': {},
        'page_settings': {
            'looper': {
                'inputs': ['din'],
                'outputs': ['din'],
                'channels': [1, 3],
                'events': 512,
            }
        },
        'fill_in_styles': False,
    }
    data = compiler.compile_show(source, {}, [], target)
    exported = tomlkit.parse(resolved.export(data)).unwrap()
    assert compiler.compile_show(exported, {}, [], target) == data
    settings = models.Setup.model_validate(exported).page_settings.looper
    assert (
        settings is not None and settings.channels == [1, 3] and settings.events == 512
    )
    config = looper.pack(models.Setup.model_validate(source), target)
    expected = (
        looper.estimate_ram(config)
        + display.estimate_frame_ram(models.Setup.model_validate(source), target)
        + layout.estimate_ram(
            models.Setup.model_validate(source).pages,
            0,
            0,
            regions=0,
        )
        + midi_processing.estimate_ram(b'', endpoint_count=len(target.midi_endpoints))
    )
    assert resolved.arm_memory(data)['looper'] == looper.estimate_arm_ram(
        config, capture_contexts=2
    )
    instruments, patch_lists, patches = struct.unpack_from('<HHH', data, 12)
    metadata = 76 + instruments * 68 + patch_lists * 68 + patches * 82
    assert (
        struct.unpack_from('<I', data, metadata + compiler_wire.METADATA.size - 8)[0]
        == expected
    )


@pytest.mark.parametrize('field', ['inputs', 'outputs'])
def test_unavailable_looper_endpoints_are_rejected(
    target: models.Target, field: str
) -> None:
    with pytest.raises(compiler_errors.CompilationError, match='unavailable'):
        compiler.compile_show(
            {'page_settings': {'looper': {field: ['missing']}}}, {}, [], target
        )


def test_looper_page_and_phrase_reverse_are_rejected(target: models.Target) -> None:
    with pytest.raises(compiler_errors.CompilationError, match=r'pages\.loop\.type'):
        compiler.compile_show(
            {'pages': {'loop': {'type': 'midi-looper'}}}, {}, [], target
        )
    with pytest.raises(compiler_errors.CompilationError, match=r'patches\.edit'):
        compiler.compile_show(
            {
                'page_settings': {'looper': {}},
                'patches': {'edit': {'operation': 'midi-looper', 'action': 'reverse'}},
            },
            {},
            [],
            target,
        )


@pytest.mark.parametrize('events', [0, 65536, True])
def test_event_capacity_is_bounded(events: object) -> None:
    with pytest.raises(ValueError):
        models.LooperSettings.model_validate({'events': events})


def test_all_looper_actions_round_trip(
    target: models.Target,
) -> None:
    root = Path(__file__).parents[1] / 'firmware/test'
    source = compiler_inputs.read_document(root / 'looper.toml')
    assert isinstance(source, dict)
    data = compiler.compile_show(source, {}, [], target)
    assert data.hex() == (root / 'looper.golden').read_text().strip()
    exported = tomlkit.parse(resolved.export(data)).unwrap()
    assert compiler.compile_show(exported, {}, [], target) == data
    source['pages'] = {}
    source['patches']['finish'] = {'operation': 'midi-looper', 'action': 'finish-take'}
    data = compiler.compile_show(source, {}, [], target)
    assert (
        compiler.compile_show(
            tomlkit.parse(resolved.export(data)).unwrap(), {}, [], target
        )
        == data
    )
