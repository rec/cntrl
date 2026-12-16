"""Record project changes in local Git history without absorbing staged work."""

import subprocess
from pathlib import Path

from .project import ProjectError


def record(folder: Path, message: str, paths: list[Path]) -> None:
    names = [str(p) for p in paths]
    search = git(folder, 'rev-parse', '--show-toplevel', check=False)
    if search.returncode:
        git(folder, 'init')
    staged = git(folder, 'diff', '--cached', '--name-only', '--', *names)
    if staged.stdout:
        raise ProjectError('A changed project file already has staged edits.')
    if not git(folder, 'status', '--porcelain', '--', *names).stdout:
        return
    git(folder, 'add', '--intent-to-add', '--', *names)
    identity = git(folder, 'var', 'GIT_AUTHOR_IDENT', check=False)
    defaults = (
        ['-c', 'user.name=CNTRL', '-c', 'user.email=cntrl@localhost']
        if identity.returncode
        else []
    )
    git(folder, *defaults, 'commit', '--only', '-m', message, '--', *names)


def git(
    folder: Path, *arguments: str, check: bool = True
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        ['git', '-C', str(folder), *arguments],
        capture_output=True,
        text=True,
    )
    if check and result.returncode:
        raise ProjectError(result.stderr.strip() or result.stdout.strip())
    return result
