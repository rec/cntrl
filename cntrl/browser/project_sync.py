"""Review pedal edits without rewriting a project's original source files."""

from enum import StrEnum, auto
from pathlib import Path
from typing import cast

import tomlkit
from pydantic import BaseModel, JsonValue

from ..file_lock import writer_lock
from ..firmware.distribution import controller_directory
from . import device_globals, project, setup_sync, transport, zip_backup
from .setup_compiler import compile_inputs
from .setup_sync_sources import apply_change, assign, lookup
from .setup_sync_store import (
    Choice,
    Review,
    SyncError,
    digest,
    parse_record,
    publish,
    read_review,
    read_sync_file,
    write_record,
)


class UploadState(StrEnum):
    verified = auto()
    unchanged = auto()
    changed = auto()


class PendingUpload(BaseModel, frozen=True):
    controller: str
    name: str
    snapshot: Path
    uploaded: list[str]
    checksum: str

    def check(self, client: transport.SetupClient) -> UploadState:
        with writer_lock(self.snapshot.parent.parent, operation='verify setup copy'):
            if zip_backup.controller(client.request('CNTRL STATUS')) != self.controller:
                raise SyncError('This is a different pedal model.')
            current = digest(client.download_bundle())
            if current == self.checksum:
                setup_sync.finish_upload(client, self.snapshot, self.uploaded)
                return UploadState.verified
            before = self.snapshot.parent / 'bundle.before'
            if current == digest(read_sync_file(before) if before.exists() else b''):
                return UploadState.unchanged
            return UploadState.changed


class DifferentSetup(project.ProjectError):
    def __init__(self, name: str) -> None:
        super().__init__(f'The pedal is playing {name}.')
        self.name = name


def preview(folder: Path, port: Path) -> Path:
    folder = folder.resolve()
    value = project.load(folder)
    project.current_settings(folder, value)
    manifest = folder / project.PROJECT_FILE
    target = controller_directory(value.controller) / 'target.toml'
    inputs, overrides = project.source_inputs(folder, value, target)
    with transport.SerialConnection(port) as connection:
        client = transport.SetupClient(connection)
        check_controller(value, client)
        selected = client.current()
        if selected != value.setups[value.current].name:
            raise DifferentSetup(selected)
        return setup_sync.preview(
            inputs, client, overrides=overrides, project_file=manifest
        )


def apply(folder: Path, report: Path, port: Path, choices: list[Choice]) -> list[Path]:
    folder = folder.resolve()
    original = read_review(report)
    if folder / project.PROJECT_FILE not in {s.file for s in original.sources}:
        raise SyncError('This review belongs to a different project.')
    review = original.model_copy(
        update={
            'changes': [
                change.model_copy(update={'choice': choice})
                for change, choice in zip(original.changes, choices, strict=True)
            ]
        }
    )
    with (
        writer_lock(folder / '.cntrl', operation='save pedal changes'),
        writer_lock(review.root, operation='setup sync operation'),
    ):
        setup_sync.validate_review(report, review)
        value = project.load(folder)
        name = value.setups[value.current].name
        if set(review.host) != {name}:
            raise SyncError(
                'The selected project setup changed. Get pedal changes again.'
            )
        with transport.SerialConnection(port) as connection:
            check_pedal(value, review, report, transport.SetupClient(connection))
        candidates = project_documents(folder, value, name, review)
        publish(report, review, candidates)
        write_record(report, review.model_dump(mode='json', exclude_none=True))
    return [path.relative_to(folder) for path in candidates]


def project_documents(
    folder: Path, value: project.Project, name: str, review: Review
) -> dict[Path, bytes]:
    setup = value.setups[value.current]
    target = controller_directory(value.controller) / 'target.toml'
    inputs, overrides = project.source_inputs(folder, value, target)
    host = compile_inputs(inputs, overrides=overrides).setups[name]
    if digest(host) != review.host[name]:
        raise SyncError('The computer setup changed. Get pedal changes again.')
    expected = setup_sync.canonical(host)
    settings = project.current_settings(folder, value).model_dump(
        mode='json', exclude_unset=True
    )
    changes = dict(setup.changes)
    overlay = folder / 'device-globals.toml'
    preferences = None
    for edit in review.changes:
        if edit.choice != Choice.pedal:
            continue
        if edit.scope == 'device-global':
            if preferences is None:
                preferences = (
                    parse_record(overlay, read_sync_file(overlay))
                    if overlay.exists()
                    else tomlkit.document()
                )
            apply_change(preferences, edit)
            continue
        if (
            len(edit.path) < 2
            or not all(isinstance(part, str) for part in edit.path[:2])
            or not edit.pedal.present
            or edit.setting_override == 'inherit'
        ):
            raise SyncError(f'Edit {edit.path} requires placement in a setup source.')
        assign(settings, edit.path, edit.pedal)
        assign(expected, edit.path, edit.pedal)
        section = edit.path[:2]
        changes['.'.join(str(part) for part in section)] = cast(
            JsonValue, lookup(settings, section).value
        )
    candidate = project.with_changes(folder, value, value.current, changes)
    sources, overrides = project.source_inputs(folder, candidate, target)
    compiled = compile_inputs(sources, overrides=overrides).setups[name]
    if setup_sync.canonical(compiled) != expected:
        raise SyncError('The computer could not reproduce the selected pedal edits.')
    project_file = folder / project.PROJECT_FILE
    files = {project_file: tomlkit.dumps(candidate.model_dump(mode='json')).encode()}
    if preferences is not None:
        data = tomlkit.dumps(preferences).encode()
        device_globals.load(data)
        files[overlay] = data
    return files


def check_controller(value: project.Project, client: transport.SetupClient) -> None:
    live = zip_backup.controller(client.request('CNTRL STATUS'))
    if live != value.controller:
        raise SyncError(f'This project is for {value.controller}. The pedal is {live}.')


def check_pedal(
    value: project.Project,
    review: Review,
    report: Path,
    client: transport.SetupClient,
) -> None:
    check_controller(value, client)
    for name, checksum in review.pedal.items():
        if digest(client.download(name)) != checksum:
            raise SyncError(
                f'{name} has changed on the pedal. Get pedal changes again.'
            )
    if review.global_snapshot is not None:
        captured = device_globals.capture(client)
        if captured is None or device_globals.dump(captured) != read_sync_file(
            report.parent / 'device-globals.toml'
        ):
            raise SyncError('The pedal preferences changed. Get pedal changes again.')
