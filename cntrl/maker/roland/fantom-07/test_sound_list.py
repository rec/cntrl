"""Verify the Roland import with synthetic Sound List rows."""

import runpy
from pathlib import Path

import tomlkit

from cntrl.browser import compiler_inputs, data_files, models, resolved
from cntrl.browser.setup_compiler import compile_inputs
from cntrl.firmware.distribution import controller_directory


def test_import_uses_catalogue_tags_for_selected_patch_lists(tmp_path: Path) -> None:
    importer = runpy.run_path(str(Path(__file__).with_name('import_entry.py')))
    scenes, tones = importer['read_sound_list'](SOUND_LIST)
    options = importer['ImportSoundList'](
        pdf=tmp_path / 'unused.pdf',
        output=tmp_path / 'fantom',
        scene_lists=['Pulsating', 'Electric Piano'],
        tone_lists=['38:Synth PolyKey', 'E.Organ', 'E.Piano'],
    )
    importer['write_catalogues'](options, scenes, tones)
    output = options.output
    text = (output / 'instruments.toml').read_text()
    table = tomlkit.parse(text).unwrap()
    assert '0 = [\n' in text
    assert '[[instruments.' not in text
    for instrument in table['instruments'].values():
        assert 'output' not in instrument
        assert 'channel' not in instrument
        assert 'instrument' not in instrument
        assert 'profile' not in instrument

    scene_table = table['instruments']['fantom07-scenes']
    assert scene_table['programs']['0'][:4] == [
        'Test Scene',
        'A002',
        'Demo with audio',
        'Tagged demo',
    ]
    assert scene_table['tags']['Layer'] == [
        'Test Scene',
        'Tagged demo',
        'Another Scene',
    ]
    tone_table = table['instruments']['fantom07']
    assert tone_table['programs']['11228'][:3] == [{}, {}, 'Test Tone']
    assert tone_table['tags']['Synth PolyKey'] == [
        {
            'name': 'Test Tone',
            'slots': [{'bank': 11228, 'program': 3}, {'bank': 11228, 'program': 7}],
        }
    ]
    errors: list[str] = []
    entries = compiler_inputs.join_tables([table], errors)
    assert not errors
    tones = {(e.bank, e.program): e.tags for e in entries if e.instrument == 'fantom07'}
    assert tones[11228, 3] == ['Synth PolyKey']
    assert tones[11228, 7] == ['Synth PolyKey']
    assert tones[11229, 1] == ['Synth Lead']
    assert tones[11228, 5] == tones[11228, 6] == ['E.Organ']
    assert tones[11228, 8] == tones[11228, 9] == ['E.Piano']
    banks = scene_table['bank_map']
    assert banks == {str(i): {'msb': 85, 'lsb': i} for i in range(4)}
    assert tone_table['bank_encoding'] == 'msb-lsb'
    assert 'bank_map' not in tone_table
    assert not (output / 'scene-lists.toml').exists()
    assert not (output / 'tone-lists.toml').exists()

    source = output / 'setup.toml'
    document = compiler_inputs.read_document(source)
    settings = models.Setup.model_validate(document)
    selected_programs = settings.model_dump()['instruments']['fantom07']['programs']
    assert selected_programs['11229'] == []
    assert selected_programs['11228'][4:9] == [
        'First Organ',
        'Second Organ',
        'Test Tone',
        'First Electric Piano',
        'Second Electric Piano',
    ]
    assert list(settings.patch_lists) == [
        'Pulsating',
        'Electric Piano',
        'Synth PolyKey',
        'E.Organ',
        'E.Piano',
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
        'Synth PolyKey',
        'E.Organ',
        'E.Piano',
    }


SOUND_LIST = (
    'Scene List\nNo. Scene Name MSB LSB PC Scene Memo\n'
    'A001 Test Scene 85 0 1 Layer; Pulsating; Electric\nPiano\n'
    'A003 Demo with audio 85 0 3 Demo Song (c) 2021 Roland Corporation '
    '15 Parts +\nAudio Sample\n'
    'A004 Tagged demo 85 0 4 Demo Song (c) 2021 Roland Corporation 8 Parts; Layer\n'
    'C027 Another Scene 85 2 27 Layer\n© Test footer\n01\n'
    '\fPreset Tone List\nBank No. Tone Name MSB LSB PC Category\n'
    'PR-A 0003 Test Tone 87 92 3 38:Synth PolyKey\n'
    'PR-A 0004 Another Tone 87 92 4 34:Synth Lead\n'
    'PR-A 0005 First Organ 87 92 5 6:E.Organ\n'
    'PR-A 0006 Second Organ 87 92 6 E.Organ\n'
    'PR-A 0007 Test Tone 87 92 7 38:Synth PolyKey\n'
    'PR-A 0008 First Electric Piano 87 92 8 4:E.Piano1\n'
    'PR-A 0009 Second Electric Piano 87 92 9 5:E.Piano2\n'
    'PR-B 0001 Test Tone 87 93 1 34:Synth Lead\n'
    'PR-A 0001 Test Kit 86 64 1 Drums\n'
)
