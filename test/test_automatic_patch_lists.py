import struct
from pathlib import Path

import pytest
import tomlkit

from cntrl.browser import (
    binary_format,
    compiler,
    compiler_errors,
    compiler_inputs,
    models,
    resolved,
)


def test_automatic_patch_lists_preserve_program_addresses_and_export_selectors() -> (
    None
):
    target = models.Target.model_validate(
        compiler_inputs.read_document(Path('firmware/test/target.json'))
    )
    source = {
        'instruments': {
            'a': {'instrument': 'synth', 'channel': 1, 'output': 'din'},
            'b': {
                'instrument': 'synth',
                'channel': 2,
                'output': 'din',
                'programs': {'3': ['Brass'], '1': [{}, 'Keys', 'Brass']},
                'tags': {'brass': ['Brass']},
            },
        },
        'definitions': {
            'profiles': [
                {
                    'instrument': 'synth',
                    'name': 'default',
                    'banks': {1: {'lsb': 1}, 3: {'lsb': 3}},
                }
            ]
        },
        'patch_lists': {
            'All': {'instrument': 'a'},
            'Brass': {'instrument': 'b', 'tag': 'brass', 'seed': 17},
        },
    }
    image = compiler.compile_show(source, {}, [], target)
    restored = tomlkit.parse(resolved.export(image)).unwrap()
    assert restored['patch_lists'] == source['patch_lists']
    raw = binary_format.core(image)
    graph = resolved.graph_offset(raw)
    _, _, nodes, _, roots, _ = resolved.GRAPH.unpack_from(raw, graph)
    assert roots == 5
    indexes = struct.unpack_from('<5H', raw, graph + resolved.GRAPH.size + 4 * nodes)
    assert [
        (p['instrument'], p['bank'], p['program'])
        for i in indexes
        if (p := resolved.patch(raw, i))
    ] == [('a', 1, 2), ('a', 1, 3), ('a', 3, 1), ('b', 1, 3), ('b', 3, 1)]
    source['patch_lists']['Brass']['tag'] = 'missing'
    with pytest.raises(compiler_errors.CompilationError, match='patch list is empty'):
        compiler.compile_show(source, {}, [], target)
