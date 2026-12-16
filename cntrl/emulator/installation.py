"""Run an authorized firmware installation independently of the desktop window."""

import os
import subprocess
import sys
from pathlib import Path

import tomlkit

from .. import flash
from ..browser.setup_sync_store import write_record

REQUEST = 'request.toml'
RESULT = 'result.toml'


def start(folder: Path, command: flash.Flash) -> subprocess.Popen[bytes]:
    folder.mkdir(parents=True, exist_ok=False)
    request = folder / REQUEST
    write_record(request, command.model_dump(mode='json', exclude_none=True))
    frozen = getattr(sys, 'frozen', False)
    arguments = (
        ['--install-firmware', str(request)]
        if frozen
        else ['-m', 'cntrl.emulator.installation', str(request)]
    )
    environment = os.environ | (
        {'PYINSTALLER_RESET_ENVIRONMENT': '1'} if frozen else {}
    )
    with (folder / 'install.log').open('wb') as log:
        return subprocess.Popen(
            [sys.executable, *arguments],
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            env=environment,
            start_new_session=os.name != 'nt',
            creationflags=(
                subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
                if os.name == 'nt'
                else 0
            ),
        )


def run(request: Path) -> None:
    try:
        command = flash.Flash.model_validate(tomlkit.parse(request.read_text()))
        if command.output != request.parent / 'firmware':
            raise ValueError(
                'The installation request has an invalid output directory.'
            )
        flash.install(command)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        write_record(
            request.with_name(RESULT), {'verified': False, 'error': str(error)}
        )
    else:
        write_record(request.with_name(RESULT), {'verified': True})


if __name__ == '__main__':
    run(Path(sys.argv[1]))
