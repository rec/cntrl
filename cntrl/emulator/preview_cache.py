"""Reuse generated setup preview files after resolving the current inputs."""

import sys
from hashlib import sha256
from importlib.metadata import version
from pathlib import Path

import tomlkit
from pydantic import BaseModel, ValidationError
from tomlkit.exceptions import ParseError

from ..browser import data_files, setup_compiler
from ..source_files import file_sha256


class PreviewRecord(BaseModel, frozen=True):
    key: str
    inputs: dict[str, str]
    outputs: dict[str, str]

    def matches(self, key: str, output: Path, trace: data_files.Trace) -> bool:
        if self.key != key or output.name not in self.outputs:
            return False
        try:
            for name, digest in self.inputs.items():
                path = Path(name)
                data = trace.files.get(path)
                actual = file_sha256(path) if data is None else sha256(data).hexdigest()
                if actual != digest:
                    return False
            return output_digests(output) == self.outputs
        except OSError:
            return False


def key_for(inputs: setup_compiler.SetupInputs, trace: data_files.Trace) -> str:
    # Hash the resolved recipe as well as assets loaded during compilation.
    # Resolving it again catches new defaults and changed reference destinations.
    packages = [
        (n, version(n))
        for n in (
            'pydantic',
            'pydantic-core',
            'tomlkit',
            'reccy',
            'pint',
            'pillow',
            'fonttools',
            'freetype-py',
            'python-bidi',
            'uharfbuzz',
        )
    ]
    root = Path(setup_compiler.__file__).parents[1]
    compiler = sha256()
    for folder in ('browser', 'animation', 'fonts', 'localization', ''):
        for path in sorted((root / folder).glob('*.py')):
            compiler.update(
                path.relative_to(root).as_posix().encode() + b'\0' + path.read_bytes()
            )
    return sha256(
        repr(
            (
                compiler.digest(),
                sys.version,
                packages,
                inputs.model_dump(),
                trace.setting_overrides,
                {str(p): sha256(b).hexdigest() for p, b in trace.files.items()},
            )
        ).encode()
    ).hexdigest()


def read_record(path: Path) -> PreviewRecord | None:
    try:
        return PreviewRecord.model_validate(tomlkit.parse(path.read_text()).unwrap())
    except (OSError, UnicodeError, ParseError, ValidationError):
        return None


def output_digests(output: Path) -> dict[str, str]:
    directory = output.parent
    return {
        p.relative_to(directory).as_posix(): file_sha256(p)
        for p in (
            output,
            *(directory / 'fonts').glob('*.cfont'),
            *(directory / 'movies').glob('*.cnsa'),
        )
    }
