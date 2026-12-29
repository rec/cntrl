"""Exercise the State web commands without opening a browser or contacting GitHub."""

import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile

import pytest
import tomlkit

from cntrl.browser import (
    cli,
    project,
    project_cli,
    project_songs,
    setup_bundle,
    source_archive,
)
from cntrl.emulator import web_demo, web_runtime, web_state
from cntrl.emulator.cli import profile_layouts


@pytest.fixture
def controller() -> str:
    return 'mc6-pro'


@pytest.fixture
def show(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, controller: str) -> Path:
    folder = tmp_path / 'project'
    project.create(folder, 'Private project', controller)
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


def test_web_runtimes_match_firmware() -> None:
    firmware = web_runtime.firmware_digest(Path(__file__).resolve().parents[1])
    for path in profile_layouts().values():
        with ZipFile(path.with_suffix('.web.zip')) as archive:
            manifest = tomlkit.parse(archive.read('runtime.toml').decode())
            assert manifest['firmware'] == firmware, (
                'Rebuild with python -m cntrl.emulator.web_runtime'
            )


def test_missing_runtime_reports_package_error(
    show: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        web_demo, 'runtime_path', lambda layout: show / 'missing.web.zip'
    )
    with pytest.raises(SystemExit, match='Cannot load missing.web.zip'):
        invoke(monkeypatch, 'preview')


@pytest.mark.parametrize('controller', profile_layouts())
def test_preview_current_state(show: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def check(site: Path, name: str) -> None:
        assert name == 'some-name'
        page = site / name
        runtime = next((site / 'assets').iterdir())
        html = (page / 'index.html').read_text()
        assert f'href="../assets/{runtime.name}/demo.css"' in html
        assert (runtime / 'emulator.wasm').read_bytes().startswith(b'\0asm')
        assert (runtime / 'emulator.data').stat().st_size
        assert (runtime / 'font-licenses').is_dir()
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
    runtime = git('ls-tree', '--name-only', 'gh-pages:try/assets').decode().strip()
    wasm = git('show', f'gh-pages:try/assets/{runtime}/emulator.wasm')
    assert wasm.startswith(b'\0asm')
    assert project.load(show).current == 'Late'
    revision = git('rev-parse', 'gh-pages')
    invoke(monkeypatch, 'publish', 'other.toml')
    assert git('rev-parse', 'gh-pages') == revision


def test_reject_reserved_page(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(SystemExit, match='reserved'):
        invoke(monkeypatch, 'publish', 'assets.toml')
