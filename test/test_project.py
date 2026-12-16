"""Verify that project edits stay layered over their original source."""

from pathlib import Path

from cntrl.browser import project, project_history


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
