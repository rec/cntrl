"""Locate explicitly referenced MIDI files at their authoring documents."""

import json
from pathlib import Path

import tomlkit

from . import compiler_inputs, models, resolved, source_archive
from .compiler_errors import CompilationError


class MidiAssetMissingError(FileNotFoundError):
    """A MIDI file named by the setup sources could not be found."""


def filenames(value: object) -> list[str]:
    result: list[str] = []
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            patch = item.get('operation') in (
                'play-midi-file',
                'midi-looper',
                'midi-recorder',
            ) or isinstance(item.get('parent'), str)
            names = [item.get('filename')] if patch else []
            if isinstance(generator := item.get('generate'), dict) and isinstance(
                file := generator.get('file'), dict
            ):
                names.append(file.get('filename'))
            for name in names:
                if not isinstance(name, str) or not name:
                    continue
                models.PlayMidiFile.basename(name)
                if name not in result:
                    result.append(name)
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    return sorted(result)


def referenced(setups: dict[str, bytes]) -> list[str]:
    return sorted(
        {
            n
            for d in setups.values()
            for n in filenames(tomlkit.parse(resolved.export(d)).unwrap())
        }
    )


def collect(setups: dict[str, bytes], sources: dict[Path, bytes]) -> dict[str, bytes]:
    required = referenced(setups)
    origins: dict[str, list[Path]] = {n: [] for n in required}
    for source, content in sources.items():
        if source.suffix not in ('.toml', '.json'):
            continue
        relocations = source_archive.source_relocations(source)
        origin = next(
            (p for p, actual in relocations.items() if actual == source.resolve()),
            source,
        )
        document = (
            json.loads(content)
            if source.suffix == '.json'
            else tomlkit.parse(content.decode()).unwrap()
        )
        for name in filenames(document):
            if (
                name in origins
                and (
                    path := compiler_inputs.source_reference(origin, name, relocations)
                )
                not in origins[name]
            ):
                origins[name].append(path)
    result: dict[str, bytes] = {}
    cases: dict[str, str] = {}
    for name in required:
        if name.lower().startswith('.cntrl-'):
            raise CompilationError([f'{name}: reserved MIDI transfer filename'])
        if name.lower() in cases and cases[name.lower()] != name:
            raise CompilationError(
                [
                    f'{name}: MIDI filenames differ only in case '
                    f'from {cases[name.lower()]}'
                ]
            )
        cases[name.lower()] = name
        if not origins[name]:
            raise CompilationError(
                [f'{name}: cannot locate the declaring source document']
            )
        for path in origins[name]:
            try:
                data = path.read_bytes()
                sources[path.resolve()] = data
            except FileNotFoundError as error:
                raise MidiAssetMissingError(
                    error.errno, error.strerror, error.filename
                ) from error
            except OSError as error:
                raise CompilationError([str(error)]) from error
            if not data or len(data) > 0xFFFFFFFF:
                raise CompilationError(
                    [f'{path}: MIDI file must contain 1..4294967295 bytes']
                )
            if name in result and result[name] != data:
                raise CompilationError(
                    [
                        f'{name}: different source files use the same pedal filename: '
                        f'{origins[name]}'
                    ]
                )
            result[name] = data
    return result
