"""One tagged Patch schema compiles, resolves and round-trips every operation."""

import struct
from pathlib import Path
from zlib import crc32

import pytest
import tomlkit

from cntrl.patch_chooser import (
    compiler,
    compiler_errors,
    compiler_inputs,
    compiler_wire,
    midi_messages,
    models,
    patch_graph,
    resolved,
)


@pytest.fixture
def target() -> models.Target:
    return models.Target.model_validate(
        compiler_inputs.read_document(Path('firmware/test/target.json'))
    ).model_copy(update={'functions': ['stock-firmware'], 'buttons': list('ABCDEF')})


def test_every_variant_survives_export_and_recompile(target: models.Target) -> None:
    patches = {
        'program': {
            'type': 'program-change',
            'instrument': 'piano',
            'program': 7,
            'bank': 2,
            'volume': 99,
            'pan': -4,
        },
        'cc': {
            'type': 'control-change',
            'output': 'din',
            'channel': 16,
            'controller': 64,
            'value': 127,
        },
        'bend': {'type': 'pitch-bend', 'output': 'trs', 'channel': 2, 'value': -4321},
        'nrpn': {
            'type': 'nrpn',
            'output': 'din',
            'channel': 3,
            'parameter': 130,
            'value': 388,
        },
        'sysex': {'type': 'sysex', 'output': 'din', 'data': list(range(128)) * 3},
        'raw': {
            'type': 'note-on',
            'output': 'din',
            'channel': 1,
            'note': 60,
            'velocity': 100,
        },
        'brightness': {'operation': 'brightness', 'value': 255},
        'interface': {
            'operation': 'usb-midi-interface',
            'value': True,
        },
        'stock': {'operation': 'stock-firmware', 'exit_buttons': 'F+A'},
        'sequence': {
            'name': 'All together',
            'patches': [
                {'patch': 'program'},
                {
                    'patches': [
                        {'patch': 'cc'},
                        {'patch': 'raw'},
                    ],
                },
            ],
        },
    }
    show = {
        'instruments': {
            'piano': {
                'instrument': 'synth',
                'profile': 'factory',
                'output': 'din',
                'channel': 1,
            }
        },
        'definitions': {
            'profiles': [
                {
                    'instrument': 'synth',
                    'name': 'factory',
                    'banks': {'2': {'msb': 1, 'lsb': 2}},
                }
            ]
        },
        'patches': patches,
        'patch_cycles': {'Live': [{'patch': n} for n in patches]},
    }
    data = compiler.compile_show(show, {}, [], target)
    exported = tomlkit.parse(resolved.export(data)).unwrap()
    assert compiler.compile_show(exported, {}, [], target) == data
    assert exported['patch_cycles']['Live'] == show['patch_cycles']['Live']
    assert exported['patches']['brightness'] == patches['brightness']
    assert exported['patches']['sequence'] == patches['sequence']
    assert exported['patches']['nrpn'] == patches['nrpn']
    assert exported['patches']['sysex']['data'] == patches['sysex']['data']
    assert exported['patches']['stock']['exit_buttons'] == 'A+F'
    assert len(exported['patch_cycles']['Live']) == len(patches)


def test_switch_only_setup_needs_no_program_list(target: models.Target) -> None:
    show = {
        'switches': {
            'clean': {
                'button': 'A',
                'on': {
                    'type': 'control-change',
                    'output': 'din',
                    'channel': 1,
                    'controller': 64,
                    'value': 127,
                },
            }
        }
    }
    data = compiler.compile_show(show, {}, [], target)
    assert compiler_wire.HEADER.unpack_from(data)[4:7] == (0, 0, 0)
    assert (
        compiler.compile_show(
            tomlkit.parse(resolved.export(data)).unwrap(), {}, [], target
        )
        == data
    )


@pytest.mark.parametrize(
    'value',
    [
        [],
        {'type': 'other'},
        {'type': 'reference', 'patch': 'clean'},
        {'type': 'sequence', 'patches': []},
        {'type': 'state', 'operation': 'brightness', 'value': 192},
        {'type': 'midi', 'output': 'din', 'bytes': [250]},
        {'type': 'note-on', 'output': 'din', 'channel': 0, 'note': 60, 'velocity': 90},
        {'type': 'note-on', 'output': 'din', 'channel': 1, 'note': 60, 'velocity': 128},
        {'type': 'start', 'output': 'din', 'bytes': [250]},
        {'type': 'song-position-pointer', 'output': 'din', 'position': 16384},
        {
            'type': 'program-change',
            'instrument': 'a',
            'program': 4,
            'channel': 1,
            'output': 'din',
        },
        {'operation': 'brightness', 'value': True},
        {'operation': 'next-patch', 'value': 1},
    ],
)
def test_invalid_patch_fields_are_rejected(value: object) -> None:
    with pytest.raises(ValueError):
        patch_graph.normalize_patch(value)


def test_reference_errors_are_aggregated_and_cycles_name_the_chain(
    target: models.Target,
) -> None:
    show = {
        'patches': {
            'a': {'patch': 'b'},
            'b': {'patch': 'a'},
            'missing': {'patch': 'absent'},
            'channel': {
                'type': 'control-change',
                'output': 'din',
                'channel': 0,
                'controller': 1,
                'value': 1,
            },
        }
    }
    with pytest.raises(compiler_errors.CompilationError) as failure:
        compiler.compile_show(show, {}, [], target)
    text = str(failure.value)
    assert 'patches.a -> patches.b -> patches.a' in text
    assert "'absent' does not exist" in text
    assert 'patches.channel' in text and 'channel' in text


def test_external_dependencies_use_stable_keys_and_detect_cross_document_cycles(
    target: models.Target,
) -> None:
    local = {'patches': {'a': {'document': 'OTHER', 'patch': 'b'}}}
    other = {'patches': {'b': {'type': 'start', 'output': 'din'}}}
    assert compiler.compile_show(local, {}, [], target, documents={'other': other})
    other['patches']['b'] = {'document': 'local', 'patch': 'a'}
    with pytest.raises(compiler_errors.CompilationError, match='reference cycle'):
        compiler.compile_show(
            local, {}, [], target, documents={'local': local, 'other': other}
        )
    with pytest.raises(compiler_errors.CompilationError, match='companion document'):
        compiler.compile_show(local, {}, [], target)


@pytest.mark.parametrize('inline', [True, False])
def test_external_patches_can_be_embedded_or_resolved_at_runtime(
    target: models.Target, inline: bool
) -> None:
    local = {
        'inline_patches': inline,
        'patches': {'borrowed': {'document': 'other', 'patch': 'nested'}},
    }
    other = {
        'patches': {
            'nested': {'patches': ['message', {'document': 'third', 'patch': 'wait'}]},
            'message': {'type': 'start', 'output': 'din'},
        }
    }
    companions = {
        'other': other,
        'third': {'patches': {'wait': {'duration': 0.25}}},
    }
    data = compiler.compile_show(local, {}, [], target, documents=companions)
    exported = tomlkit.parse(resolved.export(data)).unwrap()
    assert models.Setup.model_validate(exported).inline_patches is inline
    if inline:
        assert exported['patches']['borrowed']['patches'] == [
            {'type': 'start', 'output': 'din'},
            {'duration': 0.25},
        ]
        assert compiler.compile_show(exported, {}, [], target)
    else:
        assert exported['patches']['borrowed']['document'] == 'other'
        with pytest.raises(
            compiler_errors.CompilationError, match='companion document'
        ):
            compiler.compile_show(exported, {}, [], target)


def test_inlined_programs_keep_source_routing_and_bank_mappings(
    target: models.Target,
) -> None:
    local = {
        'instruments': {'synth': {'output': 'din', 'channel': 1}},
        'patches': {'borrowed': {'document': 'other', 'patch': 'program'}},
    }
    other = {
        'instruments': {'synth': {'output': 'trs', 'channel': 2}},
        'definitions': {
            'profiles': [
                {
                    'instrument': 'synth',
                    'name': 'default',
                    'banks': {3: {'msb': 4, 'lsb': 5}},
                }
            ]
        },
        'patches': {'program': {'program': 7, 'bank': 3}},
    }
    data = compiler.compile_show(local, {}, [], target, documents={'other': other})
    exported = tomlkit.parse(resolved.export(data)).unwrap()
    patch = exported['patches']['borrowed']['patches'][0]
    instrument = exported['instruments'][patch['instrument']]
    assert instrument['output'] == 'trs'
    assert instrument['channel'] == 2
    assert patch['program'] == 7
    assert patch['bank'] == 3
    recompiled = compiler.compile_show(exported, {}, [], target)
    restored = tomlkit.parse(resolved.export(recompiled)).unwrap()
    assert restored['patches']['borrowed'] == exported['patches']['borrowed']
    assert models.Setup().inline_patches is True


def test_persistent_switch_reserves_entire_raw_output_through_references(
    target: models.Target,
) -> None:
    show = {
        'patches': {
            'raw': {
                'patches': [{'type': 'sysex', 'output': 'din', 'data': [125, 1]}],
            }
        },
        'switches': {
            'raw': {
                'button': 'A',
                'mode': 'momentary',
                'on': {'patch': 'raw'},
                'off': {
                    'type': 'control-change',
                    'output': 'trs',
                    'channel': 1,
                    'controller': 1,
                    'value': 0,
                },
            },
            'other': {
                'button': 'B',
                'on': {
                    'type': 'control-change',
                    'output': 'din',
                    'channel': 16,
                    'controller': 100,
                    'value': 0,
                },
            },
        },
    }
    with pytest.raises(compiler_errors.CompilationError, match='ownership conflicts'):
        compiler.compile_show(show, {}, [], target)


def test_momentary_and_latched_off_can_target_different_controls(
    target: models.Target,
) -> None:
    show = {
        'switches': {
            'test': {
                'button': 'A',
                'mode': 'momentary',
                'on': {
                    'type': 'control-change',
                    'output': 'din',
                    'channel': 1,
                    'controller': 64,
                    'value': 127,
                },
                'off': {
                    'type': 'pitch-bend',
                    'output': 'trs',
                    'channel': 3,
                    'value': 0,
                },
            }
        }
    }
    assert compiler.compile_show(show, {}, [], target)
    show['switches']['test']['off'] = {
        'patches': [{'operation': 'stock-firmware', 'exit_buttons': 'A+F'}],
    }
    with pytest.raises(
        compiler_errors.CompilationError, match='only press assignments'
    ):
        compiler.compile_show(show, {}, [], target)


def test_nrpn_compiles_as_one_ordered_group(target: models.Target) -> None:
    data = compiler.compile_show(
        {
            'patches': {
                'filter': {
                    'type': 'nrpn',
                    'output': 'din',
                    'channel': 3,
                    'parameter': 130,
                    'value': 388,
                }
            }
        },
        {},
        [],
        target,
    )
    offset = resolved.graph_offset(data)
    node = offset + struct.unpack_from('<I', data, offset + compiler_wire.GRAPH.size)[0]
    assert data[node + 4 + 32 : node + 4 + 32 + 12] == bytes(
        [0xB2, 99, 1, 0xB2, 98, 2, 0xB2, 6, 3, 0xB2, 38, 4]
    )


def test_composite_inherits_child_tags_but_keeps_parent_label(
    target: models.Target,
) -> None:
    show = {
        'tag_styles': {'sax': {}, 'whole-system': {}},
        'patches': {
            'child': {
                'type': 'control-change',
                'output': 'din',
                'channel': 1,
                'controller': 1,
                'value': 2,
                'tags': ['sax'],
            },
            'parent': {
                'name': 'Parent',
                'tags': ['whole-system'],
                'patches': [{'patch': 'child'}],
            },
        },
        'patch_cycles': {'Live': [{'patch': 'parent'}]},
        'patch_views': {'patch': {'fields': ['display_name', 'tags']}},
    }
    data = compiler.compile_show(show, {}, [], target)
    assert b'Parent\0' in data and b'sax, whole-system\0' in data
    assert (
        compiler.compile_show(
            tomlkit.parse(resolved.export(data)).unwrap(), {}, [], target
        )
        == data
    )


def test_press_switches_can_share_controls(target: models.Target) -> None:
    value = {'type': 'start', 'output': 'din'}
    show = {
        'switches': {
            'a': {'button': 'A', 'on': value},
            'b': {'button': 'B', 'on': value},
        }
    }
    assert compiler.compile_show(show, {}, [], target)


def test_named_program_bank_lookup_can_share_the_emitted_bank_control(
    target: models.Target,
) -> None:
    show = {
        'instruments': {
            'piano': {
                'instrument': 'synth',
                'profile': 'factory',
                'output': 'din',
                'channel': 1,
            }
        },
        'definitions': {
            'profiles': [
                {'instrument': 'synth', 'name': 'factory', 'banks': {'2': {'msb': 1}}}
            ],
            'programs': [
                {
                    'instrument': 'synth',
                    'profile': 'factory',
                    'program': 7,
                    'bank': 2,
                    'name': 'Clean',
                }
            ],
        },
        'switches': {
            'program': {
                'button': 'A',
                'mode': 'momentary',
                'on': {
                    'type': 'program-change',
                    'instrument': 'piano',
                    'program': '^Clean$',
                },
                'off': {'type': 'program-change', 'instrument': 'piano', 'program': 1},
            },
            'bank': {
                'button': 'B',
                'on': {
                    'type': 'control-change',
                    'output': 'din',
                    'channel': 1,
                    'controller': 0,
                    'value': 2,
                },
            },
        },
    }
    assert compiler.compile_show(show, {}, [], target)


def test_external_terminal_validation_uses_the_source_context(
    target: models.Target,
) -> None:
    local = {'patches': {'borrowed': {'document': 'other', 'patch': 'bad'}}}
    other = {
        'patches': {
            'bad': {
                'type': 'control-change',
                'output': 'unavailable',
                'channel': 1,
                'controller': 64,
                'value': 1,
            }
        }
    }
    with pytest.raises(
        compiler_errors.CompilationError,
        match='other:patches.bad.output: unavailable output',
    ):
        compiler.compile_show(local, {}, [], target, documents={'other': other})


@pytest.mark.parametrize('reference_override', [False, True])
def test_edited_program_does_not_move_its_old_synthesizer_name(
    target: models.Target,
    reference_override: bool,
) -> None:
    source = compiler_inputs.read_document(Path('firmware/test/show.json'))
    definitions = compiler_inputs.read_document(Path('firmware/test/definitions.json'))
    assert isinstance(source, dict)
    if reference_override:
        source['patches'] = {'clean': source['patch_cycles']['wind'][0]}
        source['patch_cycles']['wind'][0] = {
            'patch': 'clean',
            'name': 'Special',
        }
    data = bytearray(compiler.compile_show(source, definitions, [], target))
    offset = resolved.graph_offset(data)
    _, _, count, _, _, _ = compiler_wire.GRAPH.unpack_from(data, offset)
    root = struct.unpack_from(
        '<H', data, offset + compiler_wire.GRAPH.size + count * 4
    )[0]
    node = (
        offset
        + struct.unpack_from('<I', data, offset + compiler_wire.GRAPH.size + root * 4)[
            0
        ]
    )
    if reference_override:
        root = 0
        node = (
            offset
            + struct.unpack_from('<I', data, offset + compiler_wire.GRAPH.size)[0]
        )
    _, _, _, _, instruments, patch_cycles, patches, _, _, _ = (
        compiler_wire.HEADER.unpack_from(data)
    )
    cache = 76 + instruments * 68 + patch_cycles * 68
    meta = cache + patches * 82
    mappings = struct.unpack_from('<H', data, meta + 4)[0]
    bank = meta + compiler_wire.METADATA.size + instruments * 64 + mappings * 8
    # These are the same authoritative graph/cache edits as selecting PC 2 and
    # clearing the bank in the pedal editor. The authored display label stays Flute.
    data[node + 6 : node + 9] = bytes((1, 255, 255))
    struct.pack_into('<I', data, node + 11, 0xFFFFFFFF)
    data[cache + 4 : cache + 7] = bytes((1, 255, 255))
    struct.pack_into('<I', data, bank, 0xFFFFFFFF)
    struct.pack_into('<I', data, 20, crc32(data[28:]))
    exported = tomlkit.parse(resolved.export(bytes(data))).unwrap()
    recompiled = compiler.compile_show(exported, {}, [], target)
    restored = tomlkit.parse(resolved.export(recompiled)).unwrap()
    recompiled_offset = resolved.graph_offset(recompiled)
    recompiled_node = (
        recompiled_offset
        + struct.unpack_from(
            '<I', recompiled, recompiled_offset + compiler_wire.GRAPH.size + root * 4
        )[0]
    )
    assert (
        recompiled[recompiled_node + 4 : recompiled_node + 15]
        == data[node + 4 : node + 15]
    )
    assert recompiled[cache + 12 : cache + 76] == data[cache + 12 : cache + 76]
    assert restored['patch_cycles']['wind'][0]['display_name'] == (
        'Special' if reference_override else 'Flute'
    )
    if reference_override:
        assert restored['patches']['clean']['program'] == 2
    else:
        assert restored['patch_cycles']['wind'][0]['program'] == 2
    assert compiler.compile_show(restored, {}, [], target) == recompiled


@pytest.mark.parametrize(
    ('message', 'wire'),
    [
        ({'type': 'note-on', 'channel': 16, 'note': 60, 'velocity': 0}, '9f3c00'),
        ({'type': 'note-off', 'channel': 1, 'note': 127, 'velocity': 80}, '807f50'),
        (
            {
                'type': 'polyphonic-key-pressure',
                'channel': 2,
                'note': 60,
                'pressure': 99,
            },
            'a13c63',
        ),
        ({'type': 'channel-pressure', 'channel': 3, 'pressure': 127}, 'd27f'),
        ({'type': 'program-change', 'channel': 16, 'program': 128}, 'cf7f'),
        ({'type': 'song-position-pointer', 'position': 513}, 'f20104'),
        ({'type': 'song-select', 'song': 12}, 'f30c'),
        ({'type': 'tune-request'}, 'f6'),
        ({'type': 'timing-clock'}, 'f8'),
        ({'type': 'start'}, 'fa'),
        ({'type': 'continue'}, 'fb'),
        ({'type': 'stop'}, 'fc'),
        ({'type': 'active-sensing'}, 'fe'),
        ({'type': 'system-reset'}, 'ff'),
    ],
)
def test_named_message_wire_encoding_and_export(
    target: models.Target, message: dict[str, object], wire: str
) -> None:
    patch = message | {'output': 'din'}
    data = compiler.compile_show({'patches': {'event': patch}}, {}, [], target)
    graph = resolved.graph_offset(data)
    node = graph + struct.unpack_from('<I', data, graph + compiler_wire.GRAPH.size)[0]
    kind, flags, size = struct.unpack_from('<BBH', data, node)
    assert (kind, flags) == (2, 1)
    assert data[node + 36 : node + 4 + size] == bytes.fromhex(wire)
    exported = tomlkit.parse(resolved.export(data)).unwrap()
    assert exported['patches']['event'] == patch
    assert compiler.compile_show(exported, {}, [], target) == data


@pytest.mark.parametrize(
    ('message', 'wire'),
    [
        ({'type': 'control-change', 'controller': 64}, 'b34000'),
        ({'type': 'pitch-bend'}, 'e30040'),
    ],
)
def test_omitted_midi_value_encodes_logical_zero(
    message: dict[str, object], wire: str
) -> None:
    patch = patch_graph.normalize_patch(message | {'output': 'din', 'channel': 4})
    assert isinstance(patch, models.OutputMessage)
    assert midi_messages.encode(patch) == bytes.fromhex(wire)


@pytest.mark.parametrize(
    'message',
    [
        {'type': 'control-change', 'channel': 4, 'controller': 64, 'value': 0},
        {'type': 'pitch-bend', 'channel': 4, 'value': -4321},
        {'type': 'sysex', 'data': [125, 1, 2]},
    ],
)
def test_compiled_raw_message_exports_as_its_named_type(
    target: models.Target, message: dict[str, object]
) -> None:
    patch = message | {'output': 'din'}
    compiled = compiler.compile_show({'patches': {'event': patch}}, {}, [], target)
    legacy = bytearray(compiled)
    graph = resolved.graph_offset(compiled)
    node = (
        graph + struct.unpack_from('<I', compiled, graph + compiler_wire.GRAPH.size)[0]
    )
    legacy[node + 1] = 1  # The former raw node carried the same MIDI bytes.
    struct.pack_into('<I', legacy, 20, crc32(legacy[28:]))
    exported = tomlkit.parse(resolved.export(bytes(legacy))).unwrap()
    assert exported['patches']['event'] == patch
    assert compiler.compile_show(exported, {}, [], target) == compiled


@pytest.mark.parametrize(
    ('definitions', 'error'),
    [
        ({'A': {'parent': 'missing'}}, 'unknown parent'),
        ({'A': {'parent': 'B'}, 'B': {'parent': 'A'}}, 'parent cycle'),
        ({'A': {'patches': [{'parent': 'A'}]}}, 'parent cycle'),
        (
            {
                'A': {'type': 'start', 'output': 'din'},
                'B': {'parent': 'A', 'volume': 100},
            },
            'volume',
        ),
        ({'A': {'type': 'derived', 'volume': 100}}, 'parent'),
    ],
)
def test_invalid_derivation_is_rejected(
    target: models.Target, definitions: dict[str, object], error: str
) -> None:
    with pytest.raises(compiler_errors.CompilationError, match=error):
        compiler.compile_show({'patches': definitions}, {}, [], target)


def test_chained_and_inline_derivations_inherit_and_validate(
    target: models.Target,
) -> None:
    definitions = {
        'base': {
            'type': 'note-on',
            'output': 'din',
            'channel': 1,
            'note': 64,
            'velocity': 20,
        },
        'loud': {'parent': 'base', 'velocity': 90},
    }
    inline = {'parent': 'loud', 'note': 65}
    compiled = compiler.compile_show(
        {
            'patches': definitions,
            'switches': {'play': {'button': 'A', 'on': {'patches': [inline]}}},
        },
        {},
        [],
        target,
    )
    assert bytes.fromhex('90415a') in compiled
    exported = tomlkit.parse(resolved.export(compiled)).unwrap()
    assert exported['switches']['play']['on']['patches'] == [inline]
    assert compiler.compile_show(exported, {}, [], target) == compiled


def test_download_keeps_a_pedal_volume_edit_as_an_override(
    target: models.Target,
) -> None:
    patches = {
        'A': {
            'type': 'program-change',
            'instrument': 'piano',
            'program': 7,
            'volume': 80,
        },
        'loud': {'parent': 'A', 'volume': 100},
    }
    compiled = compiler.compile_show(
        {'instruments': {'piano': {'output': 'din', 'channel': 1}}, 'patches': patches},
        {},
        [],
        target,
    )
    edited = bytearray(compiled)
    graph = resolved.graph_offset(compiled)
    node = (
        graph
        + struct.unpack_from('<I', compiled, graph + compiler_wire.GRAPH.size + 4)[0]
    )
    edited[node + 4 + 5] = 105
    struct.pack_into('<I', edited, 20, crc32(edited[28:]))
    downloaded = tomlkit.parse(resolved.export(bytes(edited))).unwrap()
    assert downloaded['patches']['loud'] == {'parent': 'A', 'volume': 105}
    compiler.compile_show(downloaded, {}, [], target)
