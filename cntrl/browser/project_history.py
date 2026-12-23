"""Record project changes in local Git history without absorbing staged work."""

import subprocess
from pathlib import Path

import tomlkit

from .project import PROJECT_FILE
from .state import Layer, ProjectError, State, state_file


def history_path(folder: Path) -> str:
    path = state_file(folder).resolve()
    if not path.is_relative_to(folder.resolve()):
        raise ProjectError(
            'Local history is unavailable for a State outside the project.'
        )
    return path.relative_to(folder.resolve()).as_posix()


def revisions(folder: Path) -> list[tuple[str, str]]:
    result = git(folder, 'log', '--format=%H%x09%s', '--', history_path(folder))
    return [
        (identifier, subject)
        for line in result.stdout.splitlines()
        if (identifier := line.partition('\t')[0])
        and (subject := line.partition('\t')[2])
    ]


def prior_setup(folder: Path, key: str, current: Layer) -> tuple[Layer, str]:
    for identifier, subject in revisions(folder):
        source = git(folder, 'show', f'{identifier}:./{history_path(folder)}').stdout
        previous = State.model_validate(tomlkit.parse(source)).setup.get(key)
        if previous is None:
            break
        if previous.configs != current.configs:
            raise ProjectError('Source files changed in history for this setup.')
        if previous.edits != current.edits or previous.removed != current.removed:
            return previous, subject
    raise ProjectError('There is no earlier saved edit for this setup.')


def record(folder: Path, message: str, paths: list[Path]) -> None:
    names = list(dict.fromkeys(str(p) for p in paths))
    if PROJECT_FILE in names and (path := history_path(folder)) not in names:
        names.append(path)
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
