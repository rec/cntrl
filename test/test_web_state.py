"""Exercise the State web commands without opening a browser or contacting GitHub."""

import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

from cntrl.browser import (
    cli,
    project,
    project_cli,
    project_songs,
    setup_bundle,
    source_archive,
)
from cntrl.emulator import web_demo, web_state


@pytest.fixture
def show(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / 'project'
    project.create(folder, 'Private project', 'mc6-pro')
    project.add_setup(folder, 'Early')
    project.add_setup(folder, 'Late')
    target = project_cli.preview_target(folder, project.load(folder))
    project_songs.add_song(folder, 'Intro', ['Piano'], target)
    project_songs.add_setlist(folder, 'Main', ['Intro'], target)
    project.edit_field(
        folder, project.Section.device, 'name_and_contact', '"private-contact"'
    )
    project.edit_field(folder, project.Section.device, 'language', '"fr"')
    project.state_file(folder).rename(folder / 'state/some-name.toml')
    (folder / 'state/file.txt').write_text('state/some-name.toml')
    monkeypatch.chdir(folder)
    return folder


def invoke(monkeypatch: pytest.MonkeyPatch, *args: str) -> None:
    monkeypatch.setattr(sys, 'argv', ['cntrl', 'project', *args])
    cli.main()


@pytest.fixture
def runtime(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cached = tmp_path / 'runtime'
    cached.mkdir()
    (cached / 'emulator.wasm').write_bytes(b'wasm')
    monkeypatch.setattr(web_demo, 'build_runtime', Mock(return_value=cached))


def test_preview_current_state(
    show: Path, runtime: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    def check(site: Path, name: str) -> None:
        assert name == 'some-name'
        page = site / name
        assert 'href="../assets/runtime/demo.css"' in (page / 'index.html').read_text()
        data = next((page / 'data').iterdir()) / 'files/demo'
        setups = setup_bundle.unpack((data / 'setup.bin').read_bytes())
        assert list(setups) == ['Early', 'Late']
        assert all(source_archive.identifier(d) is None for d in setups.values())
        storage = data / 'session/cntrl'
        assert (storage / 'selection/0.bin').read_bytes()[8:13] == b'Late\0'
        library = (storage / 'songs/0.bin').read_bytes()
        assert b'Intro' in library and b'Main' in library
        assert b'fr\0' in (storage / 'global/0.bin').read_bytes()
        for path in site.rglob('*'):
            if path.is_file():
                assert path.suffix != '.toml'
                assert b'private-contact' not in path.read_bytes()

    monkeypatch.setattr(web_state, 'preview', check)
    invoke(monkeypatch, 'preview')


def test_publish_named_state_and_update_in_place(
    show: Path,
    runtime: None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    remote = show.parent / 'remote'
    remote.mkdir()
    for role in ['AUTHOR', 'COMMITTER']:
        monkeypatch.setenv(f'GIT_{role}_NAME', 'Test')
        monkeypatch.setenv(f'GIT_{role}_EMAIL', 'test@example.org')

    def git(*args: str) -> bytes:
        return subprocess.check_output(['git', *args], cwd=remote)

    git('init', '-b', 'gh-pages')
    (remote / 'try').mkdir()
    (remote / 'try/index.html').write_text('existing demo')
    git('add', 'try')
    git('commit', '-m', 'Existing site')
    git('switch', '-c', 'other')
    monkeypatch.setattr(web_state, 'REMOTE', str(remote))
    alternate = show / 'other.toml'
    alternate.write_bytes(project.state_file(show).read_bytes())
    invoke(monkeypatch, 'publish', 'other.toml')
    assert 'https://rec.github.io/cntrl/try/other/' in capsys.readouterr().out
    first = git('show', 'gh-pages:try/other/index.html')
    invoke(monkeypatch, 'publish')
    assert 'https://rec.github.io/cntrl/try/some-name/' in capsys.readouterr().out
    current = git('show', 'gh-pages:try/some-name/index.html')
    alternate.write_text(
        alternate.read_text().replace('current = "Late"', 'current = "Early"')
    )
    invoke(monkeypatch, 'publish', 'other.toml')
    assert git('show', 'gh-pages:try/other/index.html') != first
    assert git('show', 'gh-pages:try/some-name/index.html') == current
    assert git('show', 'gh-pages:try/index.html') == b'existing demo'
    assert git('show', 'gh-pages:try/assets/runtime/emulator.wasm') == b'wasm'
    assert project.load(show).current == 'Late'
    revision = git('rev-parse', 'gh-pages')
    invoke(monkeypatch, 'publish', 'other.toml')
    assert git('rev-parse', 'gh-pages') == revision


def test_reject_reserved_page(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(SystemExit, match='reserved'):
        invoke(monkeypatch, 'publish', 'assets.toml')
