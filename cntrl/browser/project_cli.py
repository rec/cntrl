"""Use the current folder's desktop project from a terminal."""

import sys
from pathlib import Path
from typing import Annotated

import tyro
from pydantic import BaseModel, Field

from ..file_lock import writer_lock
from ..firmware.distribution import controller_directory
from ..target_process import TargetAdapterError
from . import devices, models, project, project_copy, project_history, project_sync
from .setup_sync_store import read_review, recover


class Create(BaseModel, frozen=True):
    """Create an empty project."""

    controller: Annotated[str, tyro.conf.Positional]
    folder: Path = Path('.')
    name: str = ''


class Copy(BaseModel, frozen=True):
    """Back up the pedal and replace its whole State after confirmation."""

    port: Path | None = None
    folder: Path = Path('.')


class WebState(BaseModel, frozen=True):
    state: Annotated[Path | None, tyro.conf.Positional] = Field(
        default=None,
        description='State file relative to the project. Omit for the current State.',
    )
    folder: Path = Path('.')


class Preview(WebState, frozen=True):
    """Open the current or named State in a local browser until Ctrl-C."""


class Publish(WebState, frozen=True):
    """Publish publicly on CNTRL's website, replacing the page with this filename."""


class Sync(BaseModel, frozen=True):
    """Review the pedal State, apply a review or recover an interrupted apply."""

    port: Path | None = None
    folder: Path = Path('.')
    apply: Path | None = None
    recover: Path | None = None
    """Restore the files and baseline recorded in an interrupted apply journal."""


class SaveChanges(BaseModel, frozen=True):
    """Move the active setup's edits into a source file."""

    file: Annotated[Path, tyro.conf.Positional]
    folder: Path = Path('.')
    existing: bool = False


class ProjectCLI(BaseModel, frozen=True):
    """Manage the current pedal state in a project folder."""

    command: (
        Annotated[Create, tyro.conf.subcommand(name='create')]
        | Annotated[Copy, tyro.conf.subcommand(name='copy')]
        | Annotated[Preview, tyro.conf.subcommand(name='preview')]
        | Annotated[Publish, tyro.conf.subcommand(name='publish')]
        | Annotated[Sync, tyro.conf.subcommand(name='sync')]
        | Annotated[SaveChanges, tyro.conf.subcommand(name='save-changes')]
    )


def run(
    command: Create | Copy | Sync | SaveChanges | Preview | Publish,
) -> None:
    folder = command.folder.resolve()
    if isinstance(command, Sync) and command.recover is not None:
        if command.apply is not None or command.port is not None:
            raise project.ProjectError(
                '--recover uses the journal. Omit --apply and --port.'
            )
        path = (folder / command.recover).resolve()
        project_folder = path.parent.parent.parent
        if project.sync_root(project_folder) == path.parent:
            with writer_lock(project_folder / '.cntrl', operation='recover State'):
                recover(path)
        else:
            recover(path)
        return
    if isinstance(command, (Preview, Publish)):
        from ..emulator import web_state

        path = (
            project.state_file(folder)
            if command.state is None
            else folder / command.state
        )
        try:
            web_state.run(folder, path, publish=isinstance(command, Publish))
        except OSError as error:
            raise project.ProjectError(str(error)) from error
        return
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
    elif isinstance(command, Copy):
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
    try:
        target = controller_directory(value.controller) / 'target.toml'
    except TargetAdapterError:
        # Some preview controllers have no physical firmware distribution.
        _, target = export_profile(
            value.controller, folder / '.cntrl' / 'preview-target'
        )
    return load_target(target)


def confirm(message: str) -> bool:
    print(message, file=sys.stderr)
    print(
        'Type COPY to confirm all replacements and removals > ',
        end='',
        file=sys.stderr,
        flush=True,
    )
    try:
        return input('').strip() == 'COPY'
    except EOFError:
        return False
