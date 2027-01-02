"""Verify that native validation and rendering use the compiled value references."""

from pathlib import Path

from cntrl.browser import compiler, compiler_inputs, models
from cntrl.firmware import native_tests


def test_native_value_validation_and_display(
    native_programs: native_tests.NativePrograms, tmp_path: Path
) -> None:
    target = models.Target.model_validate(
        compiler_inputs.read_document(
            native_programs.source_root / 'firmware' / 'test' / 'target.json'
        )
    )
    setup = {
        'fill_in_styles': False,
        'instruments': {
            'keys': {'output': 'din', 'channel': 1, 'controllers': {'volume': 7}}
        },
        'values': {'saved': {'initial': -7, 'minimum': -10, 'maximum': 127}},
        'patches': {
            'save': {
                'operation': 'set',
                'target': 'saved',
                'value': {'instrument': 'keys', 'controller': 'volume'},
            },
            'conditional': {
                'operation': 'if',
                'condition': {'known': {'instrument': 'keys', 'controller': 'volume'}},
                'then': {'patch': 'save'},
            },
            'scope_first': {
                'patches': [],
                'midi': {'routing': {'from': 'din', 'to': 'trs'}},
            },
            'scope_second': {
                'patches': [],
                'midi': {'routing': {'from': 'trs', 'to': 'din'}},
            },
            'choose_scope': {
                'operation': 'if',
                'condition': False,
                'then': {'patch': 'scope_first'},
                'else': {'patch': 'scope_second'},
            },
        },
        'switches': {
            'capture': {
                'trigger': {
                    'input': 'din',
                    'channel': 1,
                    'message': 'control-change',
                    'number': 7,
                },
                'on': {
                    'operation': 'set',
                    'target': 'saved',
                    'value': {'read': 'trigger'},
                },
            }
        },
        'patch_lists': {'Values': ['conditional']},
        'patch_views': {'patch': {'fields': ['value:saved', 'midi:keys:volume']}},
    }
    document = tmp_path / 'display.setup'
    document.write_bytes(compiler.compile_show(setup, {}, [], target))
    native_tests.run_native(
        [str(native_programs.build('test/test_values_document.cpp')), str(document)]
    )
