"""Setup values survive compilation and retain their distinct sources."""

from pathlib import Path

import pytest
import tomlkit

from cntrl.browser import (
    compiler,
    compiler_errors,
    compiler_inputs,
    models,
    resolved,
    songs,
    values,
)


@pytest.fixture
def target() -> models.Target:
    return models.Target.model_validate(
        compiler_inputs.read_document(
            Path(__file__).parents[1] / 'firmware/test/target.json'
        )
    )


def test_values_export_numeric_and_boolean_operands(target: models.Target) -> None:
    data = compiler.compile_show(tomlkit.loads(EXAMPLE), {}, [], target)
    assert values.requires_values(data)
    exported = tomlkit.loads(resolved.export(data)).unwrap()
    assert exported['values'] == {'solo': {'initial': False}, 'saved': STORED}
    restore = exported['patches']['restore']
    assert restore['condition'] == {
        'all': [
            {'not': {'read': 'solo', 'unknown': False}},
            {
                'left': {'output': 'din', 'channel': 1, 'controller': 7},
                'below': {'counter': 'lead'},
            },
        ]
    }
    assert restore['then']['value'] == {'read': 'saved'}
    assert restore['else']['program'] == {
        'output': 'din',
        'channel': 1,
        'program': True,
    }
    assert exported['switches']['capture']['on']['patches'][1]['value'] == {
        'read': 'trigger'
    }
    assert 'button' not in exported['switches']['capture']
    rebuilt = compiler.compile_show(exported, {}, [], target)
    assert resolved.export(rebuilt) == resolved.export(data)


def test_relative_midi_write_marks_setup_even_without_named_values(
    target: models.Target,
) -> None:
    data = compiler.compile_show(
        {
            'patches': {
                'raise': {
                    'controller': 7,
                    'output': 'din',
                    'channel': 1,
                    'value': {'read': 'destination', 'add': 5, 'maximum': 110},
                }
            }
        },
        {},
        [],
        target,
    )
    assert values.requires_values(data)
    assert not values.requires_values(compiler.compile_show({}, {}, [], target))
    assert not values.requires_values(b'dummy setup')
    assert tomlkit.parse(resolved.export(data)).unwrap()['patches']['raise'][
        'value'
    ] == {
        'read': 'destination',
        'add': 5,
        'maximum': 110,
    }


@pytest.mark.parametrize(
    ('patch', 'error'),
    [
        ({'operation': 'set', 'target': 'saved', 'value': True}, 'wrong type'),
        ({'operation': 'set', 'target': 'saved', 'value': 128}, 'out of range'),
        ({'operation': 'toggle', 'target': 'saved'}, 'cannot be toggled'),
        ({'operation': 'reset', 'target': 'missing'}, 'unknown named value'),
        (
            {
                'operation': 'if',
                'condition': {'left': {'read': 'saved'}, 'below': False},
                'then': {'duration': '1 ms'},
            },
            'incompatible types',
        ),
        (
            {
                'operation': 'if',
                'condition': {'known': {'read': 'destination'}},
                'then': {'duration': '1 ms'},
            },
            'destination can only be read',
        ),
        (
            {'operation': 'set', 'target': 'saved', 'value': {'read': 'trigger'}},
            'requires a MIDI-only CC switch',
        ),
    ],
)
def test_incompatible_value_operands_are_rejected(
    target: models.Target, patch: dict[str, object], error: str
) -> None:
    with pytest.raises(compiler_errors.CompilationError, match=error):
        compiler.compile_show(
            {'values': {'saved': STORED}, 'patches': {'bad': patch}}, {}, [], target
        )


def test_midi_trigger_with_button_cannot_supply_required_value(
    target: models.Target,
) -> None:
    setup = tomlkit.loads(EXAMPLE).unwrap()
    setup['switches']['capture']['button'] = 'A'
    with pytest.raises(compiler_errors.CompilationError, match='MIDI-only CC switch'):
        compiler.compile_show(setup, {}, [], target)


def test_two_midi_only_triggers_can_use_the_same_capture(target: models.Target) -> None:
    setup = tomlkit.loads(EXAMPLE).unwrap()
    capture = setup['switches']['capture']
    setup['switches']['other_cc'] = capture | {
        'trigger': capture['trigger'] | {'number': 11}
    }
    data = compiler.compile_show(setup, {}, [], target)
    restored = tomlkit.parse(resolved.export(data)).unwrap()
    assert restored['switches']['other_cc']['trigger']['number'] == 11


def test_inlined_conditions_and_assignments_keep_shared_source_value(
    target: models.Target,
) -> None:
    other = {
        'values': {'saved': STORED},
        'patches': {
            'remember': {'operation': 'set', 'target': 'saved', 'value': 60},
            'restore': {
                'operation': 'if',
                'condition': {'left': {'read': 'saved'}, 'below': 100},
                'then': {
                    'controller': 7,
                    'output': 'din',
                    'channel': 1,
                    'value': {'read': 'saved'},
                },
            },
        },
    }
    setup = {
        'values': {'saved': STORED},
        'patches': {
            n: {'document': 'other', 'patch': n} for n in ('remember', 'restore')
        },
        'patch_lists': {'Values': ['remember', 'restore']},
    }
    data = compiler.compile_show(setup, {}, [], target, documents={'other': other})
    exported = tomlkit.parse(resolved.export(data)).unwrap()
    remember, restore = (
        exported['patches'][n]['patches'][0] for n in ('remember', 'restore')
    )
    imported = remember['target']
    assert imported != 'saved' and exported['values'][imported] == STORED
    assert restore['condition']['left'] == {'read': imported}
    assert restore['then']['value'] == {'read': imported}


def test_song_capture_restores_value_definitions(target: models.Target) -> None:
    setup = songs.Library.model_validate(
        {
            'values': {'saved': STORED},
            'songs': [
                {
                    'name': 'Solo',
                    'patches': [
                        {'operation': 'set', 'target': 'saved', 'value': 30},
                        {
                            'controller': 7,
                            'output': 'din',
                            'channel': 1,
                            'value': {'read': 'saved'},
                        },
                    ],
                }
            ],
        }
    )
    data = songs.encode(setup, target)
    restored = songs.decode(data)
    assert restored.values == setup.values
    assert restored.songs[0].patches == setup.songs[0].patches


def test_inlined_scene_label_reads_the_source_value(target: models.Target) -> None:
    other = {
        'values': {'saved': STORED},
        'patches': {'show': {'scene': {}, 'scene_status': 'Saved {value:saved}'}},
    }
    setup = {
        'values': {'saved': STORED | {'initial': 55}},
        'patches': {'show': {'patch': 'show', 'document': 'other'}},
        'patch_lists': {'Values': ['show']},
    }
    data = compiler.compile_show(setup, {}, [], target, documents={'other': other})
    restored = tomlkit.parse(resolved.export(data)).unwrap()
    imported = next(k for k in restored['values'] if k != 'saved')
    assert restored['values'][imported] == STORED
    status = restored['patches']['show']['patches'][0]['scene_status']
    assert status == 'Saved {value:' + imported + '}'
    assert status.encode() in data
    rebuilt = compiler.compile_show(restored, {}, [], target)
    assert status.encode() in rebuilt


def test_inlined_midi_label_keeps_the_source_route(target: models.Target) -> None:
    instrument = {'output': 'din', 'channel': 2, 'controllers': {'volume': 7}}
    other = {
        'instruments': {'keys': instrument},
        'patches': {'show': {'scene': {}, 'scene_status': 'Vol {midi:keys:volume}'}},
    }
    setup = {
        'instruments': {'keys': instrument | {'channel': 1}},
        'patches': {'show': {'patch': 'show', 'document': 'other'}},
        'patch_lists': {'Values': ['show']},
    }
    data = compiler.compile_show(setup, {}, [], target, documents={'other': other})
    restored = tomlkit.parse(resolved.export(data)).unwrap()
    alias = next(k for k in restored['instruments'] if k != 'keys')
    status = restored['patches']['show']['patches'][0]['scene_status']
    assert status == 'Vol {midi:' + alias + ':volume}'
    assert restored['instruments'][alias]['channel'] == 2
    rebuilt = compiler.compile_show(restored, {}, [], target)
    route = next(e.route for e in target.midi_endpoints if e.name == 'din')
    assert f'Vol {{midi:{route:02x}020704}}'.encode() in rebuilt


def test_value_widgets_resolve_named_and_midi_fields(target: models.Target) -> None:
    setup = {
        'values': {'saved': STORED},
        'instruments': {
            'keys': {'output': 'din', 'channel': 1, 'controllers': {'volume': 7}}
        },
        'patch_lists': {'Live': [{'program': 1}]},
        'patch_views': {'patch': {'fields': ['value:saved', 'midi:keys:volume']}},
    }
    data = compiler.compile_show(setup, {}, [], target)
    route = next(e.route for e in target.midi_endpoints if e.name == 'din')
    assert f'{{midi:{route:02x}010704}}'.encode() in data
    assert b'{value:saved}' in data


def test_switch_label_uses_midi_value_and_survives_export(
    target: models.Target,
) -> None:
    setup = {
        'instruments': {
            'keys': {'output': 'din', 'channel': 1, 'controllers': {'volume': 7}}
        },
        'switches': {
            'hold': {
                'button': 'A',
                'switch_label': 'Volume {midi:keys:volume}',
                'on': {'controller': 7, 'value': 70},
            },
        },
    }
    data = compiler.compile_show(setup, {}, [], target)
    route = next(e.route for e in target.midi_endpoints if e.name == 'din')
    assert values.requires_values(data)
    assert f'Volume {{midi:{route:02x}010704}}'.encode() in data
    exported = tomlkit.parse(resolved.export(data)).unwrap()
    assert exported['switches']['hold']['switch_label'] == 'Volume {midi:keys:volume}'
    assert compiler.compile_show(exported, {}, [], target) == data


STORED = {'initial': 80, 'minimum': 0, 'maximum': 127}
EXAMPLE = """
[values.solo]
initial = false

[values.saved]
initial = 80
minimum = 0
maximum = 127

[instruments.keys]
output = 'din'
channel = 1
controllers = {volume = 7}

[counters.lead]
type = 'control-change'
controller = 7
output = 'din'
channel = 1
initial = 90
minimum = 60
maximum = 110

[patches.restore]
operation = 'if'
condition = {all = [
    {not = {read = 'solo', unknown = false}},
    {left = {instrument = 'keys', controller = 'volume'}, below = {counter = 'lead'}},
]}
then = {controller = 'volume', value = {read = 'saved'}}
else = {program = {instrument = 'keys', program = true}}

[switches.capture]
trigger = {input = 'din', channel = 1, message = 'control-change', number = 7}
on = {patches = [
    {duration = '1 ms'},
    {operation = 'set', target = 'saved', value = {read = 'trigger'}},
]}
"""
