"""Read setup sources and merge instrument program lists for compilation."""

import json
import ntpath
import posixpath
from collections.abc import Mapping
from hashlib import sha256
from pathlib import Path
from typing import Annotated, cast

import tomlkit
from pydantic import Field, TypeAdapter, ValidationError

from .. import source_files
from . import models
from .compiler_errors import validation_errors

BANK_MAP = TypeAdapter(dict[Annotated[int, Field(ge=0)], models.Bank])


class DocumentSourceError(ValueError):
    """A source document has invalid program file references or a wrong format."""


def read_document(
    path: Path,
    *,
    _ancestors: tuple[Path, ...] = (),
    snapshots: dict[Path, bytes] | None = None,
    overrides: dict[Path, bytes] | None = None,
    defer_references: bool = False,
    relocations: dict[Path, Path] | None = None,
) -> object:
    resolved = path.resolve()
    if relocations is not None:
        resolved = relocations.get(path, relocations.get(resolved, resolved))
    origin = next(
        (k for k, v in (relocations or {}).items() if v.resolve() == resolved),
        path,
    )
    if resolved in _ancestors:
        raise DocumentSourceError(f'{path}: program file reference cycle')
    content = (
        overrides[resolved]
        if overrides is not None and resolved in overrides
        else source_files.read(resolved, snapshots)
    )
    if snapshots is not None:
        snapshots[resolved] = content
    source = content.decode()
    if resolved.suffix == '.json':
        document = json.loads(source)
    elif resolved.suffix == '.toml':
        document = tomlkit.parse(source).unwrap()
    else:
        raise DocumentSourceError(f'{path}: expected .toml or .json')
    if isinstance(document, dict) and isinstance(
        patches := document.get('patches'), list
    ):
        for p in patches:
            if isinstance(p, dict):
                p.setdefault('instrument', Path(ntpath.basename(str(origin))).stem)
    if not defer_references and isinstance(document, dict):
        normalize_references(document, path, relocations=relocations)
        expand_program_files(
            document,
            path,
            snapshots=snapshots,
            overrides=overrides,
            ancestors=_ancestors + (resolved,),
            relocations=relocations,
        )
    return document


def normalize_references(
    document: dict[str, object],
    path: Path,
    *,
    relocations: dict[Path, Path] | None = None,
    origins: dict[tuple[str | int, ...], Path] | None = None,
) -> None:
    def reference(value: str, context: tuple[str | int, ...]) -> str:
        while origins is not None and context not in origins and context:
            context = context[:-1]
        source = (origins or {}).get(context, path)
        origin = next(
            (
                k
                for k, v in (relocations or {}).items()
                if v.resolve() == source.resolve()
            ),
            source,
        )
        return str(source_reference(origin, value, relocations))

    def artwork(node: object, context: tuple[str | int, ...]) -> None:
        if isinstance(node, dict):
            fields = cast(dict[str, object], node)
            if (
                isinstance(image := fields.get('image'), str)
                and image
                and (
                    context[-1:] in (('style',), ('status_style',), ('contact_style',))
                    or context[-2:-1] in (('line_styles',), ('tag_styles',))
                )
            ):
                fields['image'] = reference(image, (*context, 'image'))
            for name, value in fields.items():
                artwork(value, (*context, name))
        elif isinstance(node, list):
            for i, value in enumerate(node):
                artwork(value, (*context, i))

    artwork(document, ())
    for field in ('fonts', 'font_sources'):
        if isinstance(fonts := document.get(field), dict):
            for n, f in fonts.items():
                if isinstance(f, str):
                    fonts[n] = reference(f, (field, n))
    for field in ('splash_movie', 'idle_movie'):
        if field in document:
            movies = models.parse_movies(document[field])
            if isinstance(movies, list) and all(
                isinstance(m, str) and m for m in movies
            ):
                document[field] = [
                    reference(m, (field, i)) for i, m in enumerate(movies)
                ]
    if isinstance(instruments := document.get('instruments'), dict):
        for n, instrument in instruments.items():
            if not isinstance(instrument, dict):
                continue
            references = instrument.get('program_files')
            if isinstance(references, list) and all(
                isinstance(r, str) for r in references
            ):
                instrument['program_files'] = [
                    reference(r, ('instruments', n, 'program_files', i))
                    for i, r in enumerate(references)
                ]


def expand_program_files(
    document: dict[str, object],
    path: Path,
    *,
    snapshots: dict[Path, bytes] | None = None,
    overrides: dict[Path, bytes] | None = None,
    ancestors: tuple[Path, ...] = (),
    relocations: dict[Path, Path] | None = None,
) -> None:
    if isinstance(instruments := document.get('instruments'), dict):
        for alias, instrument in instruments.items():
            if not isinstance(instrument, dict) or 'program_files' not in instrument:
                continue
            if {'programs', 'banks', 'bank_select'} & instrument.keys():
                raise DocumentSourceError(
                    f'instruments.{alias}: program_files cannot be combined with '
                    'programs or banks'
                )
            instrument['programs'] = _shared_programs(
                instrument.pop('program_files'),
                path,
                ancestors or (path.resolve(),),
                snapshots,
                overrides,
                relocations,
            )


def source_reference(
    origin: Path, reference: str, relocations: dict[Path, Path] | None = None
) -> Path:
    """Resolve source-relative paths, including recovered foreign-platform rigs."""
    if not relocations or origin not in relocations:
        return (origin.parent / reference).resolve()
    if Path(reference) in relocations.values():
        return Path(reference)
    original = str(origin)
    if ntpath.splitdrive(original)[0] or '\\' in original:
        key = Path(ntpath.normpath(ntpath.join(ntpath.dirname(original), reference)))
        folded = ntpath.normcase(str(key))
        for source, target in relocations.items():
            if ntpath.normcase(str(source)) == folded:
                return target
    else:
        key = Path(
            posixpath.normpath(posixpath.join(posixpath.dirname(original), reference))
        )
    if key not in relocations:
        actual = relocations[origin]
        return (
            actual.parent
            / '.cntrl-unavailable-source'
            / sha256(str(key).encode()).hexdigest()
            / (ntpath.basename(reference) or 'source')
        )
    return relocations[key]


def join_tables(
    tables: list[object],
    errors: list[str],
    *,
    profiles: dict[tuple[str, str], models.InstrumentProfile] | None = None,
) -> list[models.TablePatch]:
    """Merge program entries and add instrument bank mappings to profiles."""
    entries: dict[tuple[str, str, int, int | None], models.TablePatch] = {}
    for index, table in enumerate(tables):
        if not isinstance(table, dict) or not (
            isinstance(table.get('patches'), list)
            or isinstance(table.get('instruments'), dict)
        ):
            errors.append(f'table[{index + 1}]: expected a patches list')
            continue
        rows = table.get('patches', [])
        rows = rows if isinstance(rows, list) else []
        rows = rows + _program_rows(table, errors, profiles)
        for row, raw in enumerate(rows):
            context = f'table[{index + 1}].patches[{row + 1}]'
            try:
                entry = models.TablePatch.model_validate(raw)
            except ValidationError as error:
                errors.extend(validation_errors(context, error))
                continue
            key = (entry.instrument, entry.profile, entry.program, entry.bank)
            if (previous := entries.get(key)) is None:
                entries[key] = entry
                continue
            merged = previous.model_dump()
            merged['tags'] = list(dict.fromkeys(previous.tags + entry.tags))
            for field in (
                'name',
                'display_name',
                'names',
                'range',
                'description',
                'style',
            ):
                old, new = getattr(previous, field), getattr(entry, field)
                if old is None or old == {}:
                    merged[field] = new
                elif new is not None and new != {} and old != new:
                    errors.append(f'{context}: conflicting {field} for {key}')
            entries[key] = models.TablePatch.model_validate(merged)
    for table in tables:
        if not isinstance(table, dict):
            continue
        instruments = table.get('instruments', {})
        if not isinstance(instruments, dict):
            continue
        for alias, instrument in instruments.items():
            if not isinstance(instrument, dict) or 'tags' not in instrument:
                continue
            context = f'instruments.{alias}.tags'
            tags = instrument['tags']
            if not isinstance(tags, dict):
                errors.append(
                    f'{context}: expected tag names mapped to program-name lists'
                )
                continue
            identity = instrument.get('instrument', alias)
            candidates = [
                k
                for k in entries
                if k[:2] == (identity, instrument.get('profile', 'default'))
            ]
            shared = [k for k, v in entries.items() if identity in v.names]
            by_name: dict[str, list[tuple[str, str, int, int | None]]] = {}
            for key in candidates:
                if (name := entries[key].name) is not None:
                    by_name.setdefault(name, []).append(key)
            for key in shared:
                by_name.setdefault(entries[key].names[identity], []).append(key)
            for tag, names in tags.items():
                if not isinstance(tag, str) or not isinstance(names, list):
                    errors.append(f'{context}.{tag}: expected a list of program names')
                    continue
                for position, item in enumerate(names, 1):
                    if isinstance(item, str):
                        matches = by_name.get(item, [])
                        if not matches and candidates:
                            errors.append(
                                f'{context}.{tag}: unknown program name {item!r}'
                            )
                    else:
                        try:
                            reference = models.ProgramTagReference.model_validate(item)
                        except ValidationError as error:
                            errors.extend(
                                validation_errors(f'{context}.{tag}[{position}]', error)
                            )
                            continue
                        keys = by_name.get(reference.name, [])
                        matches = []
                        for slot in reference.slots:
                            at_slot = [
                                k for k in keys if k[2:] == (slot.program, slot.bank)
                            ]
                            if not at_slot and candidates:
                                errors.append(
                                    f'{context}.{tag}: unknown program '
                                    f'{reference.name!r} '
                                    f'at bank {slot.bank}, program {slot.program}'
                                )
                            matches.extend(at_slot)
                    for key in dict.fromkeys(matches):
                        entry = entries[key]
                        entries[key] = entry.model_copy(
                            update={'tags': list(dict.fromkeys(entry.tags + [tag]))}
                        )
    return list(entries.values())


def instrument_from_source(alias: str, raw: object) -> models.Instrument:
    if isinstance(raw, dict):
        raw = {
            k: v
            for k, v in raw.items()
            if k
            not in (
                'programs',
                'tags',
                'banks',
                'bank_select',
                'bank_map',
                'bank_encoding',
            )
        }
        raw.setdefault('instrument', alias)
    return models.Instrument.model_validate(raw)


def resolve_controller[T: (models.ControlChange, models.ExpressionAssignment)](
    action: T, instruments: Mapping[str, object], path: str
) -> T:
    alias = action.instrument
    if alias is None and isinstance(action.controller, str) and len(instruments) == 1:
        alias = next(iter(instruments))
    if alias is None:
        if isinstance(action.controller, str):
            raise DocumentSourceError(
                f'{path}: named controller requires an instrument'
            )
        return action
    if alias not in instruments:
        raise DocumentSourceError(f'{path}: unknown instrument {alias!r}')
    instrument = instrument_from_source(alias, instruments[alias])
    controller = action.controller
    if isinstance(controller, str):
        if controller not in instrument.controllers:
            raise DocumentSourceError(
                f'{path}: unknown controller {controller!r} on {alias!r}'
            )
        controller = instrument.controllers[controller]
    return type(action).model_validate(
        action.model_dump(exclude_unset=True)
        | {
            'controller': controller,
            'output': action.output if action.output is not None else instrument.output,
            'channel': (
                action.channel if action.channel is not None else instrument.channel
            ),
        }
    )


def _program_rows(
    table: dict[str, object],
    errors: list[str],
    profiles: dict[tuple[str, str], models.InstrumentProfile] | None,
) -> list[object]:
    rows: list[object] = []
    instruments = table.get('instruments', {})
    if not isinstance(instruments, dict):
        return rows
    for alias, instrument in instruments.items():
        if not isinstance(instrument, dict):
            continue
        context = f'instruments.{alias}'
        identity = instrument.get('instrument', alias)
        profile = instrument.get('profile', 'default')
        key = (
            (identity, profile)
            if isinstance(identity, str) and isinstance(profile, str)
            else None
        )
        programs = instrument.get('programs')
        packed = 'bank_encoding' in instrument
        if packed:
            if instrument['bank_encoding'] != 'msb-lsb':
                errors.append(f"{context}.bank_encoding: expected 'msb-lsb'")
                continue
            if not isinstance(programs, dict) or (
                {'banks', 'bank_select', 'bank_map'} & instrument.keys()
            ):
                errors.append(
                    f'{context}.bank_encoding: requires a keyed programs table '
                    'without banks, bank_select, or bank_map'
                )
                continue
        if 'bank_map' in instrument:
            try:
                mappings = BANK_MAP.validate_python(instrument['bank_map'])
            except ValidationError as error:
                errors.extend(validation_errors(f'{context}.bank_map', error))
            else:
                if profiles is not None and key is not None:
                    _merge_bank_map(
                        profiles, key, mappings, f'{context}.bank_map', errors
                    )
        if 'banks' in instrument or 'bank_select' in instrument:
            try:
                ordered, controller = _ordered_banks(instrument, context)
            except DocumentSourceError as error:
                errors.append(str(error))
                continue
            field = 'banks'
            banks = {str(i): p for i, p in enumerate(ordered)}
            if profiles is not None and key is not None:
                mappings = {
                    i: models.Bank(msb=i) if controller == 0 else models.Bank(lsb=i)
                    for i, p in enumerate(ordered)
                    if p
                }
                _merge_bank_map(profiles, key, mappings, f'{context}.banks', errors)
        elif isinstance(programs, list):
            field = 'programs'
            banks = {None: programs}
        elif isinstance(programs, dict):
            field = 'programs'
            banks = programs
        elif 'programs' not in instrument:
            continue
        else:
            errors.append(f'{context}.programs: expected an array or bank table')
            continue
        packed_banks: dict[int, models.Bank] = {}
        for bank, values in banks.items():
            bank_id = None
            context = f'instruments.{alias}.{field}'
            if bank is not None:
                context += f'.{bank}'
                if (
                    not isinstance(bank, str)
                    or not bank.isascii()
                    or not bank.isdecimal()
                ):
                    errors.append(f'{context}: bank key must be a nonnegative integer')
                    continue
                bank_id = int(bank)
                if packed and bank_id >= 128 * 128:
                    errors.append(f'{context}: packed bank must be in 0–16383')
                    continue
            if not isinstance(values, list) or len(values) > 128:
                errors.append(f'{context}: expected an array of at most 128 programs')
                continue
            if packed and bank_id is not None:
                msb, lsb = divmod(bank_id, 128)
                packed_banks[bank_id] = models.Bank(msb=msb, lsb=lsb)
            for number, value in enumerate(values, 1):
                if value == {}:
                    continue
                if isinstance(value, str):
                    value = {'name': value}
                if not isinstance(value, dict):
                    errors.append(
                        f'{context}[{number}]: expected a name or metadata table'
                    )
                    continue
                address = {
                    'instrument': identity,
                    'profile': profile,
                    'program': number,
                    'bank': bank_id,
                }
                if any(k in value for k in address):
                    errors.append(
                        f'{context}[{number}]: program address comes from its position'
                    )
                    continue
                rows.append(value | address)
        if packed_banks and profiles is not None and key is not None:
            _merge_bank_map(
                profiles, key, packed_banks, f'instruments.{alias}.programs', errors
            )
    return rows


def _merge_bank_map(
    profiles: dict[tuple[str, str], models.InstrumentProfile],
    key: tuple[str, str],
    bank_map: dict[int, models.Bank],
    context: str,
    errors: list[str],
) -> None:
    previous = profiles.get(key) or models.InstrumentProfile(
        instrument=key[0], name=key[1]
    )
    mappings = dict(previous.banks)
    for bank, mapping in bank_map.items():
        if bank in mappings and mappings[bank] != mapping:
            errors.append(f'{context}.{bank}: conflicting mapping for {key}')
        else:
            mappings[bank] = mapping
    profiles[key] = previous.model_copy(update={'banks': mappings})


def _ordered_banks(
    instrument: dict[str, object], context: str
) -> tuple[list[object], int]:
    if 'programs' in instrument:
        raise DocumentSourceError(f'{context}: specify either banks or programs')
    banks = instrument.get('banks')
    if not isinstance(banks, list) or len(banks) > 128:
        raise DocumentSourceError(
            f'{context}.banks: expected an array of up to 128 banks'
        )
    controller = instrument.get('bank_select')
    if type(controller) is not int or controller not in (0, 32):
        raise DocumentSourceError(f'{context}.bank_select: expected CC 0 or CC 32')
    return banks, controller


def _shared_programs(
    references: object,
    source: Path,
    ancestors: tuple[Path, ...],
    snapshots: dict[Path, bytes] | None = None,
    overrides: dict[Path, bytes] | None = None,
    relocations: dict[Path, Path] | None = None,
) -> list[object]:
    if (
        not isinstance(references, list)
        or not references
        or any(not isinstance(p, str) for p in references)
    ):
        raise DocumentSourceError(
            f'{source}: program_files must be a nonempty list of file paths'
        )
    programs_by_instrument: dict[str, list[object]] = {}
    for reference in references:
        path = source.parent / reference
        document = read_document(
            path,
            _ancestors=ancestors,
            snapshots=snapshots,
            overrides=overrides,
            relocations=relocations,
        )
        if (
            not isinstance(document, dict)
            or not isinstance(instruments := document.get('instruments'), dict)
            or len(instruments) != 1
        ):
            raise DocumentSourceError(
                f'{path}: a shared program file must describe exactly one instrument'
            )
        alias, instrument = next(iter(instruments.items()))
        if not isinstance(instrument, dict):
            raise DocumentSourceError(f'{path}: invalid instrument program file')
        identity = instrument.get('instrument', alias)
        if not isinstance(identity, str) or identity in programs_by_instrument:
            raise DocumentSourceError(
                f'{path}: program file instrument names must be distinct'
            )
        programs = instrument.get('programs')
        if 'banks' in instrument or 'bank_select' in instrument:
            banks, _ = _ordered_banks(instrument, f'{path}: instruments.{alias}')
            populated = [b for b in banks if b != []]
            if len(populated) == 1:
                programs = populated[0]
        if isinstance(programs, dict) and len(programs) == 1:
            programs = next(iter(programs.values()))
        if not isinstance(programs, list) or not 1 <= len(programs) <= 128:
            raise DocumentSourceError(
                f'{path}: select a single nonempty bank of at most 128 programs'
            )
        programs_by_instrument[identity] = programs
    counts = {len(v) for v in programs_by_instrument.values()}
    if len(counts) != 1:
        raise DocumentSourceError(
            f'{source}: shared program files must have the same program count'
        )
    combined: list[object] = []
    for number in range(next(iter(counts))):
        names: dict[str, str] = {}
        for identity, programs in programs_by_instrument.items():
            entry = programs[number]
            name = entry.get('name') if isinstance(entry, dict) else entry
            if not isinstance(name, str) or not name:
                raise DocumentSourceError(
                    f'{source}: {identity} program {number + 1} needs a name'
                )
            names[identity] = name
        combined.append(
            {'name': ' / '.join(dict.fromkeys(names.values())), 'names': names}
        )
    return combined
