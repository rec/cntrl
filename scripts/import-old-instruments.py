"""Import the legacy VL70/Patchman tables and tag assignments.

Run from the repository root with uv run scripts/import-old-instruments.py.
Inputs are deliberately fixed; an optional positional argument selects output.

Preset 1/2 bank addressing: VL70-m MIDI Data Format, page 26:
https://data.yamaha.com/files/download/other_assets/7/314687/VL70mG2.pdf
The Patchman TURBO replaces those same two preset banks:
https://www.patchmanmusic.com/turbovl.html
"""

from pathlib import Path
from typing import Annotated

import tomlkit
import tyro
from pydantic import BaseModel, TypeAdapter

from cntrl.browser import models


class ImportOldInstruments(BaseModel, frozen=True):
    output: Annotated[Path, tyro.conf.Positional] = (
        Path(__file__).resolve().parents[1] / 'instruments'
    )


def convert_instruments(
    instruments: dict[str, dict[str, dict[str, list[str]]]],
    tags: dict[str, list[str]],
) -> dict[str, list[models.TablePatch]]:
    memberships: dict[tuple[str, str, int], list[str]] = {}
    for tag, references in tags.items():
        for reference in references:
            instrument, bank, program, _ = reference.split(':', 3)
            # The address, not the duplicated display name, identifies the patch.
            instruments[instrument][bank][f'{int(program):03}']
            assigned = memberships.setdefault((instrument, bank, int(program)), [])
            if tag not in assigned:
                assigned.append(tag)
    tables: dict[str, list[models.TablePatch]] = {}
    for instrument, banks in instruments.items():
        name = INSTRUMENT_IDS[instrument]
        entries: list[models.TablePatch] = []
        for bank, patches in banks.items():
            for program, values in patches.items():
                entries.append(
                    models.TablePatch(
                        instrument=name,
                        program=int(program),
                        bank=BANK_IDS[bank],
                        name=values[0],
                        range=values[1] if len(values) > 1 else None,
                        description=values[2] if len(values) > 2 else None,
                        tags=memberships.get((instrument, bank, int(program)), []),
                    )
                )
        tables[name] = entries
    return tables


def import_instruments(output: Path) -> None:
    instruments = TypeAdapter(dict[str, dict[str, dict[str, list[str]]]]).validate_json(
        INSTRUMENTS_PATH.read_bytes()
    )
    tags = TypeAdapter(dict[str, list[str]]).validate_json(TAGS_PATH.read_bytes())
    tables = convert_instruments(instruments, tags)
    definitions = models.Definitions(
        profiles=[
            models.InstrumentProfile(
                instrument=i,
                name='default',
                banks={
                    0: models.Bank(msb=33, lsb=0),
                    1: models.Bank(msb=33, lsb=1),
                },
            )
            for i in tables
        ]
    )
    documents: dict[str, dict[str, object]] = {
        'definitions.toml': definitions.model_dump(mode='json', exclude_none=True),
    }
    tag_instruments: dict[str, object] = {}
    for instrument, entries in tables.items():
        banks: dict[str, list[object]] = {}
        tags: dict[str, list[str]] = {}
        for entry in entries:
            assert entry.bank is not None
            for tag in entry.tags:
                assert entry.name is not None
                names = tags.setdefault(tag, [])
                if entry.name not in names:
                    names.append(entry.name)
            programs = banks.setdefault(str(entry.bank), [])
            while len(programs) < entry.program:
                programs.append(tomlkit.inline_table())
            metadata = entry.model_dump(
                exclude={'instrument', 'profile', 'bank', 'program', 'tags'},
                exclude_none=True,
                exclude_defaults=True,
            )
            if list(metadata) == ['name']:
                programs[entry.program - 1] = metadata['name']
            else:
                value = tomlkit.inline_table()
                value.update(metadata)
                programs[entry.program - 1] = value
        documents[f'{instrument}.toml'] = {
            'instruments': {instrument: {'programs': banks}}
        }
        if tags:
            tag_instruments[instrument] = {'tags': tags}
    documents['tags.toml'] = {'instruments': tag_instruments}
    output.mkdir(parents=True, exist_ok=True)
    for name, document in documents.items():
        path = output / name
        path.write_text(tomlkit.dumps(document))
        print(path)


INSTRUMENTS_PATH = Path('/Users/tom/code/midi/vl70/all-vl70.json')
TAGS_PATH = Path('/Users/tom/code/midi/vl70/categories.json')
INSTRUMENT_IDS = {'stock': 'vl70m', 'patchman': 'patchman'}
BANK_IDS = {'A': 0, 'B': 1}


if __name__ == '__main__':
    import_instruments(
        tyro.cli(ImportOldInstruments, prog='import-old-instruments.py').output
    )
