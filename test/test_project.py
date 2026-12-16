"""Verify that project edits stay layered over their original source."""

from pathlib import Path
from unittest.mock import Mock

import pytest

from cntrl.browser import (
    backups,
    device_settings,
    project,
    project_history,
    project_songs,
    project_sync,
    setup_sync,
    songs,
)
from cntrl.browser.setup_compiler import compile_inputs
from cntrl.browser.setup_sync_store import Change, Choice, Review, Value, digest
from cntrl.firmware.distribution import controller_directory


@pytest.mark.parametrize(
    ('on_pedal', 'state'),
    [
        (b'previous bundle', project_sync.UploadState.unchanged),
        (b'prepared bundle', project_sync.UploadState.verified),
        (b'unexpected bundle', project_sync.UploadState.changed),
    ],
)
def test_interrupted_setup_copy_checks_the_pedal_before_finishing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    on_pedal: bytes,
    state: project_sync.UploadState,
) -> None:
    snapshot = tmp_path / 'upload-example' / 'uploaded'
    snapshot.mkdir(parents=True)
    (snapshot.parent / 'bundle.before').write_bytes(b'previous bundle')
    pending = project_sync.PendingUpload(
        controller='mc6-pro',
        name='default',
        snapshot=snapshot,
        uploaded=['default'],
        checksum=digest(b'prepared bundle'),
    )
    finish = Mock()
    monkeypatch.setattr(setup_sync, 'finish_upload', finish)
    client = Mock()
    client.request.return_value = 'CNTRL STATUS model=mc6-pro'
    client.download_bundle.return_value = on_pedal
    assert pending.check(client) == state
    if state == project_sync.UploadState.verified:
        finish.assert_called_once_with(client, snapshot, ['default'])
    else:
        finish.assert_not_called()


@pytest.mark.parametrize('inherit', [False, True])
def test_pedal_review_saves_a_brightness_edit_without_changing_the_source(
    tmp_path: Path, inherit: bool
) -> None:
    source = tmp_path / 'original.toml'
    original = 'brightness = 145\n'
    source.write_text(original)
    value = project.create(
        tmp_path, 'Rehearsal', 'mc6-pro', sources=[Path(source.name)]
    )
    target = controller_directory(value.controller) / 'target.toml'
    inputs, overrides = project.source_inputs(tmp_path, value, target)
    host = compile_inputs(inputs, overrides=overrides).setups['default']
    raw = setup_sync.canonical(host)
    brightness = Value(present=True, value=raw['brightness'])
    change = Change(
        setup='default',
        path=['brightness'],
        base=brightness,
        host=brightness,
        pedal=Value(present=True, value=83),
        choice=Choice.pedal,
        setting_override='inherit' if inherit else 'set',
        setting_field=0,
    )
    review = Review(
        root=tmp_path,
        recipe=inputs,
        baseline='',
        sources=[],
        host={'default': digest(host)},
        pedal={},
        changes=[change],
    )
    manifest = tmp_path / project.PROJECT_FILE
    files = project_sync.project_documents(tmp_path, value, 'default', review)
    manifest.write_bytes(files[manifest])
    assert source.read_text() == original
    value = project.load(tmp_path)
    inputs, overrides = project.source_inputs(tmp_path, value, target)
    edited = compile_inputs(inputs, overrides=overrides).setups['default']
    assert bool(device_settings.override_mask(edited) & 1) is (not inherit)
    assert project.current_settings(tmp_path, value).brightness == (
        192 if inherit else 83
    )
    promoted = tmp_path / 'setup' / 'adjustments.toml'
    project.promote_changes(tmp_path, value.current, promoted)
    value = project.load(tmp_path)
    assert project.current_settings(tmp_path, value).brightness == (
        192 if inherit else 83
    )


def test_project_undo_and_save_to_file_preserve_the_original_source(
    tmp_path: Path,
) -> None:
    source = tmp_path / 'my=setup.toml'
    original = '[scrolling]\nhorizontal_duration = "75 ms"\n'
    source.write_text(original)
    value = project.create(
        tmp_path, 'Rehearsal', 'mc6-pro', sources=[Path(source.name)]
    )
    key = value.current
    manifest = Path(project.PROJECT_FILE)
    project_history.record(
        tmp_path, 'Create default setup', [manifest, Path(source.name)]
    )
    value = project.set_scroll_duration(tmp_path, key, '250 ms')
    project_history.record(tmp_path, 'Set scroll time to 250 ms', [manifest])
    assert (
        project.current_settings(tmp_path, value).scrolling.horizontal_duration == 0.25
    )
    current = value.setups[key]
    original_setup, subject = project_history.prior_setup(tmp_path, key, current)
    assert subject == 'Create default setup'
    undone = project.save_changes(
        tmp_path, key, original_setup.changes, previous=current
    )
    assert (
        project.current_settings(tmp_path, undone).scrolling.horizontal_duration
        == 0.075
    )
    project.set_scroll_duration(tmp_path, key, '300 ms')
    destination = tmp_path / 'setup' / 'scrolling.toml'
    project.promote_changes(tmp_path, key, destination)
    promoted = project.load(tmp_path)
    assert not promoted.setups[key].changes
    assert promoted.setups[key].sources[-1] == destination.relative_to(tmp_path)
    assert (
        project.current_settings(tmp_path, promoted).scrolling.horizontal_duration
        == 0.3
    )
    assert source.read_text() == original


def test_project_song_library_compiles_for_preview_and_pedal(tmp_path: Path) -> None:
    project.create(tmp_path, 'Rehearsal', 'mc6-pro')
    target = backups.read_target(controller_directory('mc6-pro') / 'target.toml')
    project_songs.add_song(tmp_path, 'First Light', ['Piano', 'Flute', 'Piano'], target)
    project_songs.add_setlist(tmp_path, 'Evening', ['First Light'], target)
    storage = tmp_path / 'preview'
    (storage / 'cntrl').mkdir(parents=True)
    record = project_songs.prepare(tmp_path, target, storage)
    assert record is not None
    assert record.startswith(b'CSG8') and record.endswith(b'DONE')
    library = songs.decode(record[24:-4])
    assert len(library.songs[0].patches) == 3
    assert library.setlists[0].songs == ['First Light']


def test_project_reviews_file_edits_before_promoting_changes(tmp_path: Path) -> None:
    source = tmp_path / 'show.toml'
    source.write_text('[scrolling]\nhorizontal_duration = "75 ms" # rehearsal\n')
    value = project.create(
        tmp_path, 'Rehearsal', 'mc6-pro', sources=[Path(source.name)]
    )
    key = value.current
    value = project.set_scroll_duration(tmp_path, key, '250 ms')
    source.write_text(source.read_text().replace('75 ms', '125 ms'))
    with pytest.raises(project.FileChanges) as caught:
        project.current_settings(tmp_path, value)
    field = 'scrolling.horizontal_duration'
    assert caught.value.values[field].value == 0.125
    value = project.resolve_file_changes(tmp_path, key, caught.value.values, set())
    assert (
        project.current_settings(tmp_path, value).scrolling.horizontal_duration == 0.25
    )
    assert project.source_consumers(tmp_path, source) == ['default']
    project.promote_into_source(tmp_path, key, source)
    promoted = project.load(tmp_path)
    assert not promoted.setups[key].changes
    assert (
        project.current_settings(tmp_path, promoted).scrolling.horizontal_duration
        == 0.25
    )
    assert '# rehearsal' in source.read_text()
