"""Install crash reporting before loading the command implementation."""

import os
import subprocess
import sys
from importlib.metadata import distribution
from pathlib import Path
from shutil import which
from typing import Never

from .crashes import install


def checkout() -> Path | None:
    """Only refresh an environment installed from its own checkout."""
    root = Path(sys.prefix).resolve().parent
    if not (root / '.git').exists() or not (root / 'pyproject.toml').is_file():
        return None
    origin = distribution('cntrl').origin
    if origin is None or not hasattr(origin, 'dir_info'):
        return None
    if Path.from_uri(origin.url).resolve() != root:
        return None
    return root


def launch() -> None:
    """Let uv refresh a local installation before importing the command."""
    root = checkout()
    # Version must be able to diagnose a stale installation without changing it.
    if root is not None and command_name() != 'version':
        refresh(root, 'cntrl.entrypoint')
    main()


def launch_desktop() -> None:
    if (root := checkout()) is not None:
        refresh(root, 'cntrl.emulator.desktop')
    from .emulator.desktop import main

    main()


def refresh(root: Path, module: str) -> Never:
    uv = os.environ.get('UV') or which('uv')
    if not uv:
        sys.exit(f'Install uv to run cntrl from {root}.')
    args = [
        uv,
        'run',
        '--project',
        str(root),
        '--locked',
        '--no-editable',
        'python',
        '-I',
        '-m',
        module,
        *sys.argv[1:],
    ]
    env = os.environ | {'UV_PROJECT_ENVIRONMENT': sys.prefix}
    try:
        if os.name == 'nt':
            sys.exit(subprocess.run(args, env=env, check=False).returncode)
        os.execve(uv, args, env)
    except OSError as error:
        sys.exit(f'Cannot run uv for {root}: {error}')


def command_name() -> str:
    return next((a for a in sys.argv[1:] if not a.startswith('-')), '')


def main() -> None:
    install('emulator' if command_name() == 'emulate' else 'cntrl')
    from .browser.cli import main

    main()


if __name__ == '__main__':
    main()
