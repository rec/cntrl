"""Verify the linked emulator revision and report it without launching a build."""

import os
import re
import subprocess
import sys
from hashlib import sha256
from pathlib import Path

import tomlkit
from pydantic import BaseModel
from tomlkit.exceptions import ParseError

from .. import crashes, entrypoint
from ..browser import global_config
from ..browser.setup_sync_store import atomic_output
from ..source_files import file_sha256
from .errors import EmulatorError


class VerifiedBuild(BaseModel, frozen=True):
    executable: Path
    revision: str
    digest: str


def source_root() -> Path:
    return entrypoint.checkout() or Path.cwd()


def verify(executable: Path, expected: str) -> None:
    crashes.native_emulator_ref = ''
    if not re.fullmatch('[0-9a-f]{7}', expected):
        raise EmulatorError(f'Cannot determine the expected revision for {executable}')
    try:
        result = subprocess.run(
            [str(executable.resolve()), '--build-gitref'],
            capture_output=True,
            check=True,
            timeout=5,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise EmulatorError(
            f'Cannot verify native emulator {executable}: {error}'
        ) from error
    actual = result.stdout.decode('ascii', errors='replace').strip().removeprefix('0x')
    if actual != expected:
        raise EmulatorError(
            f'Native emulator {executable} reported {actual!r}, expected {expected}. '
            'Rebuild the emulator or reinstall the packaged app.'
        )
    crashes.native_emulator_ref = actual


def remember(root: Path, executable: Path) -> None:
    try:
        record = VerifiedBuild(
            executable=executable.resolve(),
            revision=crashes.native_emulator_ref,
            digest=file_sha256(executable),
        )
        path = record_path(root)
        path.parent.mkdir(parents=True, exist_ok=True)
        with atomic_output(path) as output:
            output.write_text(tomlkit.dumps(record.model_dump(mode='json')))
    except OSError as error:
        print(f'Could not save native emulator revision: {error}', file=sys.stderr)


def report(root: Path, current: str) -> str:
    label = 'Last verified native emulator'
    try:
        data = record_path(root).read_text()
    except FileNotFoundError:
        return f'{label}: none for this checkout'
    except OSError as error:
        return f'{label}: unavailable ({error})'
    try:
        record = VerifiedBuild.model_validate(tomlkit.parse(data).unwrap())
    except (ParseError, ValueError):
        return f'{label}: invalid build record'
    try:
        if not record.executable.is_file():
            state = 'executable missing'
        elif file_sha256(record.executable) != record.digest:
            state = 'executable changed since verification'
        elif current == 'unknown':
            state = 'checkout revision unknown'
        elif current.startswith(record.revision):
            state = 'matches checkout HEAD'
        else:
            state = 'differs from checkout HEAD'
    except OSError as error:
        state = f'unavailable ({error})'
    return f'{label}: {record.revision} ({state})\n  {record.executable}'


def record_path(root: Path) -> Path:
    key = sha256(os.fsencode(root.resolve())).hexdigest()
    return global_config.user_path().parent / 'native-cache' / key / 'last.toml'
