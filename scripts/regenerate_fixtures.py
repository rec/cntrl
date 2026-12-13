"""Regenerate the shared Python/C++ setup fixtures from the repository root.

Run with uv run --no-sync scripts/regenerate_fixtures.py.
"""

import sys
from pathlib import Path

import tyro
from pydantic import BaseModel

from cntrl.browser import compiler, compiler_inputs, models, setup_bundle, songs


class RegenerateFixtures(BaseModel, frozen=True):
    """Rebuild the shared setup, bundle and song wire fixtures."""


def compile_switches(assignments: dict[str, object], capacity: int = 5) -> bytes:
    show = compiler_inputs.read_document(ROOT / 'show.json')
    assert isinstance(show, dict)
    patch_lists = show['patch_lists']
    assert isinstance(patch_lists, dict)
    show['patches'] = {p['name']: p for v in patch_lists.values() for p in v}
    show['switches'] = assignments
    target = models.Target.model_validate(
        compiler_inputs.read_document(ROOT / 'target.json')
    ).model_copy(update={'max_switches': capacity})
    return compiler.compile_show(
        show, compiler_inputs.read_document(ROOT / 'definitions.json'), [], target
    )


def assignment() -> dict[str, object]:
    return {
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
            'type': 'control-change',
            'output': 'din',
            'channel': 1,
            'controller': 64,
            'value': 0,
        },
    }


def fixture_assignments() -> dict[str, object]:
    return {
        'sustain': assignment(),
        'solo': {
            'button': 'B',
            'mode': 'cycle',
            'steps': [
                {'output': 'din', 'channel': 1, 'controller': 7, 'value': v}
                for v in (110, 85)
            ],
        },
        'alternate': {
            'button': 'C',
            'mode': 'momentary',
            'on': {'patch': 'Strings'},
            'off': {'patch': 'Pad'},
        },
    }


def regenerate_fixtures() -> None:
    target = models.Target.model_validate(
        compiler_inputs.read_document(ROOT / 'target.json')
    )
    definitions = compiler_inputs.read_document(ROOT / 'definitions.json')
    fixtures = {
        n: compiler.compile_show(
            compiler_inputs.read_document(ROOT / f'{n}.{s}'), definitions, [], target
        )
        for n, s in [
            ('show', 'json'),
            ('display', 'toml'),
            ('pages', 'toml'),
            ('counters', 'toml'),
            ('looper', 'toml'),
        ]
    }
    fixtures['actions'] = compile_switches(fixture_assignments())
    sources = {n: {'brightness': 100 + i} for i, n in enumerate(('a', 'b', 'c'))}
    setups = {
        n: compiler.compile_show(s, {}, [], target, documents=sources)
        for n, s in sources.items()
    }
    fixtures['bundle'] = setup_bundle.build(setups, sources, target.memory).pack()
    fixtures['songs'] = songs.encode(
        songs.Library(
            songs=[
                songs.Song(
                    name='Fixture',
                    patches=[
                        {'type': 'delay', 'duration': '1 ms'},
                        {'type': 'delay', 'duration': '2 ms'},
                    ],
                )
            ],
            setlists=[songs.Setlist(name='Show', songs=['Fixture', 'Fixture'])],
        ),
        target,
    )
    for name, data in fixtures.items():
        path = ROOT / f'{name}.golden'
        path.write_text(data.hex() + '\n')
        print(f'{path}: {len(data)} bytes')


def main() -> None:
    tyro.cli(RegenerateFixtures, prog='regenerate_fixtures.py')
    try:
        regenerate_fixtures()
    except (OSError, ValueError) as error:
        sys.exit(str(error))


ROOT = Path(__file__).resolve().parents[1] / 'firmware/test'


if __name__ == '__main__':
    main()
