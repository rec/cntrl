"""First-install gates and device-free preparation of packaged firmware."""

import hashlib
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import pytest
import tomlkit

from cntrl.firmware import distribution
from cntrl.maker.morningstar.mc import firmware_upload, flash_target, release
from cntrl.patch_chooser import compiler_inputs, transport
from cntrl.patch_chooser.setup_sync_store import write_record


@pytest.fixture(autouse=True)
def isolate_flash_lock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(flash_target, 'FLASH_LOCK_DIRECTORY', tmp_path / 'flash-lock')


def test_concurrent_flash_stops_before_preparation_and_failure_releases_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = flash_target.Flash(directory=tmp_path / 'first', serial='123')
    second = flash_target.Flash(directory=tmp_path / 'second', serial='456')

    def prepare(resources: Path, directory: Path, *, image_path: Path) -> None:
        if directory == first.directory:
            with pytest.raises(flash_target.FlashError, match='flash is in progress'):
                flash_target.run(second)
        raise ValueError('test preparation failure')

    mocked_prepare = Mock(side_effect=prepare)
    monkeypatch.setattr(release, 'prepare', mocked_prepare)
    with pytest.raises(ValueError, match='test preparation failure'):
        flash_target.run(first)
    mocked_prepare.assert_called_once()
    assert not second.directory.exists()
    with pytest.raises(ValueError, match='test preparation failure'):
        flash_target.run(second)
    assert mocked_prepare.call_count == 2


@pytest.mark.parametrize(
    'options',
    [
        {'first_install': True},
        {'first_install': True, 'serial': '12345', 'stock_version': 'old'},
        {'stock_version': '3.14.0'},
    ],
)
def test_first_install_requires_explicit_supported_stock_and_backup(
    options: dict[str, object], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prepare = Mock()
    monkeypatch.setattr(release, 'prepare', prepare)
    with pytest.raises(ValueError):
        flash_target.run(
            flash_target.Flash.model_validate(
                {'directory': tmp_path / 'install', **options}
            )
        )
    prepare.assert_not_called()


def test_installation_refuses_to_overwrite_previous_evidence(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match='preserve previous evidence'):
        flash_target.run(flash_target.Flash(directory=tmp_path, prepare_only=True))


@pytest.mark.parametrize(
    'first_install, success_at, stock_at, recovery_status, error, recover',
    [
        (True, 1, None, '', '', False),
        (True, 6, None, '', '', False),
        (True, None, 2, '', 'Morningstar stock 3.14.0 was restored', False),
        (True, None, 1, 'late-stock-error', 'Check its version on the pedal', False),
        (True, None, None, '', 'internal PROGRAM button', False),
        (False, 6, None, '', '', False),
        (False, 1, None, ' model=mc6-pro git=123abcd', '', False),
        (False, 1, None, 'legacy', '', False),
        (False, None, None, '', 'could not verify the firmware update', False),
        (False, 1, None, '', '', True),
        (False, 2, None, 'missing-board', '', False),
        (False, None, None, '', 'could not verify the firmware update', True),
    ],
)
def test_flash_recovers_silently_and_rolls_back_only_first_installs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    first_install: bool,
    success_at: int | None,
    stock_at: int | None,
    recovery_status: str,
    error: str,
    recover: bool,
) -> None:
    destination = tmp_path / 'install'
    history = tmp_path / 'flash-record.md'
    editor_backup = tmp_path / 'banks'
    editor_backup.write_bytes(b'editor backup')
    stock = tmp_path / release.STOCK.filename
    uploads: list[firmware_upload.Upload] = []
    prepared_images: list[Path] = []
    image_bytes = b'combined firmware'
    image_sha256 = hashlib.sha256(image_bytes).hexdigest()
    manifest = Mock(
        controller='mc6-pro',
        source_commit='123abcd' + '0' * 33,
        stock=release.STOCK,
        target='target.toml',
        files={},
    )

    def prepare(
        resources: Path, directory: Path, *, image_path: Path
    ) -> distribution.Manifest:
        directory.mkdir()
        image_path.write_bytes(image_bytes)
        prepared_images.append(image_path)
        return manifest

    target_file = Path(release.__file__).with_name('patch-chooser-target.json')
    monkeypatch.setattr(release, 'prepare', prepare)
    stock_image = Mock(return_value=stock)
    monkeypatch.setattr(release, 'stock_image', stock_image)
    monkeypatch.setattr(
        flash_target.data_files,
        'load_target',
        Mock(return_value=compiler_inputs.read_document(target_file)),
    )
    monkeypatch.setattr(firmware_upload, 'CACHE_DIRECTORY', tmp_path)
    updater = tmp_path / 'tycmd'
    updater.write_bytes(b'qualified updater')
    updater_path = Mock(return_value=updater)
    monkeypatch.setattr(firmware_upload, 'updater_path', updater_path)
    monkeypatch.setattr(firmware_upload, 'stock_board', Mock())
    monkeypatch.setattr(
        firmware_upload, 'request_stock_bootloader', Mock(return_value=True)
    )
    monkeypatch.setattr(flash_target, 'wait_halfkay', Mock(return_value=True))
    port = Path('pedal-port')
    halfkay = firmware_upload.Board(
        tag='12345-Teensy',
        serial='12345',
        description='HalfKay',
        model='Teensy 4.1',
        capabilities=['upload'],
    )
    restored_at = None if stock_at is None else 6 + stock_at

    def upload(
        request: firmware_upload.Upload,
    ) -> firmware_upload.UploadResult:
        assert request.serial == '12345'
        if request.image != stock:
            assert request.image.read_bytes() == image_bytes
            assert request.sha256 == image_sha256
        uploads.append(request)
        if recovery_status == 'missing-board' and len(uploads) == 1:
            return firmware_upload.UploadResult(returncode=1, output='Missing HalfKay')
        return firmware_upload.UploadResult(
            returncode=0
            if (len(uploads) == restored_at and recovery_status != 'late-stock-error')
            or recovery_status == 'legacy'
            else 1,
            output='I/O error while writing',
            attempt=firmware_upload.FlashAttempt(id=uuid4(), record=history),
        )

    def list_boards() -> list[firmware_upload.Board]:
        if len(uploads) == restored_at:
            return [halfkay.model_copy(update={'description': 'Morningstar MC6 Pro'})]
        return [halfkay]

    monkeypatch.setattr(firmware_upload, 'upload_image', upload)
    monkeypatch.setattr(firmware_upload, 'list_boards', list_boards)
    monkeypatch.setattr(
        flash_target.devices,
        'connected',
        lambda: (
            [flash_target.devices.Device(port=port, serial='12345', name='cntrl')]
            if len(uploads) == success_at or (not first_install and not uploads)
            else []
        ),
    )
    ready_status = 'CNTRL READY 48 10 deadbeef model=mc6-pro git=123abcd'
    status = Mock(return_value=ready_status)
    if recovery_status == 'legacy' or recovery_status.startswith(' model='):
        fields = '' if recovery_status == 'legacy' else recovery_status
        status.side_effect = [
            transport.UsbReplyError('CNTRL ERROR deployment-recovery' + fields),
            ready_status,
        ]
    monkeypatch.setattr(transport, 'device_status', status)
    monkeypatch.setattr(firmware_upload, 'request_bootloader', Mock())
    monkeypatch.setattr(flash_target, 'wait_disconnected', Mock())

    def backup(path: Path, port: Path, connection: object) -> None:
        path.mkdir()
        (path / 'status.txt').write_text(ready_status)

    monkeypatch.setattr(flash_target.backups, 'backup_pedal', backup)
    restore = destination / 'restore'
    prepare_restore = Mock(return_value=restore)
    monkeypatch.setattr(flash_target.backups, 'prepare_restore', prepare_restore)
    restore_setups = Mock()
    monkeypatch.setattr(flash_target.backups, 'restore_setups', restore_setups)
    verify = Mock()
    monkeypatch.setattr(flash_target.backups, 'verify_after_flashing', verify)
    sleep = Mock()
    monkeypatch.setattr(flash_target.time, 'sleep', sleep)
    starter = Mock()
    monkeypatch.setattr(flash_target, 'install_starter', starter)
    previous = tmp_path / 'previous' if recover else None
    if previous is not None:
        previous.mkdir()
        write_record(
            previous / 'installation.toml',
            {
                'result': 'failed',
                'controller': 'mc6-pro',
                'serial': '12345',
                'backup': str(previous / 'before'),
            },
        )
    command = flash_target.Flash(
        directory=destination,
        first_install=first_install,
        recover_from=previous,
        serial='12345',
        stock_version=release.STOCK.version if first_install else None,
        editor_backup=editor_backup if first_install else None,
        port=None if first_install or recover else port,
    )
    if error:
        with pytest.raises(flash_target.FlashError, match=error) as failure:
            flash_target.run(command)
        if previous is not None:
            assert str(previous / 'before') in str(failure.value)
            assert f'--recover-from "{previous}"' in str(failure.value)
    else:
        flash_target.run(command)
        if first_install:
            starter.assert_called_once_with(destination, port)
    assert starter.call_count == int(first_install and not error)
    assert (
        restore_setups.call_count
        == verify.call_count
        == int(not first_install and not error)
    )
    assert stock_image.call_count == int(first_install)
    if previous is not None:
        prepare_restore.assert_called_once_with(
            previous / 'before',
            restore,
            flash_target.models.Target.model_validate(
                compiler_inputs.read_document(target_file)
            ),
            packaged_languages=destination / 'languages',
        )
    updater_path.assert_called_once_with(provision_missing=True)
    attempts = success_at or 6
    stock_attempts = (stock_at or 5) if first_install and not success_at else 0
    assert len(prepared_images) == 1
    image_path = prepared_images[0]
    assert [u.image for u in uploads] == (
        [image_path] * attempts + [stock] * stock_attempts
    )
    assert not image_path.is_relative_to(destination)
    assert not image_path.parent.exists()
    assert not (destination / 'firmware.hex').exists()
    receipt = tomlkit.parse((destination / 'installation.toml').read_text())
    assert receipt['image_sha256'] == image_sha256
    if not first_install:
        assert Path(receipt['backup']) == (previous or destination) / 'before'
    assert [u.sha256 for u in uploads[attempts:]] == [
        release.STOCK.sha256
    ] * stock_attempts
    delays = [0.1, 0.2, 0.3, 1, 2]
    assert [c.args[0] for c in sleep.call_args_list] == (
        delays[: attempts - 1] + delays[:stock_attempts]
    )
    entries = history.read_text()
    assert entries.count('### Reconnect ') == len(uploads) + (
        recovery_status == 'legacy'
    ) - (recovery_status == 'missing-board')
    assert ('Expected build running' in entries) == bool(success_at)
    assert ('Morningstar stock running' in entries) == bool(stock_at)
    assert 'I/O error' not in capsys.readouterr().out


def test_manifest_paths_and_hashes_match_committed_payload() -> None:
    resources = Path(release.__file__).with_name('distribution')
    if not resources.exists():
        pytest.skip('compiled resource commit follows implementation commit')
    manifest = distribution.read_manifest(resources)
    assert manifest.stock == release.STOCK
    assert manifest.controller == 'mc6-pro'
    assert not any(n.endswith('.hex') for n in manifest.files)


def test_starter_has_no_musical_actions() -> None:
    from cntrl.patch_chooser import compiler, data_files, models

    root = Path(release.__file__).parent
    errors: list[str] = []
    target = models.Target.model_validate(
        data_files.load_target(
            data_files.DataFile(
                name='target', paths=[root / 'patch-chooser-target.json']
            ),
            True,
            errors,
        )
    )
    assert not errors
    source = compiler_inputs.read_document(root / 'starter.toml')
    data = compiler.compile_show(source, {'profiles': []}, [], target)
    result = models.Setup.model_validate(
        compiler_inputs.read_document(root / 'starter.toml')
    )
    assert not result.patches and not result.instruments
    assert result.midi == {}
    assert not result.usb_device_midi and not result.usb_host_midi
    assert data
