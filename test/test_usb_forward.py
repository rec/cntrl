"""Hosted-device forwarding survives compilation and editable download."""

from pathlib import Path

import pytest
import tomlkit

from cntrl.browser import compiler, compiler_inputs, models, resolved
from cntrl.firmware import native_tests


def test_hotplug_descriptors_and_bidirectional_midi(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    executable = tmp_path / 'usb-forward'
    native_tests.compile_native(
        [
            'c++',
            '-std=c++17',
            '-Wall',
            '-Wextra',
            '-Werror',
            '-pedantic',
            '-fsanitize=address,undefined',
            f'-I{root / "firmware/include"}',
            str(root / 'firmware/test/test_usb_forward.cpp'),
            '-o',
            str(executable),
        ],
        check=True,
    )
    native_tests.run_native([str(executable)], check=True)


@pytest.mark.parametrize('enabled', [False, True])
@pytest.mark.parametrize('fast', [False, True])
def test_forwarding_and_fast_debounce_are_independent(
    enabled: bool, fast: bool
) -> None:
    root = Path(__file__).resolve().parents[1]
    show = compiler_inputs.read_document(root / 'firmware/test/show.json')
    target = models.Target.model_validate(
        compiler_inputs.read_document(root / 'firmware/test/target.json')
    )
    assert isinstance(show, dict)
    assert models.Setup.model_validate(show).forward_device_to_host is True
    show.update(forward_device_to_host=enabled, fast_debounce=fast, fast_switches='AB')
    definitions = {
        'profiles': [
            {'instrument': 'synth', 'name': 'stock', 'banks': {'0': {'msb': 0}}}
        ]
    }
    data = compiler.compile_show(show, definitions, [], target)
    exported = tomlkit.parse(resolved.export(data)).unwrap()
    assert exported['forward_device_to_host'] is enabled
    assert exported['fast_debounce'] is fast
    assert exported['fast_switches'] == 'AB'
    assert compiler.compile_show(exported, {'profiles': []}, [], target) == data
