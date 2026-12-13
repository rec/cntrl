"""Shared MIDI state and selection hooks use the normal compiled switch path."""

from pathlib import Path

import pytest
import tomlkit

from cntrl.browser import compiler, compiler_inputs, models, resolved
from cntrl.firmware import native_tests


@pytest.mark.parametrize(
    ('step', 'reason'),
    [
        ({'patch': 'alias'}, 'duplicate resolved actions'),
        (
            {
                'patches': [
                    {'patch': 'boost'},
                    {'output': 'din', 'channel': 1, 'controller': 8, 'value': 127},
                ]
            },
            'observable MIDI states can match simultaneously',
        ),
    ],
)
def test_multistate_rejects_steps_that_cannot_be_distinguished(
    step: dict[str, object], reason: str
) -> None:
    target = models.Target.model_validate(
        compiler_inputs.read_document(Path('firmware/test/target.json'))
    )
    show = {
        'patches': {
            'boost': {'output': 'din', 'channel': 1, 'controller': 7, 'value': 127},
            'alias': 'boost',
        },
        'switches': {
            'test': {
                'button': 'A',
                'mode': 'cycle',
                'steps': [{'patch': 'boost'}, step],
            }
        },
    }
    with pytest.raises(ValueError, match=reason):
        compiler.compile_show(show, {}, [], target)


@pytest.mark.parametrize(
    ('source', 'state', 'reason'),
    [
        ('recorder', 'playing', 'unknown recorder state'),
        ('looper', 'ready', 'unknown looper state'),
        ('looper', 'empty', 'requires page_settings.looper'),
    ],
)
def test_invalid_transition_sources_are_rejected(
    source: str, state: str, reason: str
) -> None:
    target = models.Target.model_validate(
        compiler_inputs.read_document(Path('firmware/test/target.json'))
    )
    transition = {'source': source, 'transitions': {state: {'duration': 0.1}}}
    with pytest.raises(ValueError, match=reason):
        compiler.compile_show({'multistates': {'test': transition}}, {}, [], target)


def test_shared_state_and_selection_hooks(tmp_path: Path) -> None:
    root = Path(__file__).parents[1]
    target = models.Target.model_validate(
        compiler_inputs.read_document(root / 'firmware/test/target.json')
    )

    def cc(control: int, value: int) -> dict[str, object]:
        return {'output': 'din', 'channel': 1, 'controller': control, 'value': value}

    show = {
        'patches': {'loud': cc(7, 127)},
        'switches': {
            'first': {
                'button': 'A',
                'mode': 'cycle',
                'steps': [{'patch': 'loud'}, cc(7, 0)],
                'enter': {'action': cc(20, 1)},
                'exit': cc(20, 0),
            },
            'alias': {
                'button': 'B',
                'mode': 'cycle',
                'steps': [{'patch': 'loud'}, cc(7, 0)],
                'enter': {'action': cc(21, 1), 'override': True},
                'exit': cc(21, 0),
            },
            'program': {
                'button': 'C',
                'on': {'output': 'din', 'channel': 1, 'program': 5},
            },
            'compound': {
                'button': 'D',
                'on': {'patches': [{'patch': 'loud'}, cc(10, 64)]},
            },
            'derived': {
                'button': 'E',
                'mode': 'cycle',
                'steps': [{'parent': 'loud', 'value': 32}, cc(7, 0)],
                'enter': {'action': cc(22, 1)},
                'exit': cc(22, 0),
            },
        },
    }
    data = compiler.compile_show(show, {}, [], target)
    exported = tomlkit.parse(resolved.export(data)).unwrap()
    assert compiler.compile_show(exported, {}, [], target) == data
    fixture = tmp_path / 'state.bin'
    fixture.write_bytes(data)
    momentary = {
        'switches': {
            'held': {
                'button': 'A',
                'mode': 'momentary',
                'on': cc(7, 127),
                'off': cc(7, 0),
                'enter': {'action': cc(20, 1)},
                'exit': cc(20, 0),
            },
            'other': {'button': 'B', 'on': cc(8, 1)},
        }
    }
    held_fixture = tmp_path / 'held.bin'
    held_fixture.write_bytes(compiler.compile_show(momentary, {}, [], target))
    cycles = {
        'A': {
            'mode': 'cycle',
            'steps': [cc(23, v) for v in (1, 5, 9)],
            'trigger': {
                'input': 'din',
                'channel': 2,
                'message': 'note-on',
                'number': 60,
                'consume': True,
            },
        },
        'B': {
            'mode': 'cycle',
            'advance': 'release',
            'steps': [cc(24, v) for v in (10, 20)],
        },
        'C': {
            'mode': 'cycle',
            'advance': 'both',
            'steps': [cc(25, v) for v in (11, 40, 100)],
        },
        'D': {'mode': 'cycle', 'steps': 'timing'},
        'E': {'mode': 'cycle', 'steps': 'timing'},
    }
    cycle_setup = {
        'multistates': {'timing': [{'duration': 0.001}, {'duration': 0.002}]},
        'switches': {k: {'button': k, **v} for k, v in cycles.items()},
        'patches': {
            'cycle_scene': {
                'scene': cycles,
                'patches': [cc(23, 5)],
            },
            'cleanup_scene': {
                'scene': {'A': cycles['A']},
                'patches': [cc(23, 5)],
                'cleanup': cc(23, 0),
            },
        },
        'patch_lists': {'Live': ['cycle_scene']},
    }
    cycle_data = compiler.compile_show(cycle_setup, {}, [], target)
    restored = tomlkit.parse(resolved.export(cycle_data)).unwrap()
    assert restored['switches']['B']['advance'] == 'release'
    assert restored['switches']['A']['trigger'] == cycles['A']['trigger']
    assert restored['patches']['cycle_scene']['scene']['C']['advance'] == 'both'
    assert restored['patches']['cycle_scene']['scene']['D']['steps'] == 'timing'
    assert restored['switches']['E']['steps'] == 'timing'
    assert compiler.compile_show(restored, {}, [], target) == cycle_data
    cycle_fixture = tmp_path / 'cycle.bin'
    cycle_fixture.write_bytes(cycle_data)
    controls = {
        'A': {'mode': 'cycle', 'steps': 'phrase', 'trigger': cycles['A']['trigger']},
        'B': {'mode': 'cycle', 'steps': 'take'},
        'C': {'mode': 'cycle', 'steps': 'monitor'},
    }
    live = {
        'page_settings': {'looper': {}},
        'patches': {
            'start': {'operation': 'midi-looper', 'action': 'record'},
            'finish': {'operation': 'midi-looper', 'action': 'finish-take'},
            'toggle': {'operation': 'midi-looper', 'action': 'play-stop'},
            'performance': {'scene': controls},
        },
        'multistates': {
            'phrase': {
                'source': 'looper',
                'transitions': {
                    'empty': 'start',
                    'recording': 'finish',
                    'playing': 'toggle',
                    'stopped': 'toggle',
                },
            },
            'take': {
                'source': 'recorder',
                'transitions': {'ready': cc(21, 0), 'recording': cc(21, 1)},
            },
            'monitor': {'source': 'looper', 'transitions': {'recording': cc(22, 1)}},
        },
        'switches': {k: {'button': k, **v} for k, v in controls.items()},
    }
    live_data = compiler.compile_show(live, {}, [], target)
    restored = tomlkit.parse(resolved.export(live_data)).unwrap()
    assert (
        restored['multistates']['phrase']['transitions']['playing']['patch'] == 'toggle'
    )
    assert restored['switches']['C']['steps'] == 'monitor'
    assert compiler.compile_show(restored, {}, [], target) == live_data
    live_fixture = tmp_path / 'live.bin'
    live_fixture.write_bytes(live_data)
    executable = tmp_path / 'state'
    native_tests.compile_native(
        [
            'c++',
            '-std=c++17',
            '-Wall',
            '-Wextra',
            '-Werror',
            '-fsanitize=address,undefined',
            f'-I{root / "firmware/include"}',
            str(root / 'firmware/test/test_switch_state.cpp'),
            '-o',
            str(executable),
        ],
        check=True,
    )
    native_tests.run_native(
        [
            str(executable),
            str(fixture),
            str(held_fixture),
            str(cycle_fixture),
            str(live_fixture),
        ],
        check=True,
    )


@pytest.mark.parametrize(
    'hook',
    [
        {'enter': {'action': {'controller': 7, 'value': 1}, 'override': 'yes'}},
        {'enter': {'action': {'patch': 'missing'}}},
        {'enter': {'action': {'operation': 'back'}}},
        {'exit': {'operation': 'back'}},
    ],
)
def test_invalid_selection_hooks_are_rejected(hook: dict[str, object]) -> None:
    target = models.Target.model_validate(
        compiler_inputs.read_document(Path('firmware/test/target.json'))
    )
    show = {
        'switches': {
            'test': {'button': 'A', 'on': {'operation': 'brightness', 'value': 3}}
            | hook
        }
    }
    with pytest.raises(ValueError):
        compiler.compile_show(show, {}, [], target)
