"""Use the current folder's desktop project from a terminal."""

import sys
from pathlib import Path
from typing import Annotated

import tyro
from pydantic import BaseModel, Field

from . import devices, models, project, project_history, project_sync
from .setup_sync_store import read_review


class Info(BaseModel, frozen=True):
    """Show the current project, setup and horizontal scroll duration."""

    folder: Path = Path('.')


class Scroll(BaseModel, frozen=True):
    """Save a horizontal scroll duration on the selected setup."""

    duration: Annotated[str, tyro.conf.Positional]
    folder: Path = Path('.')


class Switch(BaseModel, frozen=True):
    """Assign a sound or an ordered cycle of sounds to a physical switch."""

    switch: Annotated[str, tyro.conf.Positional]
    sound: Annotated[str, tyro.conf.Positional]
    alternate: str = ''
    additional: list[str] = Field(default_factory=list)
    folder: Path = Path('.')


class Sync(BaseModel, frozen=True):
    """Review the pedal's changes or apply an already reviewed file."""

    port: Path | None = None
    folder: Path = Path('.')
    apply: Path | None = None


class SaveChanges(BaseModel, frozen=True):
    """Move the active setup's edits into a source file."""

    file: Annotated[Path, tyro.conf.Positional]
    folder: Path = Path('.')
    existing: bool = False


class ProjectCLI(BaseModel, frozen=True):
    """Read or edit the active setup in a project folder."""

    command: (
        Annotated[Info, tyro.conf.subcommand(name='info')]
        | Annotated[Scroll, tyro.conf.subcommand(name='scroll')]
        | Annotated[Switch, tyro.conf.subcommand(name='switch')]
        | Annotated[Sync, tyro.conf.subcommand(name='sync')]
        | Annotated[SaveChanges, tyro.conf.subcommand(name='save-changes')]
    )


def run(command: Info | Scroll | Switch | Sync | SaveChanges) -> None:
    folder = command.folder.resolve()
    value = project.load(folder)
    message = ''
    files = [Path(project.PROJECT_FILE)]
    if isinstance(command, Scroll):
        value = project.set_scroll_duration(
            folder,
            value.current,
            command.duration,
            target=preview_target(folder, value),
        )
        message = 'Set horizontal scroll duration'
    elif isinstance(command, Switch):
        value = project.set_switch(
            folder,
            value.current,
            command.switch,
            command.sound,
            command.alternate,
            additional=command.additional,
            target=preview_target(folder, value),
        )
        message = f'Change switch {command.switch}'
    elif isinstance(command, Sync):
        port = devices.select_port(command.port)
        if command.apply is None:
            print(project_sync.preview(folder, port))
            return
        review = read_review(command.apply)
        files = project_sync.apply(
            folder, command.apply, port, [c.choice for c in review.changes]
        )
        value = project.load(folder)
        message = 'Apply reviewed pedal edits'
    elif isinstance(command, SaveChanges):
        setup = value.setups[value.current]
        move = (
            project.promote_into_source if command.existing else project.promote_changes
        )
        saved = move(folder, value.current, folder / command.file)
        value = project.load(folder)
        message = f'Save {setup.name} changes to {saved.name}'
        files.append(saved)
    if message:
        try:
            project_history.record(folder, message, files)
        except (OSError, ValueError) as error:
            print(f'Saved. Local history is pending. {error}', file=sys.stderr)
    selected = value.setups[value.current]
    settings = project.current_settings(folder, value)
    print(f'{value.name} · {selected.name}')
    milliseconds = settings.scrolling.horizontal_duration * 1000
    print(f'Horizontal scroll time: {milliseconds:g} ms')


def preview_target(folder: Path, value: project.Project) -> models.Target:
    from ..emulator.cli import bundled_profile, export_profile, load_target

    bundled = bundled_profile(value.controller)
    if bundled is not None:
        return load_target(bundled / 'target.toml')
    _, target = export_profile(value.controller, folder / '.cntrl' / 'preview-target')
    return load_target(target)
