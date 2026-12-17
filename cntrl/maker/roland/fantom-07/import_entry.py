"""Import a local Roland FANTOM-06/07/08 Sound List into a CNTRL project."""

import re
import subprocess
import sys
from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from typing import Annotated

import tomlkit
import tyro
from pydantic import BaseModel, Field
from tomlkit.items import Array, InlineTable, Table


class ImportSoundList(BaseModel, frozen=True):
    """Make named program tables and patch lists from Roland's Sound List PDF."""

    pdf: Annotated[Path, tyro.conf.Positional]
    output: Path
    midi_output: str = 'din'
    scene_channel: Annotated[int, Field(ge=1, le=16)] = 16
    tone_channel: Annotated[int, Field(ge=1, le=16)] = 1
    scene_lists: list[str] = Field(default_factory=list)
    tone_lists: list[str] = Field(default_factory=list)


class Program(BaseModel, frozen=True):
    msb: Annotated[int, Field(ge=0, le=127)]
    lsb: Annotated[int, Field(ge=0, le=127)]
    number: Annotated[int, Field(ge=1, le=128)]
    name: str
    tags: list[str] = Field(default_factory=list)


def read_sound_list(text: str) -> tuple[list[Program], list[Program]]:
    scenes: list[Program] = []
    tones: list[Program] = []
    in_tones = False
    for page in text.split('\f'):
        if 'Preset Drum Inst List' in page:
            break
        if 'Preset Tone List' in page:
            in_tones = True
        if in_tones:
            for line in page.splitlines():
                if match := TONE_ROW.fullmatch(line.strip()):
                    name, msb, lsb, number, category = match.groups()
                    tones.append(
                        Program(
                            msb=int(msb),
                            lsb=int(lsb),
                            number=int(number),
                            name=name,
                            tags=[category] if category else [],
                        )
                    )
        else:
            scenes.extend(scene_rows(page))
    if not scenes or not tones:
        raise ValueError('Expected Scene List and Preset Tone List in the Roland PDF.')
    return scenes, tones


def scene_rows(page: str) -> list[Program]:
    records: list[tuple[re.Match[str], list[str]]] = []
    for line in map(str.strip, page.splitlines()):
        if line.startswith(('©', 'Copyright')):
            break
        if match := SCENE_ROW.fullmatch(line):
            records.append((match, [match[5]] if match[5] else []))
        elif records and line and not line.startswith(('FANTOM-', 'No.')):
            records[-1][1].append(line)
    result = []
    for match, memo in records:
        slot, name, bank, number, _ = match.groups()
        if ord(slot[0]) - ord('A') != int(bank) or int(slot[1:]) != int(number):
            raise ValueError(f'Scene address does not match slot {slot}.')
        tags = dict.fromkeys(
            tag
            for tag in map(str.strip, ' '.join(memo).split(';'))
            if tag and not DEMO_SONG_TAG.fullmatch(tag)
        )
        result.append(
            Program(
                msb=85, lsb=int(bank), number=int(number), name=name, tags=list(tags)
            )
        )
    return result


def catalogue(
    programs: list[Program], *, scenes: bool = False
) -> tuple[dict[str, list[dict[str, object]]], dict[str, dict[str, int]]]:
    banks: dict[str, dict[str, int]] = {}
    rows: dict[str, list[dict[str, object]]] = {}
    for program in programs:
        key = str(program.lsb if scenes else tone_bank(program))
        banks[key] = {'msb': program.msb, 'lsb': program.lsb}
        bank = rows.setdefault(key, [{} for _ in range(128)])
        index = program.number - 1
        entry: dict[str, object] = {'name': program.name, 'tags': program.tags}
        if bank[index] and bank[index] != entry:
            raise ValueError(
                f'Conflicting rows for bank {program.msb}/{program.lsb}, '
                f'program {program.number}.'
            )
        bank[index] = entry
    if scenes:
        for lsb, letter in enumerate('ABCD'):
            key = str(lsb)
            banks.setdefault(key, {'msb': 85, 'lsb': lsb})
            bank = rows.setdefault(key, [{} for _ in range(128)])
            for index, entry in enumerate(bank):
                if not entry:
                    bank[index] = {'name': f'{letter}{index + 1:03}'}
    return rows, banks


def inline_table(values: Mapping[str, object]) -> InlineTable:
    table = tomlkit.inline_table()
    table.update(values)
    return table


def program_tables(
    banks: dict[str, list[dict[str, object]]], *, tones: bool = False
) -> dict[str, dict[str, Array]]:
    programs_by_bank: dict[str, Array] = {}
    positions: Counter[str] = Counter()
    tagged: dict[str, dict[str, list[dict[str, int]]]] = {}
    for bank, programs in banks.items():
        names = tomlkit.array().multiline(True)
        for number, program in enumerate(programs, 1):
            if not isinstance(name := program.get('name'), str):
                names.append(inline_table({}))
                continue
            names.append(name)
            positions[name] += 1
            if isinstance(tags := program.get('tags'), list):
                for label in tags:
                    tag = tone_tag(label) if tones else label
                    tagged.setdefault(tag, {}).setdefault(name, []).append(
                        {'bank': int(bank), 'program': number}
                    )
        programs_by_bank[bank] = names

    groups: dict[str, Array] = {}
    for tag, members in tagged.items():
        names = tomlkit.array().multiline(True)
        for name, slots in members.items():
            names.append(
                name
                if len(slots) == positions[name]
                else inline_table(
                    {'name': name, 'slots': [inline_table(s) for s in slots]}
                )
            )
        groups[tag] = names
    return {'programs': programs_by_bank, 'tags': groups}


def tone_bank(program: Program) -> int:
    return 128 * program.msb + program.lsb


def tone_tag(category: str) -> str:
    return TONE_CATEGORY_NUMBER.sub('', category)


def patch_lists(programs: list[Program], instrument: str) -> dict[str, InlineTable]:
    return {
        tag: inline_table({'instrument': instrument, 'tag': tag})
        for program in programs
        for tag in program.tags
    }


def tone_patch_lists(programs: list[Program]) -> dict[str, InlineTable | Table]:
    labels = dict.fromkeys(t for p in programs for t in p.tags)
    counts = Counter(tone_tag(label) for label in labels)
    lists: dict[str, InlineTable | Table] = {}
    for label in labels:
        tag = tone_tag(label)
        if counts[tag] == 1:
            lists[label] = inline_table({'instrument': TONE_ALIAS, 'tag': tag})
        else:
            patches = tomlkit.array().multiline(True)
            for program in programs:
                if label in program.tags:
                    patches.append(
                        inline_table(
                            {'bank': tone_bank(program), 'program': program.number}
                        )
                    )
            patch_list = tomlkit.table()
            patch_list.update({'instrument': TONE_ALIAS, 'patches': patches})
            lists[label] = patch_list
    return lists


def run(options: ImportSoundList) -> None:
    if options.output.exists():
        raise ValueError(f'{options.output} already exists. Choose a new folder.')
    if options.scene_channel == options.tone_channel:
        raise ValueError('Use different MIDI channels for Scenes and Tones.')
    try:
        data = subprocess.check_output(
            ['pdftotext', '-raw', '-enc', 'UTF-8', str(options.pdf.resolve()), '-']
        ).decode()
    except FileNotFoundError as error:
        raise ValueError(
            'Install pdftotext to read the Roland Sound List PDF.'
        ) from error
    except subprocess.CalledProcessError as error:
        raise ValueError(
            f'Could not read the Roland Sound List PDF {options.pdf}.'
        ) from error
    scenes, tones = read_sound_list(data)
    write_catalogues(options, scenes, tones)


def write_catalogues(
    options: ImportSoundList, scenes: list[Program], tones: list[Program]
) -> None:
    scene_programs, scene_banks = catalogue(scenes, scenes=True)
    tone_programs, tone_banks = catalogue(tones)
    definition = tomlkit.parse(Path(__file__).with_name('controllers.toml').read_text())
    controllers = definition.unwrap()['instruments']['fantom07']['controllers']
    all_scenes = patch_lists(scenes, SCENE_ALIAS)
    all_tones = tone_patch_lists(tones)
    selected: dict[str, InlineTable | Table] = {}
    for names, available in (
        (options.scene_lists, all_scenes),
        (options.tone_lists, all_tones),
    ):
        for name in names:
            if name not in available:
                raise ValueError(f'Unknown patch list {name!r}.')
            if name in selected and selected[name] != available[name]:
                raise ValueError(f'Two patch lists are named {name!r}. Select one.')
            selected[name] = available[name]
    instrument_file = {
        'instruments': {
            SCENE_ALIAS: {
                'instrument': 'fantom-0',
                'profile': 'scenes',
                **program_tables(scene_programs),
            },
            TONE_ALIAS: {
                'instrument': 'fantom-0',
                'profile': 'tones',
                'controllers': controllers,
                **program_tables(tone_programs, tones=True),
            },
        },
        'definitions': {
            'profiles': [
                {
                    'instrument': 'fantom-0',
                    'name': name,
                    'banks': {k: inline_table(v) for k, v in banks.items()},
                }
                for name, banks in (('scenes', scene_banks), ('tones', tone_banks))
            ]
        },
    }
    instruments = instrument_file['instruments']
    performance = instrument_file | {
        'instruments': {
            alias: instruments[alias]
            | {
                'output': options.midi_output,
                'channel': channel,
                **program_tables(
                    selected_programs(programs, names), tones=alias == TONE_ALIAS
                ),
            }
            for alias, channel, programs, names in (
                (
                    SCENE_ALIAS,
                    options.scene_channel,
                    scene_programs,
                    options.scene_lists,
                ),
                (TONE_ALIAS, options.tone_channel, tone_programs, options.tone_lists),
            )
        },
        'patch_lists': selected,
    }
    files = {
        'instruments.toml': tomlkit.dumps(instrument_file),
        'scene-lists.toml': tomlkit.dumps({'patch_lists': all_scenes}),
        'tone-lists.toml': tomlkit.dumps({'patch_lists': all_tones}),
        'setup.toml': tomlkit.dumps(performance),
    }
    options.output.mkdir(parents=True)
    for name, content in files.items():
        with (options.output / name).open('x', encoding='utf-8') as file:
            file.write(content)
    print(f'{len(scenes)} named Scenes, {len(tones)} factory Tones in {options.output}')
    print(f'{len(all_scenes)} Scene patch lists, {len(all_tones)} Tone patch lists')


def selected_programs(
    banks: dict[str, list[dict[str, object]]], names: list[str]
) -> dict[str, list[dict[str, object]]]:
    result: dict[str, list[dict[str, object]]] = {}
    for bank, programs in banks.items():
        rows = [
            p
            if isinstance(tags := p.get('tags'), list) and any(t in names for t in tags)
            else {}
            for p in programs
        ]
        if any(rows):
            last = max(i for i, row in enumerate(rows) if row)
            result[bank] = rows[: last + 1]
    return result


SCENE_ALIAS = 'fantom07-scenes'
TONE_ALIAS = 'fantom07'
TONE_CATEGORY_NUMBER = re.compile(r'^\d+:\s*')
DEMO_SONG_TAG = re.compile(
    r'Demo Song \(c\) 2021 Roland Corporation \d+ Parts?(?: \+ Audio Sample)?'
)
SCENE_ROW = re.compile(r'([A-D][0-9]{3})\s+(.+?)\s+85\s+([0-3])\s+(\d+)(?:\s+(.+))?')
TONE_ROW = re.compile(
    r'[A-Z][A-Z0-9-]*\s+\d+\s+(.+?)\s+(87|89|91|93|97|101|105)\s+(\d+)'
    r'\s+(\d+)(?:\s+(.+))?'
)


if __name__ == '__main__':
    try:
        run(tyro.cli(ImportSoundList))
    except (OSError, ValueError) as error:
        sys.exit(str(error))
