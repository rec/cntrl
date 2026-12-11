"""Compiler behavior, shared binary fixture and aggregate diagnostics."""

import struct
import sys
from copy import deepcopy
from pathlib import Path

import pytest
import tomlkit

from cntrl.browser import (
    binary_format,
    cli,
    compiler,
    compiler_errors,
    compiler_inputs,
    compiler_wire,
    models,
    patch_graph,
    resolved,
    setup_bundle,
)


@pytest.fixture
def target() -> models.Target:
    return models.Target.model_validate(
        compiler_inputs.read_document(FIXTURES / 'target.json')
    )


def test_legacy_patch_list_setup_compiles_and_exports_current_names(
    target: models.Target,
) -> None:
    legacy = {
        'patch_cycles': {'Sounds': [{'operation': 'next-patch-cycle'}]},
        'patch_cycle_seeds': {'Sounds': 42},
        'scrolling': {'cycles': 'left'},
        'patch_views': {
            'patch': {
                'fields': ['patch_cycle.name', 'display_name'],
                'line_styles': {'patch_cycle.name': {'font_name': 'Arimo'}},
            }
        },
    }
    data = compiler.compile_show(legacy, {}, [], target)
    exported = tomlkit.parse(resolved.export(data)).unwrap()
    assert exported['patch_lists']['Sounds'][0]['operation'] == 'next-patch-list'
    assert exported['patch_list_seeds'] == {'Sounds': 42}
    assert exported['scrolling']['patch_lists'] == 'left'
    assert exported['patch_views']['patch']['fields'][0] == 'patch_list.name'
    assert set(exported['patch_views']['patch']['line_styles']) == {'patch_list.name'}
    assert 'patch_cycles' not in exported
    assert compiler.compile_show(exported, {}, [], target) == data


@pytest.mark.parametrize('period', [5, '5 seconds', '5000 ms'])
def test_custom_pulse_round_trip(
    show: dict[str, object],
    definitions: object,
    target: models.Target,
    period: int | str,
) -> None:
    show['target_pulse'] = {
        'period': period,
        'delay': '1500 ms',
        'minimum': 20,
        'maximum': 100,
    }
    show['foreground_brightness_limit'] = '40%'
    show['navigation'] = {'hold_delay': '2 seconds', 'repeat_interval': '250 ms'}
    data = compiler.compile_show(show, definitions, [], target)
    exported = tomlkit.parse(resolved.export(data)).unwrap()
    settings = models.Setup.model_validate(exported)
    assert settings.target_pulse == models.TargetPulse(
        period=5, delay=1.5, minimum=20, maximum=100
    )
    assert settings.foreground_brightness_limit == 0.4
    assert settings.navigation == models.NavigationSettings(
        hold_delay=2, repeat_interval=0.25
    )
    assert compiler.compile_show(exported, {}, [], target) == data


@pytest.mark.parametrize(
    'pulse',
    [
        {'delay': -1},
        {'delay': 65.536},
        {'delay': '2 Hz'},
        {'delay': 0.0001},
        {'period': 0},
        {'period': '2 Hz'},
        {'period': 65.536},
        {'period': 0.0021},
        {'minimum': 129},
        {'maximum': 0},
        {'minimum': 100, 'maximum': 90},
    ],
)
def test_invalid_pulse_is_rejected(pulse: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        models.TargetPulse.model_validate(pulse)


@pytest.mark.parametrize('value', [0, 65.536, 0.0011, True, '1 Hz'])
def test_invalid_navigation_timing_is_rejected(value: object) -> None:
    for n in ('hold_delay', 'repeat_interval'):
        with pytest.raises(ValueError):
            models.NavigationSettings.model_validate({n: value})


def test_pages_round_trip(
    show: dict[str, object], definitions: object, target: models.Target
) -> None:
    show['page_settings'] = {
        'refresh_interval': '2 seconds',
        'clock_timeout': '500 ms',
        'clocks_per_quarter': 96,
        'clock_average_beats': 2,
        'tap_intervals': 6,
        'minimum_taps': 3,
        'title_font': 'Arimo',
        'clock_bpms': [90, 123, 405],
        'clock_outputs': ['din', 'trs'],
        'autoselect_clock': False,
        'minimum_interval': '80 ms',
        'reset_gap': 4,
        'flash_fraction': '20%',
        'flasher_diameter': 36,
        'annulus': 12,
        'tempo_font': 'CourierPrime',
        'status_font': 'Arimo',
        'off_color': '0x300000',
        'on_color': '0xFF2200',
        'background_color': '0x123456',
    }
    data = compiler.compile_show(show, definitions, [], target)
    exported = tomlkit.parse(resolved.export(data)).unwrap()
    settings = models.Setup.model_validate(exported).page_settings
    assert settings.clocks_per_quarter == 96 and settings.minimum_taps == 3
    assert settings.clock_bpms == [90, 123, 405]
    assert settings.clock_outputs == ['din', 'trs'] and not settings.autoselect_clock
    assert settings.title_font == 'Arimo'
    assert settings.refresh_interval == 2 and settings.flash_fraction == 0.2
    assert settings.tempo_font == 'CourierPrime'
    assert compiler.compile_show(exported, {}, [], target) == data


@pytest.mark.parametrize(
    'settings',
    [
        {'clocks_per_quarter': 0},
        {'clock_outputs': ['din', 'din']},
        {'clock_outputs': ['missing']},
        {'clock_bpms': []},
        {'clock_bpms': [0]},
        {'clock_source': 'internal'},
        {'autoselect_clock': 1},
        {'tap_intervals': 9},
        {'minimum_taps': 6},
        {'minimum_interval': 4, 'reset_gap': 3},
        {'flash_fraction': '1 Hz'},
        {'flash_fraction': 0},
        {'flash_fraction': 1.001},
        {'flash_fraction': 0.4001},
        {'flasher_diameter': 70},
        {'off_color': 'bad-color'},
        {'background_color': 'bad-color'},
        {'decimals': 3},
    ],
)
def test_invalid_pages_are_rejected(
    show: dict[str, object],
    definitions: object,
    target: models.Target,
    settings: dict[str, object],
) -> None:
    show['page_settings'] = settings
    with pytest.raises(compiler_errors.CompilationError):
        compiler.compile_show(show, definitions, [], target)


@pytest.fixture
def definitions() -> object:
    return compiler_inputs.read_document(FIXTURES / 'definitions.json')


@pytest.fixture
def show() -> dict[str, object]:
    value = compiler_inputs.read_document(FIXTURES / 'show.json')
    assert isinstance(value, dict)
    return value


def test_compiler_matches_shared_cpp_fixture(
    show: dict[str, object], definitions: object, target: models.Target
) -> None:
    result = compiler.compile_show(show, definitions, [], target)
    assert result.hex() == (FIXTURES / 'show.golden').read_text().strip()
    assert compiler_wire.HEADER.unpack_from(result)[2:7] == (1500, len(result), 2, 2, 4)
    assert compiler_wire.HEADER.unpack_from(result)[1] == compiler_wire.DOCUMENT_VERSION
    assert compiler_wire.HEADER.unpack_from(result)[7] == 192 | 2048 | 4096


@pytest.mark.parametrize('duration', [0.001, 1.0, 2.0, 0.75, 65.535])
def test_scroll_durations_and_directions_survive_resolved_export(
    show: dict[str, object],
    definitions: object,
    target: models.Target,
    duration: float,
) -> None:
    show['scrolling'] = {
        'horizontal_duration': duration,
        'vertical_duration': 0.375,
        'send': 'up',
        'patches': 'down',
        'patch_lists': 'left',
    }
    data = compiler.compile_show(show, definitions, [], target)
    _, _, _, _, ni, nc, np, _, _, _ = compiler_wire.HEADER.unpack_from(data)
    meta = 76 + ni * 68 + nc * 68 + np * 82
    assert struct.unpack_from('<H', data, meta + 6)[0] == round(duration * 1000)
    exported = tomlkit.parse(resolved.export(data)).unwrap()
    assert exported['scrolling'] == show['scrolling']
    assert (
        models.Setup.model_validate(exported).scrolling.horizontal_duration == duration
    )
    assert compiler.compile_show(exported, {'profiles': []}, [], target) == data


def test_scroll_defaults_use_horizontal_motion(show: dict[str, object]) -> None:
    assert models.Setup.model_validate(show).scrolling.model_dump() == {
        'horizontal_duration': 0.075,
        'vertical_duration': 0.2,
        'send': 'right',
        'patches': 'right',
        'patch_lists': 'right',
    }


@pytest.mark.parametrize('field', ['horizontal_duration', 'vertical_duration'])
@pytest.mark.parametrize('value', ['1 Hz', '66 s', True, 0, '0.5 ms'])
def test_invalid_scroll_duration_is_rejected(field: str, value: object) -> None:
    with pytest.raises(ValueError, match=field):
        models.Setup(scrolling={field: value})


@pytest.mark.parametrize('field', ['send', 'patches', 'patch_lists'])
def test_invalid_scroll_direction_is_rejected(field: str) -> None:
    with pytest.raises(ValueError, match=field):
        models.Setup(scrolling={field: 'diagonal'})


def test_configuration_units_compile_to_the_same_document(
    show: dict[str, object], definitions: object, target: models.Target
) -> None:
    numeric = show | {
        'navigation': {'hold_delay': 1.5, 'repeat_interval': 1},
        'scrolling': {'horizontal_duration': 0.5, 'vertical_duration': 0.25},
        'screensaver_timeout': 60,
        'pad': 4,
        'contrast': 0.6,
    }
    authored = show | {
        'navigation': {'hold_delay': '1500 ms', 'repeat_interval': '1 second'},
        'scrolling': {'horizontal_duration': '500 ms', 'vertical_duration': '250 ms'},
        'screensaver_timeout': '1:00',
        'pad': '4 px',
        'contrast': '60 percent',
    }
    assert compiler.compile_show(
        authored, definitions, [], target
    ) == compiler.compile_show(numeric, definitions, [], target)


@pytest.mark.parametrize(
    'field,value',
    [
        ('pad', '1 mm'),
        ('font_size', '8.5 px'),
        ('contrast', '101 percent'),
    ],
)
def test_configuration_units_retain_constraints(
    show: dict[str, object], field: str, value: object
) -> None:
    with pytest.raises(ValueError, match=field):
        models.Setup.model_validate(show | {field: value})


def test_target_units_normalize_before_compilation(target: models.Target) -> None:
    data = target.model_dump()
    data['displays'][0].update(width='160 px', height='128 px')
    data['fonts'][0]['sizes']['8 px'] = data['fonts'][0]['sizes'].pop(8)
    data['fonts'][0]['sizes']['8 px'].update(line_height='8 px', top='0 px')
    assert models.Target.model_validate(data) == target


@pytest.mark.parametrize(
    'field,value',
    [('font_size', 8), ('autoscale_fonts', True), ('font_name', 'Arimo')],
)
def test_removed_show_sizing_controls_are_rejected(
    show: dict[str, object], field: str, value: object
) -> None:
    with pytest.raises(ValueError, match=field):
        models.Setup.model_validate(show | {field: value})


def test_patch_table_uses_filename_only_for_missing_instruments(tmp_path: Path) -> None:
    path = tmp_path / 'pman.toml'
    path.write_text(
        '[[patches]]\nprogram = 1\n'
        '[[patches]]\nprogram = 2\ninstrument = "vl70"\n'
        '[[patches]]\nprogram = 3\ninstrument = ""\n'
    )
    table = compiler_inputs.read_document(path)
    assert isinstance(table, dict)
    assert [p['instrument'] for p in table['patches']] == ['pman', 'vl70', '']


@pytest.mark.parametrize(
    'device, host', [(True, True), (False, True), (True, False), (False, False)]
)
def test_usb_ports_round_trip_independently(
    show: dict[str, object],
    definitions: object,
    target: models.Target,
    device: bool,
    host: bool,
) -> None:
    defaults = models.Setup.model_validate(show)
    assert defaults.usb_device_midi and defaults.usb_host_midi
    show.update(usb_device_midi=device, usb_host_midi=host)
    data = compiler.compile_show(show, definitions, [], target)
    exported = tomlkit.parse(resolved.export(data)).unwrap()
    assert exported['usb_device_midi'] is device
    assert exported['usb_host_midi'] is host
    assert bool(data[19] & 8) is device
    assert bool(data[19] & 16) is host
    assert compiler.compile_show(exported, {}, [], target) == data


def test_trs_roles_control_routing_and_round_trip(target: models.Target) -> None:
    jack = 'configurable-1'
    setup = {'patch_lists': {'Live': [{'type': 'start', 'output': jack}]}}
    capable = target.model_copy(
        update={
            'midi_endpoints': [
                e.model_copy(update={'output': e.output or e.name == jack})
                for e in target.midi_endpoints
            ],
            'trs_ports': {jack: ['midi-a', 'midi-b', 'expression', 'aux', 'off']},
        }
    )
    for mode in ('midi-a', 'midi-b'):
        configured = setup | {'trs_ports': {jack: mode}}
        with pytest.raises(compiler_errors.CompilationError, match='unsupported role'):
            compiler.compile_show(configured, {}, [], target)
        data = compiler.compile_show(configured, {}, [], capable)
        exported = tomlkit.parse(resolved.export(data)).unwrap()
        assert exported['trs_ports'] == {jack: mode}
        assert compiler.compile_show(exported, {}, [], capable) == data
    for modes in ({}, {jack: 'expression'}, {jack: 'aux'}, {jack: 'off'}):
        with pytest.raises(
            compiler_errors.CompilationError, match='unavailable output'
        ):
            compiler.compile_show(setup | {'trs_ports': modes}, {}, [], capable)


def test_clock_output_requires_enabled_trs_and_usb_routes(
    target: models.Target,
) -> None:
    jack = 'configurable-1'
    capable = target.model_copy(
        update={
            'midi_endpoints': [
                e.model_copy(
                    update={'output': e.output or e.name in (jack, 'usb-device')}
                )
                for e in target.midi_endpoints
            ],
            'trs_ports': {jack: ['midi-a', 'expression']},
        }
    )
    setup = {
        'page_settings': {'clock_outputs': [jack, 'usb-device']},
        'trs_ports': {jack: 'midi-a'},
    }
    data = compiler.compile_show(setup, {}, [], capable)
    exported = tomlkit.parse(resolved.export(data)).unwrap()
    assert exported['page_settings']['clock_outputs'] == [jack, 'usb-device']
    assert exported['trs_ports'] == {jack: 'midi-a'}
    assert compiler.compile_show(exported, {}, [], capable) == data
    for overrides in ({'trs_ports': {jack: 'expression'}}, {'usb_device_midi': False}):
        with pytest.raises(
            compiler_errors.CompilationError, match='clock_outputs: unavailable output'
        ):
            compiler.compile_show(setup | overrides, {}, [], capable)


@pytest.mark.parametrize('enabled', [None, False, True])
def test_usb_midi_switch_round_trips(
    show: dict[str, object],
    definitions: object,
    target: models.Target,
    enabled: bool | None,
) -> None:
    assert models.Setup.model_validate(show).is_midi_interface is False
    if enabled is not None:
        show['is_midi_interface'] = enabled
    data = compiler.compile_show(show, definitions, [], target)
    assert bool(data[19] & 2) is (enabled is True)
    exported = tomlkit.parse(resolved.export(data)).unwrap()
    assert exported['is_midi_interface'] is (enabled is True)
    assert compiler.compile_show(exported, {'profiles': []}, [], target) == data


@pytest.mark.parametrize(
    'field',
    ['is_midi_interface', 'usb_device_midi', 'usb_host_midi', 'forward_device_to_host'],
)
@pytest.mark.parametrize('value', [1, 'true', None])
def test_usb_midi_switch_rejects_non_booleans(
    show: dict[str, object],
    definitions: object,
    target: models.Target,
    value: object,
    field: str,
) -> None:
    show[field] = value
    with pytest.raises(compiler_errors.CompilationError, match=field):
        compiler.compile_show(show, definitions, [], target)


@pytest.mark.parametrize('enabled', [None, False, True])
def test_animation_color_cycle_round_trips_independently_of_splash(
    show: dict[str, object],
    definitions: object,
    target: models.Target,
    enabled: bool | None,
) -> None:
    if enabled is not None:
        show['animation_color_cycle'] = enabled
    data = compiler.compile_show(show, definitions, [], target)
    assert bool(compiler_wire.HEADER.unpack_from(data)[7] & 1024) is bool(enabled)
    exported = tomlkit.parse(resolved.export(data)).unwrap()
    assert exported['animation_color_cycle'] is bool(enabled)
    assert exported['splash_movie'] == []
    assert compiler.compile_show(exported, {}, [], target) == data


@pytest.mark.parametrize('value', [1, 'false', None])
def test_animation_color_cycle_rejects_non_booleans(
    show: dict[str, object], definitions: object, target: models.Target, value: object
) -> None:
    show['animation_color_cycle'] = value
    with pytest.raises(compiler_errors.CompilationError, match='animation_color_cycle'):
        compiler.compile_show(show, definitions, [], target)


@pytest.mark.parametrize('brightness', [0, 32, 255])
def test_brightness_is_encoded_in_show(
    show: dict[str, object], definitions: object, target: models.Target, brightness: int
) -> None:
    show['brightness'] = brightness
    result = compiler.compile_show(show, definitions, [], target)
    assert compiler_wire.HEADER.unpack_from(result)[7] & 255 == brightness


@pytest.mark.parametrize('movie', [None, '', []])
def test_movies_default_to_disabled(
    show: dict[str, object],
    definitions: object,
    target: models.Target,
    movie: str | list[str] | None,
) -> None:
    assert models.Setup.model_validate(show).splash_movie == []
    if movie is not None:
        show['splash_movie'] = movie
    result = compiler.compile_show(show, definitions, [], target)
    assert not result[19] & 1


@pytest.mark.parametrize('seconds', [0, 3, 2147483])
def test_screensaver_timeout_is_encoded_in_milliseconds(
    show: dict[str, object], definitions: object, target: models.Target, seconds: int
) -> None:
    assert models.Setup.model_validate(show).screensaver_timeout == 0
    show['screensaver_timeout'] = seconds
    result = compiler.compile_show(show, definitions, [], target)
    assert compiler_wire.HEADER.unpack_from(result)[9] == seconds * 1000


@pytest.mark.parametrize('seconds', [-1, 2147484, True, 0.5, '3 Hz', '0.5 s'])
def test_invalid_screensaver_timeout_is_rejected(
    show: dict[str, object], definitions: object, target: models.Target, seconds: object
) -> None:
    show['screensaver_timeout'] = seconds
    with pytest.raises(compiler_errors.CompilationError, match='screensaver_timeout'):
        compiler.compile_show(show, definitions, [], target)


@pytest.mark.parametrize('brightness', [-1, 256, True, 1.5, '64'])
def test_invalid_brightness_is_rejected(
    show: dict[str, object],
    definitions: object,
    target: models.Target,
    brightness: object,
) -> None:
    show['brightness'] = brightness
    with pytest.raises(compiler_errors.CompilationError, match='brightness'):
        compiler.compile_show(show, definitions, [], target)


def test_toml_json_and_explicit_patch_tables_agree(
    show: dict[str, object], definitions: object, target: models.Target
) -> None:
    import tomlkit

    toml = tomlkit.parse(tomlkit.dumps(show)).unwrap()
    assert compiler.compile_show(
        toml, definitions, [], target
    ) == compiler.compile_show(show, definitions, [], target)
    assert patch_graph.normalize_patch(
        {
            'volume': 100,
            'name': 'Flute',
            'type': 'program-change',
            'instrument': 'a',
            'program': 12,
            'bank': 0,
        }
    ) == models.ProgramChange(
        type='program-change',
        instrument='a',
        program=12,
        bank=0,
        volume=100,
        name='Flute',
    )
    first = patch_graph.normalize_patch(
        {'type': 'program-change', 'instrument': 'a', 'program': 'Name:.*'}
    )
    second = patch_graph.normalize_patch(
        {'type': 'program-change', 'instrument': 'a', 'program': '^12$'}
    )
    assert isinstance(first, models.ProgramChange) and first.program == 'Name:.*'
    assert isinstance(second, models.ProgramChange) and second.program == '^12$'


@pytest.mark.parametrize(
    'value',
    [
        {'patch': ':a:12:100', 'volume': 100},
        {'type': 'program-change', 'instrument': 'a', 'program': 12, 'bank': '-'},
        {'type': 'program-change', 'instrument': 'a', 'program': 129},
        {'type': 'program-change', 'instrument': 'a', 'program': 0},
    ],
)
def test_invalid_shorthand_is_rejected(value: object) -> None:
    with pytest.raises(ValueError):
        patch_graph.normalize_patch(value)


@pytest.mark.parametrize('key', [':a:1:2:3:4:5', ':'])
def test_reference_uses_literal_patch_key(key: str, target: models.Target) -> None:
    setup = {'patches': {'alias': {'patch': key}}}
    with pytest.raises(compiler_errors.CompilationError) as error:
        compiler.compile_show(setup, {}, [], target)
    assert f'{key!r} does not exist' in str(error.value)


def test_reports_errors_across_all_patch_entries(
    show: dict[str, object], definitions: object, target: models.Target
) -> None:
    show['patch_lists'] = {
        'wind': [
            {
                'type': 'program-change',
                'instrument': 'a',
                'program': 0,
                'volume': 128,
                'pan': 64,
            },
            {'type': 'program-change', 'instrument': 'a', 'program': '[invalid'},
            {'type': 'program-change', 'instrument': 'missing', 'program': 1},
            {'type': 'program-change', 'instrument': 'a', 'program': 'no match'},
            {'name': '☃', 'type': 'program-change', 'instrument': 'a', 'program': 12},
            {'bank': 999, 'type': 'program-change', 'instrument': 'a', 'program': 1},
        ]
    }
    with pytest.raises(compiler_errors.CompilationError) as failure:
        compiler.compile_show(show, definitions, [], target)
    message = str(failure.value)
    for index in range(6):
        assert f'wind[{index}]' in message
    assert 'volume' in message and 'pan' in message
    assert '☃' in message and 'bank 999' in message


@pytest.mark.parametrize('take_first', [False, True])
def test_zero_matches_always_fail(
    show: dict[str, object],
    definitions: object,
    target: models.Target,
    take_first: bool,
) -> None:
    show['take_first_match'] = take_first
    show['patch_lists'] = {
        'wind': [{'type': 'program-change', 'instrument': 'a', 'program': 'absent'}]
    }
    with pytest.raises(compiler_errors.CompilationError, match='no patch matches'):
        compiler.compile_show(show, definitions, [], target)


def test_regex_search_uses_first_seen_order_and_explicit_bank_filter(
    show: dict[str, object], definitions: object, target: models.Target
) -> None:
    table = {
        'patches': [
            {
                'instrument': 'synth',
                'profile': 'stock',
                'program': 9,
                'name': 'My Flute',
                'bank': 0,
            },
            {
                'instrument': 'synth',
                'profile': 'stock',
                'program': 2,
                'name': 'Other Flute',
            },
        ]
    }
    show['patch_lists'] = {
        'wind': [{'type': 'program-change', 'instrument': 'a', 'program': 'Flute'}]
    }
    with pytest.raises(compiler_errors.CompilationError, match='multiple matches'):
        compiler.compile_show(show, definitions, [table], target)
    show['take_first_match'] = True
    data = compiler.compile_show(show, definitions, [table], target)
    patch_offset = 76 + 2 * 68 + 68
    assert data[patch_offset + 4 : patch_offset + 7] == bytes([8, 1, 2])
    show['take_first_match'] = False
    show['patch_lists'] = {
        'wind': [
            {'bank': 0, 'type': 'program-change', 'instrument': 'a', 'program': 'Flute'}
        ]
    }
    assert compiler.compile_show(show, definitions, [table], target) == data
    show['patch_lists'] = {
        'wind': [{'type': 'program-change', 'instrument': 'a', 'program': '^Flute$'}]
    }
    with pytest.raises(compiler_errors.CompilationError, match='no patch matches'):
        compiler.compile_show(show, definitions, [table], target)


@pytest.mark.parametrize('selector', [1, '^Trumpet 2$'])
@pytest.mark.parametrize(
    ('program_label', 'patch_label', 'expected'),
    [
        (None, None, 'Trumpet 2'),
        ('Muted Trumpet', None, 'Muted Trumpet'),
        ('Muted Trumpet', 'Opening solo', 'Opening solo'),
        (None, 'Opening solo', 'Opening solo'),
    ],
)
def test_display_name_precedence_preserves_original_and_round_trips(
    show: dict[str, object],
    definitions: object,
    target: models.Target,
    selector: int | str,
    program_label: str | None,
    patch_label: str | None,
    expected: str,
) -> None:
    table = {
        'patches': [
            {
                'instrument': 'synth',
                'profile': 'stock',
                'program': 1,
                'name': 'Trumpet 2',
                'display_name': program_label,
            }
        ]
    }
    show['patch_lists'] = {
        'wind': [
            {
                'type': 'program-change',
                'instrument': 'a',
                'program': selector,
                'display_name': patch_label,
            }
        ]
    }
    data = compiler.compile_show(show, definitions, [table], target)
    offset = 76 + 2 * 68 + 68
    assert data[offset + 4] == 0
    assert data[offset + 12 : offset + 76].split(b'\0')[0].decode() == expected
    exported = tomlkit.parse(resolved.export(data)).unwrap()
    program = exported['definitions']['programs'][0]
    assert program['name'] == 'Trumpet 2'
    assert program.get('display_name') == program_label
    assert exported['patch_lists']['wind'][0].get('display_name') == patch_label
    assert compiler.compile_show(exported, {'profiles': []}, [], target) == data


def test_two_show_labels_share_one_program_description(
    show: dict[str, object], definitions: object, target: models.Target
) -> None:
    assert isinstance(definitions, dict)
    show['definitions'] = dict(
        definitions,
        programs=[
            {
                'instrument': 'synth',
                'profile': 'stock',
                'program': 1,
                'name': 'Trumpet 2',
                'display_name': 'Muted Trumpet',
            }
        ],
    )
    show['patch_lists'] = {
        'wind': [
            {
                'display_name': 'Opening solo',
                'type': 'program-change',
                'instrument': 'a',
                'program': 'Trumpet',
            },
            {
                'display_name': 'Encore',
                'type': 'program-change',
                'instrument': 'a',
                'program': 'Trumpet',
            },
        ]
    }
    data = compiler.compile_show(show, {}, [], target)
    exported = tomlkit.parse(resolved.export(data)).unwrap()
    assert len(exported['definitions']['programs']) == 1
    assert [p['display_name'] for p in exported['patch_lists']['wind']] == [
        'Opening solo',
        'Encore',
    ]
    assert compiler.compile_show(exported, {}, [], target) == data
    show['patch_lists'] = {
        'wind': [
            {'type': 'program-change', 'instrument': 'a', 'program': 'Muted Trumpet'}
        ]
    }
    with pytest.raises(compiler_errors.CompilationError, match='no patch matches'):
        compiler.compile_show(show, {}, [], target)


def test_display_override_does_not_require_rendering_original_name(
    show: dict[str, object], definitions: object, target: models.Target
) -> None:
    original = 'Trumpet ' + 'é' * 80
    table = {
        'patches': [
            {
                'instrument': 'synth',
                'profile': 'stock',
                'program': 1,
                'name': original,
                'display_name': 'Trumpet',
            }
        ]
    }
    show['patch_lists'] = {
        'wind': [{'type': 'program-change', 'instrument': 'a', 'program': 1}]
    }
    data = compiler.compile_show(show, definitions, [table], target)
    exported = tomlkit.parse(resolved.export(data)).unwrap()
    assert exported['definitions']['programs'][0]['name'] == original
    assert compiler.compile_show(exported, {}, [], target) == data


def test_name_cannot_override_known_synthesizer_name(
    show: dict[str, object], definitions: object, target: models.Target
) -> None:
    table = {
        'patches': [
            {
                'instrument': 'synth',
                'profile': 'stock',
                'program': 1,
                'name': 'Trumpet 2',
            }
        ]
    }
    show['patch_lists'] = {
        'wind': [
            {
                'name': 'Opening solo',
                'type': 'program-change',
                'instrument': 'a',
                'program': 1,
            }
        ]
    }
    with pytest.raises(compiler_errors.CompilationError, match='use display_name'):
        compiler.compile_show(show, definitions, [table], target)


def test_table_conflicts_are_collected_and_missing_metadata_is_filled(
    show: dict[str, object], definitions: object, target: models.Target
) -> None:
    base = {'instrument': 'synth', 'profile': 'stock', 'program': 1}
    show['patch_lists'] = {
        'wind': [{'type': 'program-change', 'instrument': 'a', 'program': 'Flute'}]
    }
    first = {'patches': [dict(base, tags=['wind'])]}
    second = {'patches': [dict(base, name='Flute', tags=['wind', 'acoustic'])]}
    compiler.compile_show(show, definitions, [first, second], target)
    conflict = {
        'patches': [dict(base, name='Sax', description='new'), dict(base, name='Oboe')]
    }
    with pytest.raises(compiler_errors.CompilationError) as failure:
        compiler.compile_show(show, definitions, [second, conflict], target)
    assert sum('conflicting name' in e for e in failure.value.errors) == 2


def test_bankless_pc_is_not_bank_zero_and_omission_sends_no_bank(
    show: dict[str, object], definitions: object, target: models.Target
) -> None:
    show['patch_lists'] = {
        'wind': [{'type': 'program-change', 'instrument': 'a', 'program': 12}]
    }
    data = compiler.compile_show(show, definitions, [], target)
    offset = 76 + 2 * 68 + 68
    assert data[offset + 4 : offset + 9] == bytes([11, 255, 255, 255, 255])
    assert data[offset + 12 : offset + 17] == b'PC 12'
    show['patch_lists'] = {
        'wind': [
            {'type': 'program-change', 'instrument': 'a', 'program': 12, 'bank': 0}
        ]
    }
    data = compiler.compile_show(show, definitions, [], target)
    assert data[offset + 5 : offset + 7] == bytes([1, 2])
    assert b'Bank 0 / PC 12' in data


def test_all_display_fields_are_checked(
    show: dict[str, object], definitions: object, target: models.Target
) -> None:
    show['patch_lists'] = {
        'bad\ntag': [
            {
                'type': 'program-change',
                'instrument': 'a',
                'program': 1,
                'name': 'x' * 64,
            }
        ]
    }
    with pytest.raises(compiler_errors.CompilationError) as failure:
        compiler.compile_show(show, definitions, [], target)
    assert len(failure.value.errors) >= 2


def test_profile_sysex_files_are_not_read_or_encoded(
    show: dict[str, object], definitions: object, target: models.Target
) -> None:
    assert isinstance(definitions, dict)
    modified = deepcopy(definitions)
    modified['profiles'][0]['sysex'] = ['/does/not/exist.syx']
    assert compiler.compile_show(show, modified, [], target) == compiler.compile_show(
        show, definitions, [], target
    )


def test_bad_tag_does_not_hide_errors_in_other_tags(
    show: dict[str, object], definitions: object, target: models.Target
) -> None:
    show['patch_lists'] = {
        'bad': 1,
        'wind': [{'type': 'program-change', 'instrument': 'missing', 'program': 12}],
    }
    with pytest.raises(compiler_errors.CompilationError) as failure:
        compiler.compile_show(show, definitions, [], target)
    assert 'patch_lists.bad' in str(failure.value)
    assert 'patch_lists.wind[0]' in str(failure.value)


def test_cli_compiles_and_reports_counts_and_routes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    output = tmp_path / 'show.bin'
    monkeypatch.setattr(
        sys,
        'argv',
        [
            'cntrl',
            'compile',
            str(FIXTURES / 'show.json'),
            '--definitions',
            str(FIXTURES / 'definitions.json'),
            '--target',
            str(FIXTURES / 'target.json'),
            '--output',
            str(output),
        ],
    )
    cli.main()
    expected = bytes.fromhex((FIXTURES / 'show.golden').read_text())
    assert (
        binary_format.core(setup_bundle.unpack(output.read_bytes())['show']).hex()
        == setup_bundle.reindex({'show': expected})['show'].hex()
    )
    report = capsys.readouterr().out
    assert '2 instruments, 2 patch lists, 4 patches' in report
    assert 'a: channel 1 to din' in report and 'b: channel 2 to trs' in report


def test_cli_does_not_write_binary_when_patches_have_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    document = tmp_path / 'invalid.toml'
    document.write_text(
        '[instruments.a]\ninstrument="synth"\nprofile="stock"\nchannel=1\noutput="din"\n'
        '[[patch_lists.wind]]\ntype="program-change"\ninstrument="a"\nprogram=0\n'
        '[[patch_lists.wind]]\ntype="program-change"\ninstrument="a"\nprogram=129\n'
    )
    output = tmp_path / 'show.bin'
    monkeypatch.setattr(
        sys,
        'argv',
        [
            'cntrl',
            'compile',
            str(document),
            '--definitions',
            str(FIXTURES / 'definitions.json'),
            '--target',
            str(FIXTURES / 'target.json'),
            '--output',
            str(output),
        ],
    )
    with pytest.raises(SystemExit) as failure:
        cli.main()
    assert 'wind[0]' in str(failure.value) and 'wind[1]' in str(failure.value)
    assert not output.exists()


@pytest.mark.parametrize('error_type', [ValueError, OSError])
def test_cli_preserves_unexpected_compile_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error_type: type[Exception]
) -> None:
    failure = error_type('unexpected bundle failure')

    def fail(*args: object, **kwargs: object) -> None:
        raise failure

    monkeypatch.setattr(setup_bundle, 'build', fail)
    monkeypatch.setattr(
        sys,
        'argv',
        [
            'cntrl',
            'compile',
            str(FIXTURES / 'show.json'),
            '--definitions',
            str(FIXTURES / 'definitions.json'),
            '--target',
            str(FIXTURES / 'target.json'),
            '--output',
            str(tmp_path / 'show.bin'),
        ],
    )
    with pytest.raises(error_type) as caught:
        cli.main()
    assert caught.value is failure


@pytest.mark.parametrize('bad_manifest', [False, True])
def test_cli_reports_expected_compile_file_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad_manifest: bool
) -> None:
    document = tmp_path / 'show.json'
    document.write_bytes((FIXTURES / 'show.json').read_bytes())
    manifest = tmp_path / 'cntrl-session.toml'
    if bad_manifest:
        manifest.write_text('[invalid')
    output = tmp_path / 'missing' / 'show.bin'
    monkeypatch.setattr(
        sys,
        'argv',
        [
            'cntrl',
            'compile',
            str(document),
            '--definitions',
            str(FIXTURES / 'definitions.json'),
            '--target',
            str(FIXTURES / 'target.json'),
            '--output',
            str(output),
        ],
    )
    with pytest.raises(SystemExit) as caught:
        cli.main()
    assert str(manifest if bad_manifest else output) in str(caught.value)
    assert not output.exists()


def test_cli_preserves_repeated_table_inputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = FIXTURES.parents[1] / 'examples/browser'
    output = tmp_path / 'show.bin'
    monkeypatch.setattr(
        sys,
        'argv',
        [
            'cntrl',
            'compile',
            str(root / 'patches.toml'),
            '--definitions',
            str(root / 'definitions.toml'),
            '--table',
            str(root / 'table.toml'),
            '--table',
            str(root / 'tags.toml'),
            '--target',
            str(FIXTURES / 'target.json'),
            '--output',
            str(output),
        ],
    )
    cli.main()
    assert compiler_wire.HEADER.unpack_from(
        binary_format.core(setup_bundle.unpack(output.read_bytes())['patches'])
    )[4:7] == (1, 2, 3)


FIXTURES = Path(__file__).resolve().parents[1] / 'firmware' / 'test'
