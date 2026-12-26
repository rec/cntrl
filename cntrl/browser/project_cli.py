"""Use the current folder's desktop project from a terminal."""

import sys
from pathlib import Path
from typing import Annotated

import tyro
from pydantic import BaseModel, Field

from . import devices, models, project, project_copy, project_history, project_sync
from .setup_sync_store import read_review
from .state import Section


class Create(BaseModel, frozen=True):
    """Create an empty project."""

    controller: Annotated[str, tyro.conf.Positional]
    folder: Path = Path('.')
    name: str = ''


class Add(BaseModel, frozen=True):
    """Add a config file to State. Use --name for a new or named setup."""

    section: Annotated[Section, tyro.conf.Positional]
    file: Annotated[Path, tyro.conf.Positional]
    folder: Path = Path('.')
    name: str = ''


class Edit(BaseModel, frozen=True):
    """Save a field as a TOML value, for example brightness 128."""

    section: Annotated[Section, tyro.conf.Positional]
    field: Annotated[str, tyro.conf.Positional]
    value: Annotated[str, tyro.conf.Positional]
    folder: Path = Path('.')
    name: str = ''


class Select(BaseModel, frozen=True):
    """Select a setup by name."""

    name: Annotated[str, tyro.conf.Positional]
    folder: Path = Path('.')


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


class Copy(BaseModel, frozen=True):
    """Back up the pedal and replace its whole State after confirmation."""

    port: Path | None = None
    folder: Path = Path('.')


class Sync(BaseModel, frozen=True):
    """Review the whole pedal State or apply a review to this project."""

    port: Path | None = None
    folder: Path = Path('.')
    apply: Path | None = None


class SaveChanges(BaseModel, frozen=True):
    """Move the active setup's edits into a source file."""

    file: Annotated[Path, tyro.conf.Positional]
    folder: Path = Path('.')
    existing: bool = False


class ProjectCLI(BaseModel, frozen=True):
    """Manage the current pedal state in a project folder."""

    command: (
        Annotated[Create, tyro.conf.subcommand(name='create')]
        | Annotated[Add, tyro.conf.subcommand(name='add')]
        | Annotated[Edit, tyro.conf.subcommand(name='edit')]
        | Annotated[Select, tyro.conf.subcommand(name='select')]
        | Annotated[Info, tyro.conf.subcommand(name='info')]
        | Annotated[Scroll, tyro.conf.subcommand(name='scroll')]
        | Annotated[Switch, tyro.conf.subcommand(name='switch')]
        | Annotated[Copy, tyro.conf.subcommand(name='copy')]
        | Annotated[Sync, tyro.conf.subcommand(name='sync')]
        | Annotated[SaveChanges, tyro.conf.subcommand(name='save-changes')]
    )


def run(
    command: Create
    | Add
    | Edit
    | Select
    | Info
    | Scroll
    | Switch
    | Copy
    | Sync
    | SaveChanges,
) -> None:
    folder = command.folder.resolve()
    if isinstance(command, Create):
        from ..emulator.cli import profile_layouts

        if command.controller not in profile_layouts():
            raise project.ProjectError(f'Unknown controller {command.controller}.')
        value = project.create(folder, command.name or folder.name, command.controller)
    else:
        value = project.load(folder)
    message = ''
    files = [Path(project.PROJECT_FILE)]
    if isinstance(command, Create):
        message = 'Create project'
    elif isinstance(command, Add):
        value = project.update_state(
            folder, command.section, configs=[command.file], name=command.name
        )
        message = f'Add {command.file.name}'
    elif isinstance(command, Edit):
        value = project.edit_field(
            folder, command.section, command.field, command.value, name=command.name
        )
        message = f'Edit {command.section} {command.field}'
    elif isinstance(command, Select):
        value = project.select(folder, command.name)
        message = 'Select setup'
    elif isinstance(command, Scroll):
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
    elif isinstance(command, Copy):

        def confirm(message: str) -> bool:
            print(message)
            try:
                answer = input('Type COPY to confirm all replacements and removals > ')
                return answer.strip() == 'COPY'
            except EOFError:
                return False

        print(project_copy.copy(folder, devices.select_port(command.port), confirm))
        return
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
        move = (
            project.promote_into_source if command.existing else project.promote_changes
        )
        saved = move(folder, value.current, folder / command.file)
        value = project.load(folder)
        message = f'Save {value.current} changes to {saved.name}'
        files.append(saved)
    if message:
        try:
            project_history.record(folder, message, files)
        except (OSError, ValueError) as error:
            print(f'Saved. Local history is pending. {error}', file=sys.stderr)
    if isinstance(command, Info):
        print(f'State file: {project.state_file(folder)}')
        print(project.state_file(folder).read_text(), end='')
    if not value.current:
        print(f'{value.name} · No setup selected')
        return
    settings = project.current_settings(folder, value)
    print(f'{value.name} · {value.current}')
    milliseconds = settings.scrolling.horizontal_duration * 1000
    print(f'Horizontal scroll time: {milliseconds:g} ms')


def preview_target(folder: Path, value: project.Project) -> models.Target:
    from ..emulator.cli import bundled_profile, export_profile, load_target

    bundled = bundled_profile(value.controller)
    if bundled is not None:
        return load_target(bundled / 'target.toml')
    _, target = export_profile(value.controller, folder / '.cntrl' / 'preview-target')
    return load_target(target)
