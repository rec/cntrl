"""Expression assignments in editable and compiled setups."""

from pathlib import Path

import pytest
import tomlkit

from cntrl.browser import (
    compiler,
    compiler_errors,
    compiler_inputs,
    models,
    resolved,
)


@pytest.fixture
def target() -> models.Target:
    data = compiler_inputs.read_document(Path('firmware/test/target.json'))
    return models.Target.model_validate(data).model_copy(
        update={'trs_ports': {'configurable-2': ['expression']}}
    )


def setup(**fields: object) -> dict[str, object]:
    return {
        'trs_ports': {'configurable-2': 'expression'},
        'page_settings': {
            'expression': {
                'configurable-2': {
                    'output': 'din',
                    'channel': 16,
                    'controller': 11,
                    'minimum': 20,
                    'maximum': 96,
                    'reverse': True,
                    'curve': 'slow',
                    **fields,
                }
            }
        },
    }


@pytest.mark.parametrize('clock_outputs', [[], ['din']])
def test_expression_assignment_survives_download(
    target: models.Target, clock_outputs: list[str]
) -> None:
    source = setup()
    pages = source['page_settings']
    assert isinstance(pages, dict)
    pages['clock_outputs'] = clock_outputs
    compiled = compiler.compile_show(source, {}, [], target)
    exported = tomlkit.parse(resolved.export(compiled)).unwrap()
    assert (
        models.Setup.model_validate(exported).page_settings.expression
        == models.Setup.model_validate(source).page_settings.expression
    )
    assert (
        models.Setup.model_validate(exported).page_settings.clock_outputs
        == clock_outputs
    )
    assert compiler.compile_show(exported, {}, [], target) == compiled


def test_expression_requires_the_configured_input_role(target: models.Target) -> None:
    source = setup()
    source['trs_ports'] = {}
    with pytest.raises(
        compiler_errors.CompilationError, match='requires the expression TRS role'
    ):
        compiler.compile_show(source, {}, [], target)


def test_fantom_named_controllers_compile_for_switch_and_expression(
    target: models.Target,
) -> None:
    definition = tomlkit.parse(
        Path('cntrl/maker/roland/fantom-07/controllers.toml').read_text()
    ).unwrap()
    source = {
        'instruments': {
            'fantom07': definition['instruments']['fantom07']
            | {'channel': 4, 'output': 'din'}
        },
        'trs_ports': {'configurable-2': 'expression'},
        'page_settings': {
            'expression': {
                'configurable-2': {'instrument': 'fantom07', 'controller': 'Expression'}
            }
        },
        'switches': {
            'bright': {
                'button': target.buttons[0],
                'on': {'instrument': 'fantom07', 'controller': 'Cutoff', 'value': 96},
            }
        },
    }
    compiled = compiler.compile_show(source, {}, [], target)
    exported = tomlkit.parse(resolved.export(compiled)).unwrap()
    expression = exported['page_settings']['expression']['configurable-2']
    assert (expression['output'], expression['channel'], expression['controller']) == (
        'din',
        4,
        11,
    )
    assert bytes([0xB3, 74, 96]) in compiled
    source['switches']['bright']['on']['controller'] = 'Unknown'
    with pytest.raises(compiler_errors.CompilationError, match='unknown controller'):
        compiler.compile_show(source, {}, [], target)


@pytest.mark.parametrize(
    'fields',
    [
        {'channel': 0},
        {'controller': 128},
        {'minimum': 110},
        {'curve': 'unknown'},
        {'output': 'unavailable'},
    ],
)
def test_invalid_expression_assignment_is_rejected(
    target: models.Target, fields: dict[str, object]
) -> None:
    source = setup(**fields)
    with pytest.raises(compiler_errors.CompilationError):
        compiler.compile_show(source, {}, [], target)
