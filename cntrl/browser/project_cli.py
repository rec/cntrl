"""Use the current folder's desktop project from a terminal."""

import sys
from pathlib import Path
from typing import Annotated

import tyro
from pydantic import BaseModel

from . import project, project_history


class Info(BaseModel, frozen=True):
    """Show the current project, setup and horizontal scroll duration."""

    folder: Path = Path('.')


class Scroll(BaseModel, frozen=True):
    """Save a horizontal scroll duration on the selected setup."""

    duration: Annotated[str, tyro.conf.Positional]
    folder: Path = Path('.')


class ProjectCLI(BaseModel, frozen=True):
    """Read or edit the active setup in a project folder."""

    command: (
        Annotated[Info, tyro.conf.subcommand(name='info')]
        | Annotated[Scroll, tyro.conf.subcommand(name='scroll')]
    )


def run(command: Info | Scroll) -> None:
    folder = command.folder.resolve()
    value = project.load(folder)
    if isinstance(command, Scroll):
        value = project.set_scroll_duration(folder, value.current, command.duration)
        try:
            project_history.record(
                folder, 'Set horizontal scroll duration', [Path(project.PROJECT_FILE)]
            )
        except (OSError, ValueError) as error:
            print(f'Saved. Local history is pending. {error}', file=sys.stderr)
    selected = value.setups[value.current]
    settings = project.current_settings(folder, value)
    print(f'{value.name} · {selected.name}')
    milliseconds = settings.scrolling.horizontal_duration * 1000
    print(f'Horizontal scroll time: {milliseconds:g} ms')
