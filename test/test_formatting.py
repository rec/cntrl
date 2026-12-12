"""Seeded, optional patch list styles and their compiled presentation."""

from pathlib import Path
from random import getstate

import pytest
import tomlkit
from pydantic import ValidationError
from test_display_format import lines

from cntrl.browser import (
    compiler,
    compiler_inputs,
    display,
    formatting,
    graphics,
    models,
    resolved,
)


@pytest.fixture
def target() -> models.Target:
    return models.Target.model_validate(
        compiler_inputs.read_document(FIXTURES / 'target.json')
    )


def test_custom_foreground_brightness_limit(target: models.Target) -> None:
    styles = formatting.styles(
        models.Setup(foreground_brightness_limit=0.3),
        [(n, None) for n in ('a', 'b', 'c')],
        target,
        formatting.PATCH_LIST_SEED_SALT,
    )
    for s in styles.values():
        assert s.foreground_color is not None
        red, green, blue = graphics.color(s.foreground_color)
        assert 299 * red + 587 * green + 114 * blue < 0.3 * 255000
    with pytest.raises(ValueError, match='no eligible colors'):
        formatting.styles(
            models.Setup(foreground_brightness_limit=0.0001, background_color='black'),
            [('a', None)],
            target,
            formatting.PATCH_LIST_SEED_SALT,
        )


def test_seeded_patch_lists_keep_their_styles_when_neighbors_change(
    target: models.Target,
) -> None:
    keys = [(str(i), None) for i in range(12)]
    state = getstate()
    show = models.Setup()
    styles = formatting.styles(show, keys, target, formatting.PATCH_LIST_SEED_SALT)
    regrouped = formatting.styles(
        show,
        [*reversed(keys[2:]), ('new list', None)],
        target,
        formatting.PATCH_LIST_SEED_SALT,
    )
    assert {k: regrouped[k] for k in keys[2:]} == {k: styles[k] for k in keys[2:]}
    assert getstate() == state
    assert all(
        s.background_color == show.background_color == '0xFFF8D8'
        for s in styles.values()
    )
    assert all(
        s.foreground_color is not None
        and graphics.distance(
            graphics.color(s.foreground_color), graphics.color(show.background_color)
        )
        > show.contrast
        for s in styles.values()
    )
    assert styles != formatting.styles(
        models.Setup(seed=1), keys, target, formatting.PATCH_LIST_SEED_SALT
    )


def test_background_anchor_excludes_its_color(
    target: models.Target,
) -> None:
    styles = formatting.styles(
        models.Setup(background_color='black'),
        [(n, None) for n in ('a', 'b', 'c')],
        target,
        formatting.PATCH_LIST_SEED_SALT,
    )
    assert all(s.background_color == 'black' for s in styles.values())
    assert all(s.foreground_color != '0x000000' for s in styles.values())


def test_impossible_generated_contrast_is_reported(target: models.Target) -> None:
    with pytest.raises(ValueError, match='brightness limit and contrast'):
        formatting.styles(
            models.Setup(contrast=1),
            [('a', None)],
            target,
            formatting.PATCH_LIST_SEED_SALT,
        )


@pytest.mark.parametrize('seed', [0, 1, 42])
def test_generated_foregrounds_stay_below_half_brightness(
    seed: int,
    target: models.Target,
) -> None:
    styles = formatting.styles(
        models.Setup(seed=seed),
        [(str(i), None) for i in range(64)],
        target,
        formatting.PATCH_LIST_SEED_SALT,
    )
    for style in styles.values():
        assert style.foreground_color is not None
        red, green, blue = graphics.color(style.foreground_color)
        assert (0.299 * red + 0.587 * green + 0.114 * blue) / 255 < 0.5


def test_disabled_filling_does_not_generate_styles(target: models.Target) -> None:
    assert (
        formatting.styles(
            models.Setup(fill_in_styles=False),
            [('a', None)],
            target,
            formatting.PATCH_LIST_SEED_SALT,
        )
        == {}
    )
    assert (
        formatting.styles(models.Setup(), [], target, formatting.PATCH_LIST_SEED_SALT)
        == {}
    )


@pytest.mark.parametrize(
    'values',
    [
        {'background_color': []},
        {'seed': True},
        {'fill_in_styles': 1},
        *[
            {'style': {'horizontal_scale': v}}
            for v in [0, -1, float('nan'), float('inf'), True]
        ],
    ],
)
def test_formatting_settings_are_validated(values: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        models.Setup.model_validate(values)


def test_invalid_background_is_reported(target: models.Target) -> None:
    with pytest.raises(ValueError, match='unknown color'):
        formatting.styles(
            models.Setup(background_color='wrong'),
            [('a', None)],
            target,
            formatting.PATCH_LIST_SEED_SALT,
        )


@pytest.mark.parametrize('seed', [0, None])
def test_generated_formatting_survives_export(
    seed: int | None, target: models.Target
) -> None:
    show = compiler_inputs.read_document(FIXTURES / 'show.json')
    assert isinstance(show, dict)
    show.update(fill_in_styles=True, seed=seed)
    show['patch_lists']['synth'] = {'patches': show['patch_lists']['synth'], 'seed': 72}
    show['patch_lists']['wind'][0]['seed'] = 12
    data = compiler.compile_show(
        show, compiler_inputs.read_document(FIXTURES / 'definitions.json'), [], target
    )
    exported = tomlkit.parse(resolved.export(data)).unwrap()
    assert isinstance(exported['seed'], int)
    if seed is not None:
        assert exported['seed'] == seed
    assert exported['patch_lists']['synth']['seed'] == 72
    assert exported['patch_lists']['wind'][0]['seed'] == 12
    assert compiler.compile_show(exported, {}, [], target) == data


def test_patch_list_formatting_is_shared_without_overriding_authored_properties(
    target: models.Target,
) -> None:
    show = models.Setup(style=models.Style(foreground_color='red'))
    patches = [
        display.DisplayPatch(values={'patch_list.name': 'wind', 'display_name': n})
        for n in ['Flute', 'Oboe']
    ]
    patches[1] = patches[1].model_copy(
        update={'program_style': models.Style(font_name='Arimo')}
    )
    _, references, block = display.compile_display(show, patches, target)
    # Equal list headings share a page style. Program overrides stay local.
    first = lines(block, references[0][0])
    second = lines(block, references[1][0])
    assert first[0][1] == second[0][1]
    assert all(r[1][4] == graphics.rgb565((255, 0, 0)) for r in first + second)
    assert {r[1][5] for r in first + second} == {first[0][1][5]}
    assert second[1][1][0] == next(f.id for f in target.fonts if f.name == 'Arimo')


def test_local_patch_seed_styles_only_its_content(target: models.Target) -> None:
    patches = [
        display.DisplayPatch(values={'patch_list.name': 'wind', 'display_name': n})
        for n in ('Flute', 'Oboe')
    ]
    plain = models.Setup()
    local = models.Setup(patch_lists={'wind': {'patches': [1], 'seed': 9}})
    _, default_refs, default_block = display.compile_display(plain, patches, target)
    _, local_refs, local_block = display.compile_display(local, patches, target)
    assert (
        lines(local_block, local_refs[0][0])[0]
        != lines(default_block, default_refs[0][0])[0]
    )

    patches[0] = patches[0].model_copy(update={'autostyle': ('Flute', 42)})
    _, refs, block = display.compile_display(local, patches, target)
    seeded = lines(block, refs[0][0])
    inherited = lines(local_block, local_refs[0][0])
    assert seeded[0] == inherited[0]
    assert (seeded[1][1][0], seeded[1][1][4]) != (
        inherited[1][1][0],
        inherited[1][1][4],
    )
    assert lines(block, refs[1][0]) == lines(local_block, local_refs[1][0])


FIXTURES = Path(__file__).resolve().parents[1] / 'firmware/test'
