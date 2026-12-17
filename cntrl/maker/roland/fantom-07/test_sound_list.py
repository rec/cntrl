"""Verify the Roland import with synthetic Sound List rows."""

import runpy
from pathlib import Path

import tomlkit

from cntrl.browser import compiler_inputs, data_files, models, resolved
from cntrl.browser.setup_compiler import compile_inputs
from cntrl.firmware.distribution import controller_directory


def test_import_makes_separate_exact_named_scene_and_tone_lists(tmp_path: Path) -> None:
    importer = runpy.run_path(str(Path(__file__).with_name('import_entry.py')))
    scenes, tones = importer['read_sound_list'](SOUND_LIST)
    options = importer['ImportSoundList'](
        pdf=tmp_path / 'unused.pdf',
        output=tmp_path / 'fantom',
        scene_lists=['Pulsating', 'Electric Piano'],
        tone_lists=['38:Synth PolyKey'],
    )
    importer['write_catalogues'](options, scenes, tones)
    output = options.output
    table = tomlkit.parse((output / 'instruments.toml').read_text()).unwrap()
    banks = table['definitions']['profiles'][0]['banks']
    assert banks == {str(i): {'msb': 85, 'lsb': i} for i in range(4)}
    for kind, expected in (
        ('scene', {'Pulsating', 'Electric Piano', 'Layer'}),
        ('tone', {'38:Synth PolyKey', '34:Synth Lead'}),
    ):
        lists = tomlkit.parse((output / f'{kind}-lists.toml').read_text()).unwrap()
        assert set(lists['patch_lists']) == expected

    source = output / 'setup.toml'
    document = compiler_inputs.read_document(source)
    settings = models.Setup.model_validate(document)
    assert list(settings.patch_lists) == [
        'Pulsating',
        'Electric Piano',
        '38:Synth PolyKey',
    ]
    inputs = data_files.Sources(
        document=[str(source)],
        target=[str(controller_directory('mc6-pro') / 'target.toml')],
    )
    compiled = compile_inputs(inputs).setups['setup']
    exported = tomlkit.parse(resolved.export(compiled)).unwrap()
    assert set(exported['patch_lists']) == {
        'Pulsating',
        'Electric Piano',
        '38:Synth PolyKey',
    }


SOUND_LIST = (
    'Scene List\nNo. Scene Name MSB LSB PC Scene Memo\n'
    'A001 Test Scene 85 0 1 Layer; Pulsating; Electric\nPiano\n'
    'C027 Another Scene 85 2 27 Layer\n© Test footer\n01\n'
    '\fPreset Tone List\nBank No. Tone Name MSB LSB PC Category\n'
    'PR-A 0003 Test Tone 87 92 3 38:Synth PolyKey\n'
    'PR-A 0004 Another Tone 87 92 4 34:Synth Lead\n'
    'PR-A 0001 Test Kit 86 64 1 Drums\n'
)
