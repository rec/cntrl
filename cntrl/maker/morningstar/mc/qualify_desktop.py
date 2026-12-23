"""Verify the desktop round trip on an explicitly selected MC Pro pedal."""

import sys
from pathlib import Path
from uuid import uuid4

import tyro
from pydantic import BaseModel, Field
from PySide6 import QtWidgets

from ....browser import (
    device_globals,
    devices,
    project,
    setup_bundle,
    setup_sync,
    transport,
    zip_backup,
)
from ....browser.setup_compiler import compile_inputs
from ....browser.setup_sync_store import Choice
from ....emulator.desktop import DesktopWindow
from ....firmware.distribution import controller_directory


class Options(BaseModel, frozen=True):
    port: Path | None = None
    workspace: Path = Field(description='New folder for the qualification records.')


class QualificationWindow(DesktopWindow):
    device: devices.Device

    def choose_pedal(self) -> devices.Device:
        return self.device

    def confirm(self, title: str, message: str) -> bool:
        return title in ('Copy to Pedal', 'Use on Pedal')


def run(options: Options) -> None:
    port = devices.select_port(options.port)
    workspace = options.workspace.resolve()
    workspace.mkdir(parents=True, exist_ok=False)
    with transport.SerialConnection(port) as connection:
        client = transport.SetupClient(connection)
        controller = zip_backup.controller(client.request('CNTRL STATUS'))
        if controller not in ('mc6-pro', 'mc8-pro'):
            raise ValueError(f'Unsupported controller {controller}.')
        previous = client.current()
        original = {}
        for entry in client.catalogue():
            print(f'Reading {entry.name}', flush=True)
            original[entry.name] = client.download(entry.name)
        if previous not in original:
            raise ValueError('Select a working setup on the pedal before qualifying.')
        globals_before = client.global_settings()
        bundle = client.download_bundle()
        if set(setup_bundle.unpack(bundle)) != set(original):
            raise ValueError('The current setup catalogue could not be backed up.')
    inventory = workspace / 'before'
    inventory.mkdir()
    (inventory / 'bundle.bin').write_bytes(bundle)
    (inventory / 'device-globals.toml').write_bytes(device_globals.dump(globals_before))
    for existing, data in original.items():
        (inventory / f'{existing}.setup.bin').write_bytes(data)
    print(f'Saved the setup collection and preferences at {inventory}', flush=True)

    folder = workspace / 'project'
    name = f'check-{uuid4().hex[:8]}'
    project.create(folder, 'Desktop qualification', controller)
    project.add_setup(folder, 'default')
    value = project.add_setup(folder, name, copy_current=True)
    assert name not in original
    application = QtWidgets.QApplication(
        ['CNTRL qualification', '-platform', 'offscreen']
    )
    window = QualificationWindow(workspace / 'desktop.toml', Path.cwd())
    window.device = devices.Device(port=port, name=controller)
    window.open_project(folder)
    try:
        window.copy_to_pedal()
        with transport.SerialConnection(port) as connection:
            client = transport.SetupClient(connection)
            if client.current() != name:
                raise ValueError(window.statusBar().currentMessage())
            print(f'Copied, verified and selected {name}', flush=True)
            target = controller_directory(controller) / 'target.toml'
            revision = project.with_changes(
                folder, value, value.current, {'brightness': 150}, removed=[]
            )
            inputs, overrides = project.source_inputs(folder, revision, target)
            edited = compile_inputs(inputs, overrides=overrides).setups[name]
            client.copy(name, edited, overwrite=True)
            client.ok('CNTRL SETUP FINISH')
        project.save_changes(folder, value.current, {'brightness': 175})
        window.get_pedal_changes()
        review = window.pedal_review
        if review is None or Choice.unresolved not in review.choices():
            raise ValueError(
                f'Expected a brightness conflict. {window.statusBar().currentMessage()}'
            )
        for choice in review.selections:
            if choice.currentData() == Choice.unresolved.value:
                choice.setCurrentIndex(choice.findData(Choice.pedal.value))
        review.apply.click()
        if project.current_settings(folder, project.load(folder)).brightness != 150:
            raise ValueError(
                f'The review was not applied. {window.statusBar().currentMessage()}'
            )
        print(
            'Reviewed the conflicting brightness edits and kept the pedal value.',
            flush=True,
        )
    finally:
        window.close()
        with transport.SerialConnection(port) as connection:
            client = transport.SetupClient(connection)
            if client.current() != previous:
                client.select(previous)
            if name in {e.name for e in client.catalogue()}:
                client.delete([name])
                client.ok('CNTRL SETUP FINISH')
            if client.global_settings() != globals_before:
                client.replace_globals(globals_before)
            if (
                client.current() != previous
                or client.global_settings() != globals_before
                or {e.name for e in client.catalogue()} != set(original)
                or any(
                    not setup_sync.same_saved_setup(data, client.download(n))
                    for n, data in original.items()
                )
            ):
                raise ValueError(
                    f'Could not verify the restored inventory. Backup {inventory}'
                )
            print(
                f'Restored {previous} and verified the original pedal setups.',
                flush=True,
            )
        application.quit()


def main() -> None:
    try:
        run(tyro.cli(Options))
    except (OSError, ValueError) as error:
        sys.exit(str(error))


if __name__ == '__main__':
    main()
