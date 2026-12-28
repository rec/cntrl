"""Build the same playable State for localhost and CNTRL's Pages branch."""

import os
import re
import struct
import subprocess
import webbrowser
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from shutil import which
from tempfile import TemporaryDirectory
from zlib import crc32

from ..browser import device_globals, project, project_copy, project_songs
from ..entrypoint import checkout
from . import cli, web_demo
from .backend import bind_target


def run(folder: Path, path: Path, *, publish: bool) -> None:
    name = path.stem
    if (
        path.suffix.lower() != '.toml'
        or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]*', name)
        or name.lower() in {'assets', 'data', 'demos', 'font-licenses'}
    ):
        raise project.ProjectError(
            f'{path.name}: choose a State filename like some-name.toml. '
            'Use letters, digits, hyphens and underscores. '
            'assets, data, demos and font-licenses are reserved.'
        )
    value = project.load(folder, state_path=path)
    settings = project.current_settings(folder, value)
    root = checkout() or Path(__file__).resolve().parents[2]
    if not (root / 'firmware/emulator/web/index.html').is_file():
        raise project.ProjectError('Run this command from a CNTRL source installation.')
    compiler = which('em++') or str(
        root
        / 'build/emsdk/upstream/emscripten'
        / ('em++.bat' if os.name == 'nt' else 'em++')
    )
    with TemporaryDirectory() as temporary:
        work = Path(temporary)
        site = work / 'site/try'
        options = web_demo.WebPage(
            output=site, title=f'CNTRL: {name}', source_root=root, emcc=compiler
        )
        layout, target_path = cli.resolve_profile(value.controller, work / 'profile')
        target = cli.load_target(target_path)
        bind_target(layout, target)
        prepared = project_copy.prepare(
            folder, value, target_path, include_sources=False
        )
        web_demo.write_page(
            options,
            site / name,
            layout,
            target,
            session_files(prepared),
            settings.program_scenes,
            'https://rec.github.io/cntrl/emulator/',
            cache=root / 'build/web-runtime',
        )
        if publish:
            publish_page(site, name)
            print(f'https://rec.github.io/cntrl/try/{name}/')
        else:
            preview(site, name)


def session_files(state: project_copy.Prepared) -> dict[str, bytes]:
    image = state.image
    preferences = image.preferences.model_copy(update={'name_and_contact': None})
    # Documents::read_selection reads a committed CSEL journal slot at boot.
    selection = struct.pack('<4sI64sI', b'CSEL', 1, image.selected.encode(), 0)
    files = {
        'selection/0.bin': selection + struct.pack('<I4s', crc32(selection), b'DONE'),
        'songs/0.bin': project_songs.journal(image.library),
        'global/0.bin': device_globals.journal(preferences),
        **{f'fonts/{k:08x}.cfont': v for k, v in state.fonts.items()},
        **{f'movies/{k:08x}.cnsa': v for k, v in state.movies.items()},
        **{f'midi/{k}': v for k, v in state.midi.items()},
    }
    return {'/demo/setup.bin': state.bundle} | {
        f'/demo/session/cntrl/{k}': v for k, v in files.items()
    }


def preview(site: Path, name: str) -> None:
    handler = partial(SimpleHTTPRequestHandler, directory=str(site.parent))
    with ThreadingHTTPServer(('127.0.0.1', 0), handler) as server:
        url = f'http://127.0.0.1:{server.server_port}/try/{name}/'
        print(f'{url}  (Ctrl-C to stop)', flush=True)
        webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


def publish_page(site: Path, name: str) -> None:
    """Stage only this build, retaining other pages and immutable assets."""
    repo = site.parent / 'pages'
    subprocess.run(
        [
            'git',
            'clone',
            '--depth=1',
            '--filter=blob:none',
            '--branch',
            'gh-pages',
            '--no-checkout',
            REMOTE,
            str(repo),
        ],
        check=True,
    )
    # Populate the index without checking out or overwriting any public files.
    subprocess.run(['git', 'read-tree', 'HEAD'], cwd=repo, check=True)
    site.rename(repo / 'try')
    # Other pages exist only in the index. Leave those entries untouched.
    subprocess.run(
        ['git', 'add', '--ignore-removal', '--force', '--', 'try'],
        cwd=repo,
        check=True,
    )
    tree = subprocess.check_output(['git', 'write-tree'], cwd=repo)
    if tree == subprocess.check_output(['git', 'rev-parse', 'HEAD^{tree}'], cwd=repo):
        return
    subprocess.run(
        ['git', 'commit', '-m', f'Publish CNTRL State {name}'], cwd=repo, check=True
    )
    subprocess.run(['git', 'push', 'origin', 'HEAD:gh-pages'], cwd=repo, check=True)


REMOTE = 'git@github.com:rec/cntrl.git'
