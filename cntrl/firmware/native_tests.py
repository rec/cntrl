"""Shared native compilation and execution for the ordinary pytest suite."""

import subprocess
import sys
from pathlib import Path

import tomlkit
from pydantic import BaseModel

from .native_build import build_native


class Suite(BaseModel, frozen=True):
    tests: dict[str, list[str]]
    definitions: dict[str, list[str]] = {}


class NativePrograms:
    """Compile each shared source once with the suite's strict native flags."""

    def __init__(self, source_root: Path, output: Path) -> None:
        self.source_root = source_root
        self.output = output
        self.programs: dict[str, Path] = {}
        self.definitions = _suite().definitions

    def build(self, source: str) -> Path:
        if source not in self.programs:
            root = self.source_root / 'firmware'
            binary = self.output / Path(source).with_suffix('')
            compile_native(
                [
                    'c++',
                    '-std=c++17',
                    '-Wall',
                    '-Wextra',
                    '-Werror',
                    '-pedantic',
                    '-fsanitize=address,undefined',
                    '-fno-omit-frame-pointer',
                    *(f'-D{d}' for d in self.definitions.get(source, ())),
                    f'-I{root / "include"}',
                    str(root / source),
                    '-o',
                    str(binary),
                ]
            )
            self.programs[source] = executable(binary)
        return self.programs[source]


def cases() -> dict[str, list[str]]:
    return _suite().tests


def _suite() -> Suite:
    return Suite.model_validate(
        tomlkit.parse(
            Path(__file__).with_name('native-tests.toml').read_text()
        ).unwrap()
    )


def executable(path: Path) -> Path:
    return path.with_suffix('.exe') if sys.platform == 'win32' else path


def compile_native(
    arguments: list[str], *, check: bool = True
) -> subprocess.CompletedProcess[bytes]:
    output_index = arguments.index('-o') + 1
    inputs = arguments[1 : output_index - 1]
    return build_native(
        [Path(a) for a in inputs if not a.startswith('-')],
        Path(arguments[output_index]),
        includes=[Path(a[2:]) for a in inputs if a.startswith('-I')],
        definitions=[a[2:] for a in inputs if a.startswith('-D')],
        options=[
            a
            for a in inputs
            if a.startswith('-') and not a.startswith(('-I', '-D', '-std='))
        ],
        check=check,
    )


def run_native(
    arguments: list[str],
    *,
    check: bool = True,
    capture_output: bool = False,
    text: bool = False,
) -> subprocess.CompletedProcess:
    return subprocess.run(
        [str(executable(Path(arguments[0])).resolve()), *arguments[1:]],
        check=check,
        capture_output=capture_output,
        text=text,
        timeout=180,
    )
