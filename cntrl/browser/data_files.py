"""Ordered data-file expressions, logical names and accumulated merge errors."""

from collections.abc import Iterator
from copy import deepcopy
from pathlib import Path
from typing import Annotated

import tyro
from pydantic import BaseModel, ConfigDict, Field, field_serializer, field_validator
from reccy.configuration import units

from .compiler_errors import CompilationError
from .compiler_inputs import read_document, source_reference
from .models import normalize_patch_list_fields, patch_list_key


class InvalidSetupName(ValueError):
    """A name cannot be used for a setup file."""


class DataFile(BaseModel, frozen=True):
    name: str
    paths: list[Path]


class Sources(BaseModel, frozen=True):
    document: Annotated[list[str], tyro.conf.Positional]
    target: list[str] = Field(default_factory=list)
    definitions: list[str] = Field(default_factory=list)
    table: Annotated[list[list[str]], tyro.conf.UseAppendAction] = Field(
        default_factory=list
    )
    avoid_confict: bool = True
    memory_margin: units.Bytes = Field(default=16192, ge=0)
    global_defaults: Annotated[dict[str, Path | None] | None, tyro.conf.Suppress] = None

    @field_validator('global_defaults', mode='before')
    @classmethod
    def default_paths(cls, value: object) -> object:
        if isinstance(value, dict):
            return {k: None if v == '' else v for k, v in value.items()}
        return value

    @field_serializer('global_defaults', when_used='json')
    def serialized_defaults(
        self, value: dict[str, Path | None] | None
    ) -> dict[str, str]:
        return {k: str(v) if v is not None else '' for k, v in (value or {}).items()}

    model_config = ConfigDict(extra='forbid')


class Location(BaseModel, frozen=True):
    file: Path
    path: list[str | int]


class Trace(BaseModel, frozen=True):
    """Source bytes and effective authoring paths mapped to original file paths."""

    files: dict[Path, bytes] = Field(default_factory=dict)
    locations: dict[str, dict[tuple[str | int, ...], Location]] = Field(
        default_factory=dict
    )
    consumers: dict[Path, list[str]] = Field(default_factory=dict)
    defaults: dict[str, Path | None] = Field(default_factory=dict)
    discovered_defaults: dict[Path, Path | None] = Field(default_factory=dict)
    roots: dict[str, Path] = Field(default_factory=dict)
    relocations: dict[Path, Path] = Field(default_factory=dict)
    relocations_by_setup: dict[str, dict[Path, Path]] = Field(default_factory=dict)
    inherited: dict[str, dict[tuple[str | int, ...], Location]] = Field(
        default_factory=dict
    )
    setting_overrides: dict[str, dict[str, object]] = Field(default_factory=dict)


def validate_name(name: str) -> str:
    if (
        not 1 <= len(name) <= 63
        or name in ('.', '..')
        or name.endswith((' ', '.'))
        or name.split('.', 1)[0].rstrip(' ').upper() in WINDOWS_DEVICES
        or any(ord(c) < 32 or ord(c) > 126 or c in '<>:"/\\|?*' for c in name)
    ):
        raise InvalidSetupName(
            f'{name!r}: invalid setup name (1..63 filename-safe ASCII characters)'
        )
    return name


def expressions(
    arguments: list[str], errors: list[str] | None = None
) -> list[DataFile]:
    groups: list[list[str]] = []
    own_errors = errors is None
    if errors is None:
        errors = []
    joining = False
    for a in arguments:
        if a == '+':
            if not groups or joining:
                errors.append('unexpected +: expected a data file')
            joining = True
        else:
            if joining and groups:
                groups[-1].append(a)
            else:
                groups.append([a])
            joining = False
    if joining:
        errors.append('trailing +: expected a data file')
    result: list[DataFile] = []
    for g in groups:
        name: str | None = None
        paths: list[Path] = []
        for i, a in enumerate(g):
            prefix = ''
            j = 0
            while j < len(a):
                if a[j : j + 2] in ('==', '\\='):
                    prefix += '='
                    j += 2
                elif a[j] == '=':
                    break
                else:
                    prefix += a[j]
                    j += 1
            if j < len(a):
                if i:
                    errors.append(
                        f'{a}: a name is allowed only before the first operand'
                    )
                else:
                    name = prefix
                a = a[j + 1 :]
            else:
                a = prefix
            if not a:
                errors.append('empty data-file path')
            paths.append(Path(a))
        result.append(
            DataFile(
                name=name if name is not None else '+'.join(p.stem for p in paths),
                paths=paths,
            )
        )
    if errors and own_errors:
        raise CompilationError(errors)
    return result


def load(
    expression: DataFile,
    avoid_confict: bool,
    errors: list[str],
    *,
    trace: Trace | None = None,
    overrides: dict[Path, bytes] | None = None,
    defer_references: bool = False,
    relocations: dict[Path, Path] | None = None,
) -> dict[str, object]:
    result: dict[str, object] = {}
    origins: dict[str, str] = {}
    for p in expression.paths:
        try:
            reads: dict[Path, bytes] = {}
            if trace is not None:
                trace.locations.setdefault(expression.name, {}).setdefault(
                    (), Location(file=p.resolve(), path=[])
                )
            for source, value in source_documents(
                p,
                snapshots=reads,
                overrides=trace.files | (overrides or {}) if trace else overrides,
                defer_references=defer_references,
                relocations=relocations,
            ):
                changes = 'setup_changes' in value and set(value) <= {
                    'setup_changes',
                    'setup_root_values',
                    'setup_removed',
                }
                if changes:
                    root = value.get('setup_root_values', {})
                    if not isinstance(root, dict):
                        raise ValueError('setup_root_values must be a table')
                    result.update(deepcopy(root))
                    apply_setup_changes(result, value['setup_changes'], origins, source)
                    removals = value.get('setup_removed', [])
                    if not isinstance(removals, list) or not all(
                        isinstance(field, str) and field for field in removals
                    ):
                        raise ValueError(
                            'setup_removed must be a list of setting names'
                        )
                    for field in removals:
                        section, separator, name = field.partition('.')
                        if not separator:
                            result.pop(section, None)
                        elif isinstance(table := result.get(section), dict):
                            table.pop(name, None)
                else:
                    _merge(
                        result,
                        normalize_patch_list_fields(value),
                        origins,
                        str(source),
                        '',
                        avoid_confict,
                        errors,
                    )
                if trace is not None:
                    trace.files.update(reads)
                    for f in reads:
                        names = trace.consumers.setdefault(f, [])
                        if expression.name not in names:
                            names.append(expression.name)
                    locations = trace.locations.setdefault(expression.name, {})
                    if changes:
                        record_locations(
                            value['setup_changes'],
                            result,
                            source,
                            [],
                            ['setup_changes'],
                            locations,
                            False,
                        )
                        record_locations(
                            root,
                            result,
                            source,
                            [],
                            ['setup_root_values'],
                            locations,
                            False,
                        )
                    else:
                        record_locations(
                            value, result, source, [], [], locations, avoid_confict
                        )
        except (OSError, ValueError) as error:
            errors.append(f'{p}: {error}')
    return result


def apply_setup_changes(
    result: dict[str, object], document: object, origins: dict[str, str], source: Path
) -> None:
    if not isinstance(document, dict):
        raise ValueError('setup_changes must contain tables of changed values')
    for table, fields in document.items():
        existing = result.setdefault(table, {})
        if not isinstance(existing, dict) or not isinstance(fields, dict):
            raise ValueError(f'setup_changes.{table} must update a setup table')
        for field, value in fields.items():
            existing[field] = deepcopy(value)
            origins[f'{table}.{field}'] = str(source)


def source_documents(
    path: Path,
    *,
    snapshots: dict[Path, bytes],
    overrides: dict[Path, bytes] | None = None,
    defer_references: bool = False,
    relocations: dict[Path, Path] | None = None,
    ancestors: tuple[Path, ...] = (),
) -> Iterator[tuple[Path, dict[str, object]]]:
    """Read referenced instrument fragments before their declaring document."""
    relocated = relocations or {}
    actual = path.resolve()
    actual = relocated.get(path, relocated.get(actual, actual)).resolve()
    if actual in ancestors:
        raise ValueError(f'{path}: instrument file reference cycle')
    value = read_document(
        path,
        snapshots=snapshots,
        overrides=overrides,
        defer_references=defer_references,
        relocations=relocations,
    )
    if not isinstance(value, dict):
        raise ValueError(f'{path}: expected a dictionary')
    references = value.pop('instrument_files', [])
    if not isinstance(references, list) or any(
        not isinstance(r, str) or not r for r in references
    ):
        raise ValueError(f'{path}: instrument_files must be a list of file paths')
    origin = next(
        (k for k, v in (relocations or {}).items() if v.resolve() == actual), path
    )
    for reference in references:
        yield from source_documents(
            source_reference(origin, reference, relocations),
            snapshots=snapshots,
            overrides=overrides,
            defer_references=defer_references,
            relocations=relocations,
            ancestors=(*ancestors, actual),
        )
    yield actual, value


def record_locations(
    value: object,
    merged: object,
    file: Path,
    path: list[str | int],
    source: list[str | int],
    locations: dict[tuple[str | int, ...], Location],
    append: bool,
) -> None:
    locations.setdefault(tuple(path), Location(file=file, path=source))
    if isinstance(value, dict) and isinstance(merged, dict):
        for k, v in value.items():
            name = patch_list_key(k, path)
            if name in merged:
                record_locations(
                    v,
                    merged[name],
                    file,
                    [*path, name],
                    [*source, k],
                    locations,
                    append,
                )
    elif isinstance(value, list) and isinstance(merged, list):
        start = len(merged) - len(value) if append else 0
        locations[tuple(path)] = Location(file=file, path=source)
        for i, v in enumerate(value):
            record_locations(
                v, v, file, [*path, i + start], [*source, i], locations, append
            )
    else:
        locations[tuple(path)] = Location(file=file, path=source)


def load_target(
    expression: DataFile,
    avoid_confict: bool,
    errors: list[str],
    *,
    trace: Trace | None = None,
    overrides: dict[Path, bytes] | None = None,
    relocations: dict[Path, Path] | None = None,
) -> dict[str, object]:
    """Resolve resource references at their source file before combining targets."""
    result: dict[str, object] = {}
    origins: dict[str, str] = {}
    for p in expression.paths:
        incoming = load(
            DataFile(name=expression.name, paths=[p]),
            avoid_confict,
            errors,
            trace=trace,
            overrides=overrides,
            relocations=relocations,
        )
        if isinstance(resources := incoming.get('font_sources'), dict):
            incoming['font_sources'] = {
                n: str((p.resolve().parent / v).resolve()) if isinstance(v, str) else v
                for n, v in resources.items()
            }
        _merge(result, incoming, origins, str(p), '', avoid_confict, errors)
    return result


def _merge(
    result: dict[str, object],
    incoming: dict[str, object],
    origins: dict[str, str],
    source: str,
    prefix: str,
    avoid_confict: bool,
    errors: list[str],
) -> None:
    for key, new in incoming.items():
        path = f'{prefix}.{key}' if prefix else key
        if key not in result:
            if isinstance(new, dict):
                child: dict[str, object] = {}
                result[key] = child
                _merge(child, new, origins, source, path, avoid_confict, errors)
            else:
                result[key] = deepcopy(new)
            origins[path] = source
            continue
        old = result[key]
        positional_programs = path.startswith('instruments.') and (
            key in ('banks', 'programs') or prefix.endswith('.programs')
        )
        if isinstance(old, dict) and isinstance(new, dict):
            _merge(old, new, origins, source, path, avoid_confict, errors)
        elif type(old) is not type(new):
            errors.append(
                f'{origins[path]} and {source}: {path}: incompatible value types'
            )
        elif positional_programs and isinstance(old, list) and isinstance(new, list):
            if old != new:
                errors.append(
                    f'{origins[path]} and {source}: {path}: '
                    'conflicting program positions'
                )
        elif isinstance(old, list) and isinstance(new, list) and avoid_confict:
            old.extend(deepcopy(new))
            origins[path] = source
        elif avoid_confict or old == new:
            result[key] = deepcopy(new)
            origins[path] = source
        else:
            errors.append(
                f'{origins[path]} and {source}: {path}: '
                f'conflicting values {old!r} and {new!r}'
            )


WINDOWS_DEVICES = {
    'CON',
    'PRN',
    'AUX',
    'NUL',
    *(f'{p}{i}' for p in ('COM', 'LPT') for i in range(1, 10)),
}
