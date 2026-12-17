"""Compact program lists retain MIDI addresses and explicit program selections."""

from copy import deepcopy
from pathlib import Path

import pytest
import tomlkit

from cntrl.browser import (
    compiler,
    compiler_errors,
    compiler_inputs,
    data_files,
    global_config,
    models,
    resolved,
)


@pytest.fixture
def target() -> models.Target:
    return models.Target.model_validate(
        compiler_inputs.read_document(Path('firmware/test/target.json'))
    )


@pytest.fixture
def show() -> dict[str, object]:
    return {
        'instruments': {
            'synth': {
                'output': 'din',
                'channel': 1,
                'programs': [
                    'Flute',
                    {},
                    {'name': 'Lead', 'tags': 'synth: solo, bright'},
                ],
            }
        },
        'patch_lists': {'Live': [{'program': 'Flute'}, {'program': 'Lead'}]},
    }


def test_flat_program_list_preserves_holes_and_omits_bank_selection(
    show: dict[str, object], target: models.Target
) -> None:
    before = deepcopy(show)
    data = compiler.compile_show(show, {}, [], target)
    assert show == before
    first, third = resolved.patch(data, 0), resolved.patch(data, 1)
    assert (first['program'], third['program']) == (1, 3)
    assert 'bank' not in first and 'bank' not in third
    assert data[76 + 68 + 68 + 5 : 76 + 68 + 68 + 7] == b'\xff\xff'
    exported = tomlkit.parse(resolved.export(data)).unwrap()
    assert exported['definitions']['programs'][1]['tags'] == ['synth', 'solo', 'bright']
    assert compiler.compile_show(exported, {}, [], target) == data


def test_keyed_bank_uses_configured_controller_mapping(target: models.Target) -> None:
    show = {
        'instruments': {
            'synth': {'channel': 1, 'output': 'din', 'programs': {'3': ['Flute']}}
        },
        'patch_lists': {'Live': [{'program': 'Flute'}]},
    }
    definitions = {
        'profiles': [
            {'instrument': 'synth', 'name': 'default', 'banks': {'3': {'lsb': 3}}}
        ]
    }
    data = compiler.compile_show(show, definitions, [], target)
    assert resolved.patch(data, 0)['bank'] == 3
    assert data[76 + 68 + 68 + 5 : 76 + 68 + 68 + 7] == b'\xff\x03'
    with pytest.raises(compiler_errors.CompilationError, match='no mapping'):
        compiler.compile_show(show, {}, [], target)


def test_instrument_bank_map_produces_the_same_midi_bytes_as_a_profile(
    target: models.Target,
) -> None:
    route = {'channel': 1, 'output': 'din', 'programs': {'3': ['Flute']}}
    show = {
        'instruments': {'synth': route},
        'patch_lists': {'Live': [{'program': 'Flute'}]},
    }
    bank_map = {'3': {'msb': 87, 'lsb': 64}}
    definitions = {
        'profiles': [{'instrument': 'synth', 'name': 'default', 'banks': bank_map}]
    }
    expected = compiler.compile_show(show, definitions, [], target)
    show['instruments']['synth'] = route | {'bank_map': bank_map}
    assert compiler.compile_show(show, {}, [], target) == expected
    show['instruments']['synth'] = route | {'bank_map': {'3': {'msb': 128}}}
    with pytest.raises(
        compiler_errors.CompilationError, match=r'instruments\.synth\.bank_map'
    ):
        compiler.compile_show(show, {}, [], target)
    show['instruments']['synth'] = route | {'bank_map': {'3': {'msb': 88}}}
    with pytest.raises(compiler_errors.CompilationError, match='conflicting mapping'):
        compiler.compile_show(show, definitions, [], target)


def test_packed_bank_encoding_matches_explicit_bank_map(target: models.Target) -> None:
    route = {
        'channel': 1,
        'output': 'din',
        'programs': {'11200': ['Flute'], '16383': []},
    }
    show = {
        'instruments': {
            'synth': route
            | {
                'bank_map': {
                    '11200': {'msb': 87, 'lsb': 64},
                    '16383': {'msb': 127, 'lsb': 127},
                }
            },
        },
        'patch_lists': {'Live': [{'program': 'Flute'}]},
    }
    expected = compiler.compile_show(show, {}, [], target)
    show['instruments']['synth'] = route | {'bank_encoding': 'msb-lsb'}
    assert compiler.compile_show(show, {}, [], target) == expected
    show['instruments']['synth']['programs'] = {'16384': ['Flute']}
    with pytest.raises(compiler_errors.CompilationError, match='packed bank must be'):
        compiler.compile_show(show, {}, [], target)


@pytest.mark.parametrize(
    ('controller', 'select_bytes'), [(0, b'\x02\xff'), (32, b'\xff\x02')]
)
@pytest.mark.parametrize('external', [False, True])
def test_ordered_banks_derive_addresses_from_positions(
    target: models.Target, controller: int, select_bytes: bytes, external: bool
) -> None:
    instrument = {
        'bank_select': controller,
        'banks': [['Piano'], [], ['Lead', {}, 'Strings']],
    }
    route = {'channel': 1, 'output': 'din'}
    show = {
        'instruments': {'synth': route if external else route | instrument},
        'patch_lists': {'Live': [{'program': 'Piano'}, {'program': 'Strings'}]},
    }
    tables = [{'instruments': {'synth': instrument}}] if external else []
    data = compiler.compile_show(show, {}, tables, target)
    first, last = resolved.patch(data, 0), resolved.patch(data, 1)
    assert (first['bank'], first['program']) == (0, 1)
    assert (last['bank'], last['program']) == (2, 3)
    bank_bytes = 76 + 68 + 68 + 82 + 5
    assert data[bank_bytes : bank_bytes + 2] == select_bytes
    exported = tomlkit.parse(resolved.export(data)).unwrap()
    assert compiler.compile_show(exported, {}, [], target) == data


@pytest.mark.parametrize(
    'fields',
    [
        {'banks': [['Piano']]},
        {'bank_select': 1, 'banks': [['Piano']]},
        {'bank_select': 32, 'banks': ['Piano']},
        {'bank_select': 32, 'banks': [['Piano']] * 129},
        {'bank_select': 32, 'banks': [['Piano']], 'programs': ['Piano']},
    ],
)
def test_ordered_banks_reject_invalid_declarations(
    target: models.Target, fields: dict[str, object]
) -> None:
    show = {'instruments': {'synth': {'channel': 1, 'output': 'din', **fields}}}
    with pytest.raises(compiler_errors.CompilationError, match=r'instruments.synth'):
        compiler.compile_show(show, {}, [], target)


@pytest.mark.parametrize('name', ['lead', 'synth.lead'])
def test_ordered_banks_are_used_by_referenced_patches(
    target: models.Target, name: str
) -> None:
    show = {'patch_lists': {'Live': [{'document': 'other', 'patch': name}]}}
    source = {
        'patches': {'lead': {'instrument': 'synth', 'bank': 1, 'program': 1}},
        'instruments': {
            'synth': {
                'channel': 1,
                'output': 'din',
                'bank_select': 0,
                'banks': [[], ['Lead']],
                'patches': {'lead': {'bank': 1, 'program': 1}},
            }
        },
    }
    data = compiler.compile_show(show, {}, [], target, documents={'other': source})
    exported = tomlkit.parse(resolved.export(data)).unwrap()
    assert exported['definitions']['profiles'][0]['banks'] == {'1': {'msb': 1}}


def test_list_instrument_defaults_to_inline_programs_only(
    show: dict[str, object], target: models.Target
) -> None:
    show['instruments']['other'] = {
        'output': 'trs',
        'channel': 2,
        'programs': ['Flute', 'Flute II'],
    }
    with pytest.raises(compiler_errors.CompilationError, match='explicit instrument'):
        compiler.compile_show(show, {}, [], target)
    show['patches'] = {'Flute': {'instrument': 'synth', 'program': 1}}
    show['patch_lists'] = {
        'Live': {
            'instrument': 'other',
            'seed': 0,
            'patches': [
                2,
                {'program': '^Flute$'},
                {'instrument': 'synth', 'program': 3},
                'Flute',
            ],
        }
    }
    data = compiler.compile_show(show, {}, [], target)
    exported = tomlkit.parse(resolved.export(data)).unwrap()
    live = exported['patch_lists']['Live']
    assert live['instrument'] == 'other' and live['seed'] == 0
    assert [(p['instrument'], p['program']) for p in live['patches'][:3]] == [
        ('other', 2),
        ('other', 1),
        ('synth', 3),
    ]
    assert live['patches'][3]['patch'] == 'Flute'
    assert compiler.compile_show(exported, {}, [], target) == data


def test_instrument_patches_keep_their_own_scope_and_routing(
    show: dict[str, object], target: models.Target
) -> None:
    show['instruments']['synth']['patches'] = {
        'lead': {'program': 'Lead'},
        'boost': {'controller': 7, 'value': 127},
        'solo': {'patches': ['lead', 'boost', 'shared']},
        'quiet': {'parent': 'lead', 'volume': 45},
    }
    show['instruments']['other'] = {
        'output': 'trs',
        'channel': 2,
        'patches': {'lead': {'program': 2}},
    }
    show['patches'] = {
        'lead': {'program': 1, 'instrument': 'synth'},
        'shared': 'other.lead',
    }
    show['patch_lists'] = {
        'Live': {
            'instrument': 'synth',
            'patches': ['lead', 'solo', 'shared', 'other.lead'],
        },
        'Mixed': ['lead', 'synth.quiet'],
    }
    before = deepcopy(show)
    data = compiler.compile_show(show, {}, [], target)
    assert show == before
    result = tomlkit.parse(resolved.export(data)).unwrap()
    lists = result['patch_lists']
    assert [p['patch'] for p in lists['Live']['patches']] == [
        'synth.lead',
        'synth.solo',
        'shared',
        'other.lead',
    ]
    assert [p['patch'] for p in lists['Mixed']] == ['lead', 'synth.quiet']
    local = result['instruments']['synth']['patches']
    assert local['lead']['instrument'] == 'synth'
    assert local['quiet']['parent'] == 'synth.lead'
    assert (local['boost']['output'], local['boost']['channel']) == ('din', 1)
    assert [p['patch'] for p in local['solo']['patches']] == [
        'synth.lead',
        'synth.boost',
        'shared',
    ]
    assert result['instruments']['other']['patches']['lead']['instrument'] == 'other'
    assert compiler.compile_show(result, {}, [], target) == data


def test_global_patch_is_available_to_multiple_setups(
    tmp_path: Path, target: models.Target
) -> None:
    defaults = global_config.user_path()
    defaults.parent.mkdir()
    defaults.write_text(
        '[instruments.keys]\noutput="din"\nchannel=1\n'
        '[patches.start]\ninstrument="keys"\nprogram=1\n'
    )
    for name, override, program in [
        ('one', '', 1),
        ('two', '[patches.start]\nprogram=2', 2),
    ]:
        path = tmp_path / f'{name}.toml'
        path.write_text(
            '[patch_lists.Live]\ninstrument="keys"\npatches=["start"]\n' + override
        )
        errors: list[str] = []
        document = global_config.load_setup(
            data_files.DataFile(name=name, paths=[path]), True, errors
        )
        assert not errors
        data = compiler.compile_show(document, {}, [], target)
        assert (
            tomlkit.parse(resolved.export(data))['patches']['start']['program']
            == program
        )


def test_qualified_patch_collision_is_rejected(
    show: dict[str, object], target: models.Target
) -> None:
    show['instruments']['synth']['patches'] = {'lead': {'program': 1}}
    show['patches'] = {'synth.lead': {'program': 2}}
    with pytest.raises(compiler_errors.CompilationError, match='duplicate patch name'):
        compiler.compile_show(show, {}, [], target)


def test_name_alone_does_not_select_a_program(
    show: dict[str, object], target: models.Target
) -> None:
    show['patch_lists'] = {'Live': [{'name': 'Flute'}]}
    with pytest.raises(compiler_errors.CompilationError, match='name is a label'):
        compiler.compile_show(show, {}, [], target)


@pytest.mark.parametrize(
    'programs', [True, {'-1': ['Bad']}, [False], ['x'] * 129, [{'program': 9}]]
)
def test_invalid_program_lists_are_rejected(
    show: dict[str, object], target: models.Target, programs: object
) -> None:
    show['instruments']['synth']['programs'] = programs
    with pytest.raises(compiler_errors.CompilationError, match='programs'):
        compiler.compile_show(show, {}, [], target)


@pytest.mark.parametrize('avoid_confict', [False, True])
@pytest.mark.parametrize('form', ['flat', 'keyed', 'ordered'])
def test_combining_program_lists_never_appends_program_slots(
    tmp_path: Path, avoid_confict: bool, form: str
) -> None:
    first, second = tmp_path / 'one.toml', tmp_path / 'two.toml'
    template = {
        'flat': "[instruments.synth]\nprograms = ['{}']\n",
        'keyed': "[instruments.synth.programs]\n0 = ['{}']\n",
        'ordered': "[instruments.synth]\nbank_select = 32\nbanks = [['{}']]\n",
    }[form]
    first.write_text(template.format('Flute'))
    second.write_text(template.format('Lead'))
    expression = data_files.DataFile(name='Live', paths=[first, second])
    errors: list[str] = []
    data_files.load(expression, avoid_confict, errors)
    assert len(errors) == 1 and 'conflicting program positions' in errors[0]
    second.write_text(first.read_text())
    errors.clear()
    result = data_files.load(expression, avoid_confict, errors)
    assert result == tomlkit.parse(first.read_text()).unwrap()
    assert not errors


def test_compact_program_list_can_be_loaded_as_an_external_table(
    target: models.Target,
) -> None:
    show = {
        'instruments': {'patchman': {'channel': 1, 'output': 'din'}},
        'patch_lists': {'Live': [{'program': '^GuitHero$'}]},
    }
    definitions = {
        'profiles': [
            {'instrument': 'patchman', 'name': 'default', 'banks': {'3': {'lsb': 3}}}
        ]
    }
    table = compiler_inputs.read_document(Path('instr/patchman-internal.toml'))
    data = compiler.compile_show(show, definitions, [table], target)
    patch = resolved.patch(data, 0)
    assert (patch['bank'], patch['program']) == (3, 1)


def test_preset_and_internal_program_lists_merge_by_bank() -> None:
    errors: list[str] = []
    result = data_files.load(
        data_files.DataFile(
            name='patchman',
            paths=[
                Path('instr/patchman.toml'),
                Path('instr/patchman-internal.toml'),
            ],
        ),
        True,
        errors,
    )
    programs = result['instruments']['patchman']['programs']
    assert {k: len(v) for k, v in programs.items()} == {'0': 128, '1': 128, '3': 64}
    assert not errors


def test_flat_example_compiles(target: models.Target) -> None:
    show = compiler_inputs.read_document(Path('examples/browser/program-changes.toml'))
    compiler.compile_show(show, {}, [], target)


@pytest.mark.parametrize('instrument', ['vl70m', 'patchman'])
def test_personal_tags_join_without_modifying_documented_program_lists(
    instrument: str, target: models.Target
) -> None:
    program_list = compiler_inputs.read_document(Path('instr') / f'{instrument}.toml')
    programs = program_list['instruments'][instrument]['programs']
    assert all(
        not isinstance(p, dict) or 'tags' not in p for v in programs.values() for p in v
    )
    tags = compiler_inputs.read_document(Path('instr/tags.toml'))
    groups = tags['instruments'][instrument]['tags']
    show = {
        'instruments': {instrument: {'channel': 1, 'output': 'din'}},
        'patch_lists': {
            'All': [
                {
                    'type': 'program-change',
                    'instrument': instrument,
                    'bank': int(b),
                    'program': n,
                }
                for b, v in programs.items()
                for n, _ in enumerate(v, 1)
            ]
        },
    }
    definitions = compiler_inputs.read_document(Path('instr/definitions.toml'))
    data = compiler.compile_show(show, definitions, [program_list, tags], target)
    exported = tomlkit.parse(resolved.export(data)).unwrap()
    for p in exported['definitions']['programs']:
        assert p['tags'] == [t for t, v in groups.items() if p['name'] in v]


@pytest.mark.parametrize('tags', [{'wind': ['Unknown']}, {'wind': 'Flute'}, ['wind']])
def test_tag_groups_reject_unknown_names_and_invalid_lists(
    show: dict[str, object], target: models.Target, tags: object
) -> None:
    show['instruments']['synth']['tags'] = tags
    with pytest.raises(compiler_errors.CompilationError, match='tags'):
        compiler.compile_show(show, {}, [], target)


def test_tag_groups_resolve_after_program_lists_regardless_of_file_order(
    target: models.Target,
) -> None:
    program_list = {'instruments': {'synth': {'programs': ['Flute']}}}
    tags = {'instruments': {'synth': {'tags': {'wind': ['Flute', 'Flute']}}}}
    show = {
        'instruments': {'synth': {'channel': 1, 'output': 'din'}},
        'patch_lists': {'Live': [{'program': 'Flute'}]},
    }
    first = compiler.compile_show(show, {}, [tags, program_list], target)
    second = compiler.compile_show(show, {}, [program_list, tags], target)
    assert first == second
    exported = tomlkit.parse(resolved.export(first)).unwrap()
    assert exported['definitions']['programs'][0]['tags'] == ['wind']


def test_name_tags_classify_copies_across_banks(target: models.Target) -> None:
    show = {
        'instruments': {
            'synth': {
                'channel': 1,
                'output': 'din',
                'programs': {'0': ['Flute'], '3': ['Flute']},
                'tags': {'wind': ['Flute']},
            }
        },
        'patch_lists': {'Live': [{'program': 'Flute', 'bank': 3}]},
    }
    definitions = {
        'profiles': [
            {'instrument': 'synth', 'name': 'default', 'banks': {'3': {'lsb': 3}}}
        ]
    }
    data = compiler.compile_show(show, definitions, [], target)
    exported = tomlkit.parse(resolved.export(data)).unwrap()
    assert exported['definitions']['programs'][0]['tags'] == ['wind']
