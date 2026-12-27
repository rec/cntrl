"""Exercise the Python sender against the real C++ receiver through a PTY."""

import struct
import sys
from collections.abc import Iterator
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING
from unittest.mock import Mock
from zlib import crc32

import pytest
import tomlkit
from native_peer import NativePeer

from cntrl.browser import (
    binary_format,
    cli,
    compiler,
    compiler_errors,
    compiler_inputs,
    compiler_wire,
    data_files,
    device_globals,
    device_settings,
    devices,
    global_overlay,
    midi_assets,
    models,
    project,
    project_songs,
    project_sync,
    resolved,
    setup_sync,
    setup_sync_store,
    source_archive,
    transport,
)
from cntrl.browser.setup_compiler import compile_inputs
from cntrl.firmware import distribution, native_tests

if TYPE_CHECKING:
    from pytest_regressions.file_regression import FileRegressionFixture


@pytest.fixture(scope='module', params=[1024, 4096])
def usb_block_size(request: pytest.FixtureRequest) -> int:
    return int(request.param)


@pytest.fixture(scope='module')
def peer(tmp_path_factory: pytest.TempPathFactory, usb_block_size: int) -> Path:
    executable = tmp_path_factory.mktemp('document-peer') / 'peer'
    native_tests.compile_native(
        [
            'c++',
            '-std=c++17',
            f'-DCNTRL_USB_BLOCK_SIZE={usb_block_size}',
            '-Wall',
            '-Wextra',
            '-Werror',
            f'-I{ROOT / "firmware/include"}',
            str(ROOT / 'firmware/test/document_server.cpp'),
            '-o',
            str(executable),
        ],
        check=True,
    )
    return executable


@pytest.fixture(scope='module')
def bundle_peer() -> Iterator[Path]:
    with TemporaryDirectory(prefix='cntrl-bundle-peer-') as directory:
        executable = Path(directory) / 'peer'
        native_tests.compile_native(
            [
                'c++',
                '-std=c++17',
                '-Wall',
                '-Wextra',
                '-Werror',
                f'-I{ROOT / "firmware/include"}',
                str(ROOT / 'firmware/test/bundle_server.cpp'),
                '-o',
                str(executable),
            ],
            check=True,
        )
        yield executable


def test_named_setup_lifecycle_against_cpp_receiver(
    peer: Path, usb_block_size: int
) -> None:
    data = bytes.fromhex((ROOT / 'firmware/test/show.golden').read_text())
    with NativePeer([str(peer)]) as port:
        assert (
            transport.device_status(port)
            == f'CNTRL READY {compiler_wire.DOCUMENT_VERSION} 0 00000000'
        )
        with transport.SerialConnection(port) as connection:
            assert connection.usb_block_size == usb_block_size
            client = transport.SetupClient(connection)
            assert client.catalogue() == []
            assert client.current() == ''
            with pytest.raises(ValueError, match='rotation-failed'):
                client.ok('CNTRL SETUP FORWARD')
            client.ok('CNTRL TIME 1792843200')
            client.copy('Jazz + A=B', data, False)
            client.copy('Evening', data, False)
            assert client.current() == ''
            client.ok('CNTRL SETUP FINISH')
            assert client.current() == 'Evening'
            assert [e.name for e in client.catalogue()] == ['Evening', 'Jazz + A=B']
            assert all(e.modified == 1792843200 for e in client.catalogue())
            with pytest.raises(ValueError, match='setup-exists'):
                client.copy('Evening', data, False)
            with pytest.raises(ValueError, match='setup-exists'):
                client.copy('evening', data, True)
            client.copy('Evening', data, True)
            client.ok('CNTRL SETUP FORWARD')
            assert client.current() == 'Jazz + A=B'
            client.ok('CNTRL SETUP FORWARD')
            assert client.current() == 'Evening'
            client.ok('CNTRL SETUP BACKWARD')
            assert client.current() == 'Jazz + A=B'
            assert client.download('Jazz + A=B') == data
            client.delete(['Jazz + A=B', 'Evening'])
            assert client.current() == '' and client.catalogue() == []
            client.copy('Again', data, False)
            client.ok('CNTRL SETUP FINISH')
            assert client.current() == 'Again'
        assert (
            transport.device_status(port)
            == f'CNTRL READY {compiler_wire.DOCUMENT_VERSION} '
            f'{len(data)} {crc32(data):08x}'
        )


def test_cpp_receiver_rejects_corrupt_document(peer: Path) -> None:
    data = bytearray.fromhex((ROOT / 'firmware/test/show.golden').read_text())
    data[-1] ^= 1
    with NativePeer([str(peer)]) as port:
        with pytest.raises(ValueError, match='invalid-document'):
            with transport.SerialConnection(port) as connection:
                transport.SetupClient(connection).copy('Bad', bytes(data), False)
        assert (
            transport.device_status(port)
            == f'CNTRL READY {compiler_wire.DOCUMENT_VERSION} 0 00000000'
        )


def test_cpp_receiver_preserves_optional_records_and_rejects_required_ones(
    peer: Path,
) -> None:
    core = bytes.fromhex((ROOT / 'firmware/test/show.golden').read_text())
    document = binary_format.Document(
        kind=binary_format.Kind.setup,
        records=[
            binary_format.Record(tag=1, required=True, data=core),
            binary_format.Record(tag=500, data=b'future metadata'),
        ],
    )
    data = document.pack()
    with NativePeer([str(peer)]) as port:
        with transport.SerialConnection(port) as connection:
            client = transport.SetupClient(connection)
            client.copy('Extended', data, False)
            client.select('Extended')
            assert client.download('Extended') == data
            damaged = bytearray(data)
            struct.pack_into('<H', damaged, 28 + len(core) + 2, 1)
            struct.pack_into('<I', damaged, 16, 0)
            struct.pack_into('<I', damaged, 16, crc32(damaged))
            with pytest.raises(ValueError, match='required persistent record'):
                client.copy('Unsupported', bytes(damaged), False)
            assert (
                client.request(
                    f'CNTRL SETUP PUT {b"Unsupported".hex()} '
                    f'{len(damaged)} {crc32(damaged):08x} 0'
                )
                == 'CNTRL SEND'
            )
            connection.write(bytes(damaged), transport.Kind.setup)
            assert connection.line() == 'CNTRL ERROR invalid-document'
            assert client.download('Extended') == data


def test_large_setup_uses_the_shared_document_budget(peer: Path) -> None:
    target = models.Target.model_validate(
        compiler_inputs.read_document(ROOT / 'firmware/test/target.json')
    )

    def setup(size: int, value: int = 1) -> bytes:
        return compiler.compile_show(
            {
                'patches': {
                    str(i): {'data': [value] * size, 'output': 'din'} for i in range(2)
                }
            },
            {},
            [],
            target,
        )

    data = setup(40000)
    too_large_alongside_active = setup(60000)
    assert len(data) > 65536
    with NativePeer([str(peer)]) as port:
        with transport.SerialConnection(Path(port)) as connection:
            client = transport.SetupClient(connection)
            client.copy('Large', data, False)
            client.ok('CNTRL SETUP FINISH')
            assert client.download('Large') == data
            with pytest.raises(ValueError, match='document-memory'):
                client.copy('Larger', too_large_alongside_active, False)
            with pytest.raises(ValueError, match='history-failed'):
                client.copy('Large', setup(40000, 2), True)
            assert client.current() == 'Large'
            assert client.download('Large') == data


def test_portable_globals_bootstrap_the_native_runtime_journal(
    bundle_peer: Path, tmp_path: Path
) -> None:
    values = {0: 80, 1: 30, 9: 1}
    overlay = global_overlay.Overlay(
        values=values,
        startup_set='Friday Show',
        name_and_contact='Éloïse\nowner@example.org',
    )
    folder = tmp_path / 'cntrl/global'
    folder.mkdir(parents=True)
    (folder / '0.bin').write_bytes(device_globals.journal(overlay))
    with (
        NativePeer([str(bundle_peer), str(tmp_path)]) as port,
        transport.SerialConnection(Path(port)) as connection,
    ):
        client = transport.SetupClient(connection)
        assert client.global_settings() == overlay
        client.clear_global(9)
        client.replace_globals(
            global_overlay.Overlay(values={0: 80, 1: 30}, startup_set='Saturday Show')
        )
        client.set_name_and_contact('Éloïse\n555-0101')
    with (
        NativePeer([str(bundle_peer), str(tmp_path)]) as port,
        transport.SerialConnection(Path(port)) as connection,
    ):
        assert transport.SetupClient(
            connection
        ).global_settings() == global_overlay.Overlay(
            values={0: 80, 1: 30},
            startup_set='Saturday Show',
            name_and_contact='Éloïse\n555-0101',
        )


def test_device_globals_sync_and_recovery_preserve_compiled_defaults(
    bundle_peer: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cntrl.browser import global_config

    global_file = tmp_path / 'global.toml'
    global_file.write_text('brightness=160\n')
    monkeypatch.setattr(global_config, 'user_path', lambda: global_file)
    source = tmp_path / 'Show.toml'
    source.write_text('# Inherit the rig\n')
    locked = tmp_path / 'Locked.toml'
    locked.write_text('brightness=192\n')
    inputs = data_files.Sources(
        document=[f'Show={source}'], target=[str(ROOT / 'firmware/test/target.json')]
    )
    device = tmp_path / 'device'
    device.mkdir()
    with NativePeer([str(bundle_peer), str(device)]) as port:
        cli.run_setup(
            cli.SetupCopy(
                document=[*inputs.document, f'Locked={locked}'],
                target=inputs.target,
                port=Path(port),
            )
        )
        with transport.SerialConnection(Path(port)) as connection:
            client = transport.SetupClient(connection)
            before = {n: client.download(n) for n in ('Show', 'Locked')}
            client.set_global(0, 100)
            assert client.global_settings() == global_overlay.Overlay(values={0: 100})
            assert {n: client.download(n) for n in before} == before
            files = cli.download_files(client, list(before))
            overlays = [d for p, d in files.items() if p.name == 'device-globals.toml']
            assert overlays and all(
                device_globals.load(d) == global_overlay.Overlay(values={0: 100})
                for d in overlays
            )
            report = setup_sync.preview(inputs, client)
            review = setup_sync_store.Review.model_validate(
                tomlkit.parse(report.read_text()).unwrap()
            )
            assert len(review.changes) == 1
            change = review.changes[0]
            assert change.scope == 'device-global' and change.affects == ['Show']
            setup_sync.apply_review(report)
            overlay = tmp_path / 'device-globals.toml'
            assert device_globals.load(overlay.read_bytes()) == global_overlay.Overlay(
                values={0: 100}
            )
            assert source.read_text() == '# Inherit the rig\n'
            assert global_file.read_text() == 'brightness=160\n'
            client.clear_global(0)
            setup_sync.apply_review(setup_sync.preview(inputs, client))
            assert device_globals.load(overlay.read_bytes()) == global_overlay.Overlay()
            assert {n: client.download(n) for n in before} == before
        overlay.write_bytes(
            device_globals.dump(global_overlay.Overlay(values={0: 80, 1: 30}))
        )
        device_globals.run(
            device_globals.GlobalCLI(action='restore', file=overlay, port=Path(port))
        )
    with NativePeer([str(bundle_peer), str(device)]) as port:
        with transport.SerialConnection(Path(port)) as connection:
            assert transport.SetupClient(
                connection
            ).global_settings() == global_overlay.Overlay(values={0: 80, 1: 30})


@pytest.mark.parametrize('locale', ['fr', 'pt-PT'])
def test_language_installation_recovery_sync_and_restart_preserve_setup_sources(
    bundle_peer: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, locale: str
) -> None:
    from cntrl.browser import global_config

    defaults = tmp_path / 'global.toml'
    monkeypatch.setattr(global_config, 'user_path', lambda: defaults)
    source = tmp_path / 'Show.toml'
    source.write_text('# A language-independent setup\n')
    inputs = data_files.Sources(
        document=[f'Show={source}'], target=[str(ROOT / 'firmware/test/target.json')]
    )
    pack = (ROOT / f'cntrl/localization/packs/{locale}.bin').read_bytes()
    device = tmp_path / 'device'
    device.mkdir()
    with NativePeer([str(bundle_peer), str(device)]) as port:
        cli.run_setup(
            cli.SetupCopy(
                document=inputs.document, target=inputs.target, port=Path(port)
            )
        )
        with transport.SerialConnection(Path(port)) as connection:
            client = transport.SetupClient(connection)
            original = client.download('Show')
            client.copy_language(locale, pack)
            client.set_language(locale)
            assert client.global_settings().language == locale
            assert client.download_language(locale) == pack
            recovered = cli.download_files(client, ['Show'])
            assert recovered[Path(f'languages/{locale}.bin')] == pack
            assert any(
                p.parts[0] == 'sessions'
                and p.parts[-2:] == ('languages', f'{locale}.bin')
                for p in recovered
            )
            report = setup_sync.preview(inputs, client)
            review = setup_sync_store.Review.model_validate(
                tomlkit.parse(report.read_text()).unwrap()
            )
            assert len(review.changes) == 1
            assert review.changes[0].scope == 'device-global' and review.changes[
                0
            ].path == ['language']
            setup_sync.apply_review(report)
            overlay = tmp_path / 'device-globals.toml'
            assert device_globals.load(overlay.read_bytes()).language == locale
            assert source.read_text() == '# A language-independent setup\n'
            assert client.download('Show') == original
            (device / f'cntrl/languages/{locale}.bin').unlink()
            recovered = cli.download_files(client, ['Show'])
            assert Path(f'languages/{locale}.bin') not in recovered
            assert all(
                device_globals.load(d).language == locale
                for p, d in recovered.items()
                if p.name == 'device-globals.toml'
            )
            client.clear_language()
            setup_sync.apply_review(setup_sync.preview(inputs, client))
            assert device_globals.load(overlay.read_bytes()).language is None
            assert client.download('Show') == original
            client.copy_language(locale, pack)
            client.set_language(locale)
    (device / f'cntrl/languages/{locale}.bin').unlink()
    with (
        NativePeer([str(bundle_peer), str(device)]) as port,
        transport.SerialConnection(Path(port)) as connection,
    ):
        client = transport.SetupClient(connection)
        assert client.global_settings().language == locale
        client.copy_language(locale, pack)
        client.set_language(locale)
        client.clear_language()
        assert client.global_settings().language is None


def test_sync_preserves_mask_only_local_settings_edits_and_restored_inheritance(
    bundle_peer: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cntrl.browser import global_config

    defaults = tmp_path / 'global.toml'
    defaults.write_text('brightness=192\n')
    monkeypatch.setattr(global_config, 'user_path', lambda: defaults)
    source = tmp_path / 'Show.toml'
    source.write_text('# Inherit brightness\n')
    inputs = data_files.Sources(
        document=[f'Show={source}'], target=[str(ROOT / 'firmware/test/target.json')]
    )
    target = models.Target.model_validate(
        compiler_inputs.read_document(Path(inputs.target[0]))
    )
    device = tmp_path / 'device'
    device.mkdir()
    with NativePeer([str(bundle_peer), str(device)]) as port:
        cli.run_setup(cli.SetupCopy(**inputs.model_dump(), port=Path(port)))
        with transport.SerialConnection(Path(port)) as connection:
            client = transport.SetupClient(connection)
            original = client.download('Show')
            client.set_global(0, 100)
            local = device_settings.attach(original, {'brightness': 192}, target)
            assert binary_format.core(local) == binary_format.core(original)
            client.copy('Show', local, True)
            client.ok('CNTRL SETUP FINISH')
            trace = data_files.Trace()
            compiled = compile_inputs(inputs, trace=trace)
            with pytest.raises(ValueError, match='unreconciled pedal edits'):
                setup_sync.prepare_upload(inputs, compiled, trace, client)
            report = setup_sync.preview(inputs, client)
            setup_sync.apply_review(report)
            assert tomlkit.parse(source.read_text())['brightness'] == 192
            assert defaults.read_text() == 'brightness=192\n'
            client.copy('Show', original, True)
            client.ok('CNTRL SETUP FINISH')
            setup_sync.apply_review(setup_sync.preview(inputs, client))
            assert 'brightness' not in tomlkit.parse(source.read_text())
            assert client.global_settings() == global_overlay.Overlay(values={0: 100})


ROOT = Path(__file__).resolve().parents[1]


def test_resolved_export_recompiles_without_original_sources() -> None:
    import tomlkit

    data = bytes.fromhex((ROOT / 'firmware/test/show.golden').read_text())
    target = models.Target.model_validate(
        compiler_inputs.read_document(ROOT / 'firmware/test/target.json')
    )
    exported = tomlkit.parse(resolved.export(data)).unwrap()
    assert compiler.compile_show(exported, {'profiles': []}, [], target) == data


def test_setup_cli_copy_download_and_delete(
    bundle_peer: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with NativePeer([str(bundle_peer)]) as port:
        with transport.SerialConnection(Path(port)) as connection:
            assert transport.SetupClient(connection).memory() == models.TargetMemory(
                capacity=645776, runtime=240000
            )

        def run(arguments: list[str]) -> None:
            monkeypatch.setattr(
                sys,
                'argv',
                [
                    'cntrl',
                    *(
                        []
                        if arguments and arguments[0].startswith('setup.')
                        else ['setup']
                    ),
                    *arguments,
                    '--port',
                    port,
                ],
            )
            cli.main()

        fixture = ROOT / 'firmware/test'
        source = tmp_path / 'show.toml'
        source.write_text(
            tomlkit.dumps(compiler_inputs.read_document(fixture / 'show.json'))
        )
        run(
            [
                'copy',
                f'Evening={source}',
                f'Jazz={source}',
                '--target',
                str(fixture / 'target.json'),
                '--definitions',
                str(fixture / 'definitions.json'),
            ]
        )
        assert 'Evening:' in capsys.readouterr().out
        run(['setup.current'])
        assert capsys.readouterr().out.strip() == 'Evening'
        run(['rotate', '-b'])
        run(['setup.current'])
        assert capsys.readouterr().out.strip() == 'Jazz'
        run(['download', 'Evening', '--output', str(tmp_path)])
        downloaded = tmp_path / 'Evening.toml'
        assert downloaded.exists()
        with pytest.raises(SystemExit, match='--force'):
            run(['download', 'Evening', '--output', str(tmp_path)])
        run(['download', 'Evening', '-o', str(tmp_path), '-f'])
        run(
            [
                'copy',
                f'Resolved={downloaded}',
                '--target',
                str(fixture / 'target.json'),
            ]
        )
        run(['setup.current=resolved'])
        run(['del', 'Resolved', '-y'])
        capsys.readouterr()
        run([])
        remaining = capsys.readouterr().out
        assert 'Evening' in remaining and 'Jazz' in remaining


def test_setup_copy_infers_target_from_the_selected_pedal(
    bundle_peer: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / 'show.toml'
    source.write_text('brightness = 192\n')
    target = tmp_path / 'target.toml'
    target.write_text(
        tomlkit.dumps(compiler_inputs.read_document(ROOT / 'firmware/test/target.json'))
    )
    directory = Mock(return_value=tmp_path)
    monkeypatch.setattr(cli, 'controller_directory', directory)
    original_request = transport.SetupClient.request
    model = ''

    def request(client: transport.SetupClient, command: str) -> str:
        reply = original_request(client, command)
        return (
            f'{reply} model={model}' if command == 'CNTRL STATUS' and model else reply
        )

    monkeypatch.setattr(transport.SetupClient, 'request', request)
    with NativePeer([str(bundle_peer)]) as port:
        device = cli.devices.Device(port=Path(port), name='CNTRL test pedal')
        monkeypatch.setattr(cli.devices, 'connected', lambda: [device])
        copy = cli.SetupCopy(document=[str(source)])
        with pytest.raises(compiler_errors.CompilationError, match='Specify --target'):
            cli.run_setup(copy)
        with transport.SerialConnection(Path(port)) as connection:
            assert transport.SetupClient(connection).catalogue() == []

        model = 'mc6-pro'
        cli.run_setup(copy)
        directory.assert_called_once_with(model)
        with transport.SerialConnection(Path(port)) as connection:
            saved = transport.SetupClient(connection).download('show')
        assert tomlkit.parse(resolved.export(saved))['brightness'] == 192

        model = ''
        cli.run_setup(
            cli.SetupCopy(document=[f'override={source}'], target=[str(target)])
        )
        directory.assert_called_once_with('mc6-pro')
        with transport.SerialConnection(Path(port)) as connection:
            assert [
                entry.name for entry in transport.SetupClient(connection).catalogue()
            ] == ['override', 'show']


def test_project_copy_checks_the_controller_and_uploads_saved_changes(
    bundle_peer: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project.create(tmp_path, 'Rehearsal', 'mc6-pro')
    value = project.add_setup(tmp_path, 'default')
    project.set_scroll_duration(tmp_path, value.current, '250 ms')
    project.set_switch(tmp_path, value.current, 'B', 'Flute', 'Piano')
    (tmp_path / 'target.toml').write_text(
        tomlkit.dumps(compiler_inputs.read_document(ROOT / 'firmware/test/target.json'))
    )
    monkeypatch.setattr(cli, 'controller_directory', lambda controller: tmp_path)
    monkeypatch.setattr(
        project_sync, 'controller_directory', lambda controller: tmp_path
    )
    original_request = transport.SetupClient.request
    controller = 'mc8-pro'

    def request(client: transport.SetupClient, command: str) -> str:
        reply = original_request(client, command)
        return f'{reply} model={controller}' if command == 'CNTRL STATUS' else reply

    monkeypatch.setattr(transport.SetupClient, 'request', request)
    with NativePeer([str(bundle_peer)]) as port:
        copy = cli.SetupCopy(
            document=[str(tmp_path / project.PROJECT_FILE)], port=Path(port)
        )
        with pytest.raises(project.ProjectError, match='connected pedal is mc8-pro'):
            cli.run_setup(copy)
        with transport.SerialConnection(Path(port)) as connection:
            assert transport.SetupClient(connection).catalogue() == []
        controller = 'mc6-pro'
        cli.run_setup(copy)
        with transport.SerialConnection(Path(port)) as connection:
            saved = transport.SetupClient(connection).download('default')
        exported = tomlkit.parse(resolved.export(saved)).unwrap()
        assert exported['scrolling']['horizontal_duration'] == 0.25
        assert any(
            switch['mode'] == 'cycle' and switch['button'] == 'B'
            for switch in exported['switches'].values()
        )
        base_file = tmp_path / 'setup/default.toml'
        original = base_file.read_bytes()
        pedal = project.set_scroll_duration(tmp_path, value.current, '300 ms')
        inputs, edits = project.source_inputs(tmp_path, pedal, tmp_path / 'target.toml')
        changed = compile_inputs(inputs, overrides=edits).setups['default']
        with transport.SerialConnection(Path(port)) as connection:
            client = transport.SetupClient(connection)
            client.copy('default', changed, True)
            client.ok('CNTRL SETUP FINISH')
            client.select('default')
        project.set_scroll_duration(tmp_path, value.current, '500 ms')
        report = project_sync.preview(tmp_path, Path(port))
        review = setup_sync_store.read_review(report)
        assert [
            (d.path, d.base.value, d.host.value, d.pedal.value, d.choice)
            for d in review.changes
        ] == [
            (
                ['scrolling', 'horizontal_duration'],
                0.25,
                0.5,
                0.3,
                setup_sync_store.Choice.unresolved,
            )
        ]
        project_sync.apply(
            tmp_path, report, Path(port), [setup_sync_store.Choice.pedal]
        )
        settings = project.current_settings(tmp_path, project.load(tmp_path))
        assert settings.scrolling.horizontal_duration == 0.3
        assert base_file.read_bytes() == original

        from cntrl.browser import songs

        monkeypatch.setattr(
            distribution, 'controller_directory', lambda controller: tmp_path
        )
        target = models.Target.model_validate(
            compiler_inputs.read_document(tmp_path / 'target.toml')
        )
        project_songs.add_song(tmp_path, 'Opening', ['Piano', 'Flute'], target)
        songs.run(songs.Copy(document=tmp_path / project.PROJECT_FILE, port=Path(port)))
        with transport.SerialConnection(Path(port)) as connection:
            saved_songs = songs.decode(
                songs.download(transport.SetupClient(connection))
            )
        assert [s.name for s in saved_songs.songs] == ['Opening']
        report = project_sync.preview(tmp_path, Path(port))
        assert not setup_sync_store.read_review(report).changes


def test_revision_commands_against_cpp_receiver(peer: Path) -> None:
    data = bytes.fromhex((ROOT / 'firmware/test/show.golden').read_text())
    with NativePeer([str(peer)]) as port:
        with transport.SerialConnection(Path(port)) as connection:
            client = transport.SetupClient(connection)
            client.copy('History', data, False)
            name = b'History'.hex()
            client.ok(f'CNTRL HISTORY SAVE {name} 0 {b"Rehearsal".hex()}')
            response = client.request(f'CNTRL HISTORY LIST {name} {2**64 - 1}')
            assert response.split()[2] == '1'
            assert client.download('History', 1) == data
            client.ok(f'CNTRL HISTORY RESTORE {name} 1')
            client.delete(['History'])
            assert client.download('History', 1) == data
            client.ok(f'CNTRL HISTORY RESTORE {name} 1')
            assert client.download('History') == data
            client.ok(f'CNTRL HISTORY DELETE {name} 0')
            assert (
                client.request(f'CNTRL HISTORY LIST {name} {2**64 - 1}') == 'CNTRL END'
            )


def test_source_sync_round_trip_preserves_independent_pedal_setups(
    bundle_peer: Path, tmp_path: Path
) -> None:
    source = tmp_path / 'show.toml'
    source.write_text(
        '# My setup\nbrightness=100 # dim\nscreensaver_timeout=30\n'
        '[instruments.piano]\noutput="din"\nchannel=1\n'
        '[patches.A]\ninstrument="piano"\nprogram=7\nvolume=80\n'
        '[patches.loud]\nparent="A"\nvolume=100\n'
        '[patch_lists]\nmain=["A","loud"]\n'
    )
    other = tmp_path / 'other.toml'
    other.write_text('brightness=50\n')
    target = [str(ROOT / 'firmware/test/target.json')]
    inputs = data_files.Sources(document=[f'Show={source}'], target=target)
    with NativePeer([str(bundle_peer)]) as port:
        cli.run_setup(
            cli.SetupCopy(
                document=[f'Show={source}', f'Other={other}'],
                target=target,
                port=Path(port),
            )
        )
        root = setup_sync.store(inputs)
        assert set(setup_sync_store.baseline(root)) == {'Show', 'Other'}
        with transport.SerialConnection(Path(port)) as connection:
            client = transport.SetupClient(connection)
            original = binary_format.core(client.download('Show'))
            edited = bytearray(original)
            # Pedal settings mutate the authoritative binary, leaving embedded
            # authoring metadata unchanged.
            flags = struct.unpack_from('<H', edited, 18)[0]
            struct.pack_into('<H', edited, 18, (flags & ~255) | 75)
            edited[76 + 64] = 4
            graph = resolved.graph_offset(original)
            node = (
                graph
                + struct.unpack_from(
                    '<I', edited, graph + compiler_wire.GRAPH.size + 4
                )[0]
            )
            edited[node + 4 + 5] = 110
            edited[76 + 68 + 68 + 82 + 7] = 110
            struct.pack_into('<I', edited, 20, crc32(edited[28:]))
            client.copy('Show', bytes(edited), True)
            client.ok('CNTRL SETUP FINISH')
            independent = bytearray(binary_format.core(client.download('Other')))
            flags = struct.unpack_from('<H', independent, 18)[0]
            struct.pack_into('<H', independent, 18, (flags & ~255) | 44)
            struct.pack_into('<I', independent, 20, crc32(independent[28:]))
            client.copy('Other', bytes(independent), True)
            client.ok('CNTRL SETUP FINISH')
            client.select('Other')
        with pytest.raises(ValueError, match='unreconciled pedal edits'):
            cli.run_setup(
                cli.SetupCopy(
                    document=inputs.document,
                    target=target,
                    port=Path(port),
                    overwrite=True,
                )
            )
        # A host-only edit must survive importing the pedal changes.
        source.write_text(source.read_text().replace('timeout=30', 'timeout=60'))
        with transport.SerialConnection(Path(port)) as connection:
            review_path = setup_sync.preview(inputs, transport.SetupClient(connection))
        review = setup_sync_store.Review.model_validate(
            tomlkit.parse(review_path.read_text()).unwrap()
        )
        assert all(c.choice == 'pedal' for c in review.changes)
        setup_sync.apply_review(review_path)
        text = source.read_text()
        assert 'brightness=75 # dim' in text and '# My setup' in text
        authored = tomlkit.parse(text).unwrap()
        assert authored['screensaver_timeout'] == 60
        assert authored['instruments']['piano']['channel'] == 5
        assert authored['patches']['loud'] == {'parent': 'A', 'volume': 110}
        assert setup_sync_store.baseline(root)['Show'] == bytes(edited)
        # Re-importing after an intentional host revert must keep the revert.
        source.write_text(text.replace('brightness=75', 'brightness=100'))
        with transport.SerialConnection(Path(port)) as connection:
            repeated = setup_sync.preview(inputs, transport.SetupClient(connection))
        assert tomlkit.parse(repeated.read_text())['changes'] == []
        setup_sync.apply_review(repeated)
        cli.run_setup(
            cli.SetupCopy(
                document=inputs.document, target=target, port=Path(port), overwrite=True
            )
        )
        with transport.SerialConnection(Path(port)) as connection:
            client = transport.SetupClient(connection)
            assert setup_sync.canonical(
                client.download('Other')
            ) == setup_sync.canonical(bytes(independent))
            assert client.current() == 'Other'
            result = setup_sync.canonical(client.download('Show'))
            assert result['brightness'] == 100
            assert result['screensaver_timeout'] == 60


@pytest.mark.parametrize('field', ['brightness', 'clear-volume', 'changed-defaults'])
def test_source_sync_keeps_inherited_edits_local_and_checks_shared_defaults(
    bundle_peer: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, field: str
) -> None:
    from cntrl.browser import global_config

    defaults = tmp_path / 'global.toml'
    original_defaults = (
        'brightness=100\n'
        '[instruments.piano]\noutput="din"\nchannel=1\n'
        '[patches.A]\ninstrument="piano"\nprogram=7\nvolume=80\n'
        '[patch_lists]\nmain=["A"]\n'
    )
    defaults.write_text(original_defaults)
    monkeypatch.setattr(global_config, 'user_path', lambda: defaults)
    source = tmp_path / 'show.toml'
    source.write_text('# My setup overrides\n')
    other = tmp_path / 'other.toml'
    other.write_text('# Independent setup\n')
    inputs = data_files.Sources(
        document=[f'Show={source}'],
        target=[str(ROOT / 'firmware/test/target.json')],
    )
    with NativePeer([str(bundle_peer)]) as port:
        cli.run_setup(
            cli.SetupCopy(
                **inputs.model_dump(exclude={'document'}),
                document=[*inputs.document, f'Other={other}'],
                port=Path(port),
            )
        )
        with transport.SerialConnection(Path(port)) as connection:
            client = transport.SetupClient(connection)
            edited = bytearray(binary_format.core(client.download('Show')))
            if field == 'clear-volume':
                graph = resolved.graph_offset(edited)
                count = compiler_wire.GRAPH.unpack_from(edited, graph)[2]
                node = next(
                    n + 4
                    for i in range(count)
                    if edited[
                        n := graph
                        + struct.unpack_from(
                            '<I', edited, graph + compiler_wire.GRAPH.size + i * 4
                        )[0]
                    ]
                    == 1
                )
                edited[node + 5] = edited[76 + 68 + 68 + 7] = 255
            else:
                edited[18] = 75
            struct.pack_into('<I', edited, 20, crc32(edited[28:]))
            client.copy('Show', bytes(edited), True)
            client.ok('CNTRL SETUP FINISH')
            report = setup_sync.preview(inputs, client)
        review = setup_sync_store.Review.model_validate(
            tomlkit.parse(report.read_text()).unwrap()
        )
        assert review.changes and all(
            c.destination.file == source for c in review.changes
        )
        assert all(
            c.affects == ['Show'] and c.choice == 'pedal' for c in review.changes
        )
        assert review.recipe.global_defaults == {'Show': defaults}
        if field == 'changed-defaults':
            defaults.write_text(
                original_defaults.replace('brightness=100', 'brightness=120')
            )
            with pytest.raises(ValueError, match='source changed since review'):
                setup_sync.apply_review(report)
            assert source.read_text() == '# My setup overrides\n'
        else:
            setup_sync.apply_review(report)
            assert defaults.read_text() == original_defaults
            assert other.read_text() == '# Independent setup\n'
            authored = tomlkit.parse(source.read_text()).unwrap()
            if field == 'clear-volume':
                assert authored['inheritance']['remove'] == [['patches', 'A', 'volume']]
            else:
                assert authored == {'brightness': 75}
            assert setup_sync.canonical(
                compile_inputs(inputs).setups['Show']
            ) == setup_sync.canonical(bytes(edited))


def test_song_authoring_recovers_its_global_rig_and_original_sources(
    bundle_peer: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PIL import Image

    from cntrl.browser import global_config, songs, source_archive

    defaults = tmp_path / 'global.toml'
    original_defaults = (
        '[instruments.piano]\noutput="din"\nchannel=3\n'
        '[patch_lists]\nEarlier=[{instrument="piano",program=12}]\n'
    )
    defaults.write_text(original_defaults)
    monkeypatch.setattr(global_config, 'user_path', lambda: defaults)
    source = tmp_path / 'Live.toml'
    artwork = tmp_path / 'live.png'
    Image.new('RGB', (16, 8), 'green').save(artwork)
    original_source = (
        '[[songs]]\nstyle={image="live.png"}\ndisplay_name="On stage"\n'
        'patches=[{instrument="piano",program=34,display_name="Chosen"}]\n'
    )
    source.write_text(original_source)
    with NativePeer([str(bundle_peer)]) as port:
        songs.run(
            songs.Copy(
                document=source,
                target=ROOT / 'firmware/test/target.json',
                port=Path(port),
            )
        )
        with transport.SerialConnection(Path(port)) as connection:
            data = songs.download(transport.SetupClient(connection))
        assert len(songs.source_snapshots(data)) == 1
        value = songs.decode(data)
        assert value.songs[0].name == 'Live'
        assert value.songs[0].display_name == 'On stage'
        assert value.songs[0].patches[0]['program'] == 34
        assert value.instruments['piano']['channel'] == 3
        output = tmp_path / 'recovered'
        songs.run(songs.Download(directory=output, port=Path(port)))
        style = value.songs[0].style
        assert style and style.image and (output / style.image).is_file()
        manifest = next((output / 'sessions').glob('*/cntrl-session.toml'))
        recovered = source_archive.recovered_recipe(manifest.parent)
        root = data_files.expressions(recovered.document)[0].paths[0]
        assert root.read_text() == original_source
        recovered_global = recovered.global_defaults['Songs']
        assert recovered_global.read_text() == original_defaults
        assert (
            data_files.expressions(recovered.target)[0].paths[0].is_relative_to(output)
        )
        source.write_text('original source unavailable')
        artwork.write_bytes(b'original image unavailable')
        defaults.write_text('different computer defaults unavailable')
        songs.run(songs.Copy(document=root, port=Path(port), overwrite=True))
        with transport.SerialConnection(Path(port)) as connection:
            rebuilt = songs.decode(songs.download(transport.SetupClient(connection)))
        assert rebuilt.songs[0].patches[0]['program'] == 34
        assert rebuilt.songs[0].style == style
        assert rebuilt.songs[0].name == 'Live'
        assert rebuilt.instruments['piano']['channel'] == 3
        assert defaults.read_text() == 'different computer defaults unavailable'


@pytest.mark.parametrize(
    'field',
    [
        'program',
        'bank',
        'volume',
        'pan',
        'timeout',
        'midi',
        'trs',
        'output',
        'scroll',
        'clock_timeout',
        'clock_outputs',
    ],
)
def test_source_sync_retains_pedal_editable_fields(
    bundle_peer: Path, tmp_path: Path, field: str
) -> None:
    source = tmp_path / 'show.toml'
    source.write_text(
        '[instruments.piano]\noutput="din"\nchannel=1\n'
        '[patches.A]\ninstrument="piano"\nprogram=7\nvolume=80\npan=0\n'
        '[patches.derived]\nparent="A"\nvolume=100\n'
        '[patch_lists]\nmain=["derived"]\n'
        '[[definitions.profiles]]\ninstrument="piano"\nname="default"\n'
        '[definitions.profiles.banks.1]\nmsb=2\n'
    )
    roles = tmp_path / 'roles.toml'
    roles.write_text('[trs_ports]\nconfigurable-1=["off","midi-a"]\n')
    inputs = data_files.Sources(
        document=[f'Show={source}'],
        target=[str(ROOT / 'firmware/test/target.json'), '+', str(roles)],
    )
    with NativePeer([str(bundle_peer)]) as port:
        cli.run_setup(cli.SetupCopy(**inputs.model_dump(), port=Path(port)))
        with transport.SerialConnection(Path(port)) as connection:
            client = transport.SetupClient(connection)
            original = binary_format.core(client.download('Show'))
            edited = bytearray(original)
            graph = resolved.graph_offset(original)
            node = (
                graph
                + struct.unpack_from(
                    '<I', edited, graph + compiler_wire.GRAPH.size + 4
                )[0]
                + 4
            )
            cache = 76 + 68 + 68
            meta = cache + 82
            if field == 'program':
                edited[node + 2] = edited[cache + 4] = 8
            elif field == 'bank':
                edited[node + 3] = edited[cache + 5] = 2
                struct.pack_into('<I', edited, node + 7, 1)
                struct.pack_into(
                    '<I', edited, meta + compiler_wire.METADATA.size + 64 + 8, 1
                )
            elif field in ('volume', 'pan'):
                position = 5 if field == 'volume' else 6
                edited[node + position] = edited[cache + position + 2] = 255
            elif field == 'timeout':
                struct.pack_into('<I', edited, 24, 45000)
            elif field == 'midi':
                edited[19] ^= 2
            elif field == 'output':
                edited[76 + 32 : 76 + 64] = b'trs'.ljust(32, b'\0')
            elif field == 'scroll':
                struct.pack_into('<H', edited, meta + 6, 300)
            elif field == 'clock_timeout':
                struct.pack_into('<H', edited, meta + 18, 375)
            elif field == 'clock_outputs':
                with_clock = compile_inputs(
                    inputs,
                    overrides={
                        source: source.read_bytes()
                        + b'\n[page_settings]\nclock_outputs = ["din"]\n'
                    },
                )
                edited = bytearray(binary_format.core(with_clock.setups['Show']))
            else:
                edited[meta + compiler_wire.METADATA.size - 20] = 1
            struct.pack_into('<I', edited, 20, crc32(edited[28:]))
            client.copy('Show', bytes(edited), True)
            client.ok('CNTRL SETUP FINISH')
            report = setup_sync.preview(inputs, client)
        review = tomlkit.parse(report.read_text())
        assert review['changes']
        if field == 'clock_outputs':
            assert [c['path'] for c in review['changes']] == [
                ['page_settings', 'clock_outputs']
            ]
        for change in review['changes']:
            assert 'destination' in change
            change['choice'] = 'pedal'
        report.write_text(tomlkit.dumps(review))
        setup_sync.apply_review(report)
        assert setup_sync.canonical(
            compile_inputs(inputs).setups['Show']
        ) == setup_sync.canonical(bytes(edited))
        if field in ('program', 'bank', 'volume'):
            # Clearing an inherited value requires replacing the derived parent.
            assert (
                'parent' not in tomlkit.parse(source.read_text())['patches']['derived']
            )


def test_shared_sync_requires_review_and_recovers_interrupted_apply(
    bundle_peer: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first, second = tmp_path / 'first.toml', tmp_path / 'second.toml'
    first.write_text('brightness=100\n')
    second.write_text('screensaver_timeout=30\n')
    inputs = data_files.Sources(
        document=[f'One={first}', '+', str(second), f'Two={first}', '+', str(second)],
        target=[str(ROOT / 'firmware/test/target.json')],
    )
    with NativePeer([str(bundle_peer)]) as port:
        cli.run_setup(cli.SetupCopy(**inputs.model_dump(), port=Path(port)))
        with transport.SerialConnection(Path(port)) as connection:
            client = transport.SetupClient(connection)
            original = binary_format.core(client.download('One'))
            edited = bytearray(original)
            edited[18] = 75
            struct.pack_into('<I', edited, 24, 45000)
            struct.pack_into('<I', edited, 20, crc32(edited[28:]))
            client.copy('One', bytes(edited), True)
            client.ok('CNTRL SETUP FINISH')
            report = setup_sync.preview(inputs, client)
        review = tomlkit.parse(report.read_text())
        assert all(
            c['choice'] == 'unresolved' and c['affects'] == ['One', 'Two']
            for c in review['changes']
        )
        with pytest.raises(ValueError, match='resolve every choice'):
            setup_sync.apply_review(report)
        for change in review['changes']:
            change['choice'] = 'pedal'
        report.write_text(tomlkit.dumps(review))
        captured = report.parent / 'One.bin'
        snapshot = captured.read_bytes()
        captured.write_bytes(b'corrupted snapshot')
        with pytest.raises(ValueError, match='pedal snapshot changed since review'):
            setup_sync.apply_review(report)
        captured.write_bytes(snapshot)
        first.write_text('brightness=101\n')
        with pytest.raises(ValueError, match='source changed since review'):
            setup_sync.apply_review(report)
        first.write_text('brightness=100\n')
        publish = setup_sync_store.replace

        def fail_second(path: Path, data: bytes) -> None:
            if path == second:
                raise OSError('injected interruption')
            publish(path, data)

        before_base = setup_sync_store.base_record(setup_sync.store(inputs))
        with monkeypatch.context() as patch:
            patch.setattr(setup_sync_store, 'replace', fail_second)
            with pytest.raises(OSError, match='injected interruption'):
                setup_sync.apply_review(report)
        assert first.read_text() == 'brightness=75\n'
        assert setup_sync_store.base_record(setup_sync.store(inputs)) == before_base
        setup_sync_store.recover(setup_sync.store(inputs) / 'pending.toml')
        assert first.read_text() == 'brightness=100\n'
        setup_sync.apply_review(report)
        compiled = compile_inputs(inputs)
        assert all(
            setup_sync.canonical(v)['brightness'] == 75
            for v in compiled.setups.values()
        )
        assert setup_sync_store.baseline(setup_sync.store(inputs))['One'] == bytes(
            edited
        )
        assert setup_sync_store.baseline(setup_sync.store(inputs))['Two'] != bytes(
            edited
        )


def test_shared_sync_refuses_incompatible_accepted_values(
    bundle_peer: Path, tmp_path: Path
) -> None:
    source = tmp_path / 'shared.toml'
    source.write_text('brightness=100\n')
    inputs = data_files.Sources(
        document=[f'One={source}', f'Two={source}'],
        target=[str(ROOT / 'firmware/test/target.json')],
    )
    with NativePeer([str(bundle_peer)]) as port:
        cli.run_setup(cli.SetupCopy(**inputs.model_dump(), port=Path(port)))
        with transport.SerialConnection(Path(port)) as connection:
            client = transport.SetupClient(connection)
            for name, brightness in [('One', 75), ('Two', 25)]:
                edited = bytearray(binary_format.core(client.download(name)))
                edited[18] = brightness
                struct.pack_into('<I', edited, 20, crc32(edited[28:]))
                client.copy(name, bytes(edited), True)
                client.ok('CNTRL SETUP FINISH')
            report = setup_sync.preview(inputs, client)
        review = tomlkit.parse(report.read_text())
        for change in review['changes']:
            change['choice'] = 'pedal'
        report.write_text(tomlkit.dumps(review))
        with pytest.raises(ValueError, match='candidate compilation differs'):
            setup_sync.apply_review(report)
        assert source.read_text() == 'brightness=100\n'
        assert not (setup_sync.store(inputs) / 'pending.toml').exists()


def test_sync_materializes_an_integer_patch_without_rewriting_other_fields(
    bundle_peer: Path, tmp_path: Path
) -> None:
    source = tmp_path / 'show.toml'
    source.write_text(
        '# shorthand\n[instruments.piano]\noutput="din"\nchannel=1\n'
        '[patch_lists]\nmain=[7]\n'
    )
    inputs = data_files.Sources(
        document=[str(source)], target=[str(ROOT / 'firmware/test/target.json')]
    )
    with NativePeer([str(bundle_peer)]) as port:
        cli.run_setup(cli.SetupCopy(**inputs.model_dump(), port=Path(port)))
        with transport.SerialConnection(Path(port)) as connection:
            client = transport.SetupClient(connection)
            edited = bytearray(binary_format.core(client.download('show')))
            graph = resolved.graph_offset(bytes(edited))
            node = (
                graph
                + struct.unpack_from('<I', edited, graph + compiler_wire.GRAPH.size)[0]
            )
            edited[node + 4 + 5] = edited[76 + 68 + 68 + 7] = 100
            struct.pack_into('<I', edited, 20, crc32(edited[28:]))
            client.copy('show', bytes(edited), True)
            client.ok('CNTRL SETUP FINISH')
            report = setup_sync.preview(inputs, client)
        review = tomlkit.parse(report.read_text())
        assert len(review['changes']) == 1
        assert 'Materialize' in review['changes'][0]['note']
        review['changes'][0]['choice'] = 'pedal'
        report.write_text(tomlkit.dumps(review))
        setup_sync.apply_review(report)
        assert source.read_text().startswith('# shorthand\n')
        assert setup_sync.canonical(
            compile_inputs(inputs).setups['show']
        ) == setup_sync.canonical(bytes(edited))


def test_sync_without_baseline_requires_explicit_two_way_choices(
    bundle_peer: Path, tmp_path: Path
) -> None:
    source = tmp_path / 'setup.toml'
    source.write_text('brightness=100\n')
    inputs = data_files.Sources(
        document=[str(source)], target=[str(ROOT / 'firmware/test/target.json')]
    )
    bundle = compile_inputs(inputs)
    original = binary_format.core(bundle.setups['setup'])
    edited = bytearray(original)
    edited[18] = 75
    struct.pack_into('<I', edited, 20, crc32(edited[28:]))
    with NativePeer([str(bundle_peer)]) as port:
        with transport.SerialConnection(Path(port)) as connection:
            client = transport.SetupClient(connection)
            client.copy_bundle(
                bundle.model_copy(update={'setups': {'setup': bytes(edited)}}).pack(),
                False,
            )
            client.ok('CNTRL SETUP FINISH')
            report = setup_sync.preview(inputs, client)
        assert not setup_sync_store.baseline(setup_sync.store(inputs))
        review = tomlkit.parse(report.read_text())
        assert review['changes'][0]['choice'] == 'unresolved'
        assert review['changes'][0]['base']['present'] is False
        with pytest.raises(ValueError, match='resolve every choice'):
            setup_sync.apply_review(report)
        review['changes'][0]['choice'] = 'host'
        report.write_text(tomlkit.dumps(review))
        setup_sync.apply_review(report)
        assert source.read_text() == 'brightness=100\n'
        assert setup_sync_store.baseline(setup_sync.store(inputs))['setup'] == bytes(
            edited
        )
        cli.run_setup(
            cli.SetupCopy(**inputs.model_dump(), port=Path(port), overwrite=True)
        )


def test_setup_copy_transfers_playback_and_looper_dependencies(
    bundle_peer: Path, tmp_path: Path
) -> None:
    device = tmp_path / 'device'
    device.mkdir()
    host = tmp_path / 'host'
    host.mkdir()
    source = host / 'show.toml'
    source.write_text(
        '[page_settings.looper]\n'
        '[patches.play]\noperation="play-midi-file"\nfilename="intro.mid"\n'
        '[patches.load]\noperation="midi-looper"\naction="load"\nfilename="loop.mid"\n'
        '[patch_lists]\nmain=["play","load"]\n'
    )
    # An SMF with a long SysEx crosses USB blocks and exercises exact byte transfer.
    track = b'\0\xf0\xc0\0' + b'\x01' * 8191 + b'\xf7\0\xff\x2f\0'
    intro = (
        b'MThd\0\0\0\x06\0\0\0\x01\x03\xe8MTrk' + len(track).to_bytes(4, 'big') + track
    )
    loop = bytes.fromhex(
        '4d546864000000060000000103e84d54726b0000000d00903c7f8768803c0000ff2f00'
    )
    (host / 'intro.mid').write_bytes(intro)
    (host / 'loop.mid').write_bytes(loop)
    (host / 'unused.mid').write_bytes(b'not referenced')
    target = [str(ROOT / 'firmware/test/target.json')]
    with NativePeer([str(bundle_peer), str(device)]) as port:
        command = cli.SetupCopy(document=[str(source)], target=target, port=Path(port))
        cli.run_setup(command)
        assert (device / 'cntrl/midi/intro.mid').read_bytes() == intro
        assert (device / 'cntrl/midi/loop.mid').read_bytes() == loop
        assert not (device / 'cntrl/midi/unused.mid').exists()
        root = host / 'setup-sync'
        uploaded = next(root.glob('upload-*/uploaded'))
        assert (uploaded / 'midi/intro.mid').read_bytes() == intro
        assert (uploaded / 'midi/loop.mid').read_bytes() == loop
        replacement = intro[:30] + b'\x02' + intro[31:]
        (host / 'intro.mid').write_bytes(replacement)
        # A newly added setup cannot replace an independently different asset
        # unless the same overwrite flag has been explicitly provided.
        another = command.model_copy(update={'document': [f'Another={source}']})
        with pytest.raises(
            compiler_errors.CompilationError,
            match='MIDI file exists with different contents',
        ):
            cli.run_setup(another)
        assert (device / 'cntrl/midi/intro.mid').read_bytes() == intro
        cli.run_setup(another.model_copy(update={'overwrite': True}))
        assert (device / 'cntrl/midi/intro.mid').read_bytes() == replacement
        with transport.SerialConnection(Path(port)) as connection:
            client = transport.SetupClient(connection)
            assert sorted(e.name for e in client.catalogue()) == ['Another', 'show']
            assert client.download_midi('loop.mid') == loop
        # Repeating the upload with identical assets succeeds without replacing them.
        cli.run_setup(command.model_copy(update={'overwrite': True}))


@pytest.mark.parametrize(
    ('failure_type', 'finish_error'),
    [
        (ValueError, True),
        (OSError, False),
        (RuntimeError, False),
        (KeyboardInterrupt, False),
    ],
)
def test_setup_copy_preserves_unexpected_upload_failures(
    bundle_peer: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure_type: type[BaseException],
    finish_error: bool,
) -> None:
    source = tmp_path / 'Show.toml'
    source.write_text('brightness = 23\n')
    failure = failure_type('unexpected upload failure')
    monkeypatch.setattr(source_archive, 'upload', Mock(side_effect=failure))
    ok = transport.SetupClient.ok
    finished = []

    def observe_finish(client: transport.SetupClient, command: str) -> None:
        if command == 'CNTRL SETUP FINISH':
            finished.append(command)
            if finish_error:
                raise transport.UsbReplyError('selection failed')
        ok(client, command)

    monkeypatch.setattr(transport.SetupClient, 'ok', observe_finish)
    with NativePeer([str(bundle_peer), str(tmp_path)]) as port:
        monkeypatch.setattr(
            sys,
            'argv',
            [
                'cntrl',
                'setup',
                'copy',
                str(source),
                '--port',
                port,
                '--target',
                str(ROOT / 'firmware/test/target.json'),
            ],
        )
        if isinstance(failure, KeyboardInterrupt):
            with pytest.raises(SystemExit) as caught:
                cli.main()
            assert caught.value.code == 130
            assert not finished
        else:
            with pytest.raises(failure_type) as caught:
                cli.main()
            assert caught.value is failure
            assert finished == ['CNTRL SETUP FINISH']
            if finish_error:
                assert failure.__notes__ == ['batch completion: selection failed']
    assert not (tmp_path / 'setup-sync/base.toml').exists()


def test_download_collects_setups_companions_and_midi_before_writing(
    bundle_peer: Path, tmp_path: Path
) -> None:
    host = tmp_path / 'host'
    host.mkdir()
    device = tmp_path / 'device'
    device.mkdir()
    (host / 'Other.toml').write_text(
        '[patches.play]\noperation="play-midi-file"\nfilename="song.mid"\n'
    )
    source = host / 'Show.toml'
    source.write_text(
        'inline_patches=false\n[patch_lists]\nmain=[{document="Other",patch="play"}]\n'
    )
    midi = bytes.fromhex('4d546864000000060000000103e84d54726b0000000400ff2f00')
    (host / 'song.mid').write_bytes(midi)
    target = [str(ROOT / 'firmware/test/target.json')]
    with NativePeer([str(bundle_peer), str(device)]) as port:
        cli.run_setup(
            cli.SetupCopy(document=[str(source)], target=target, port=Path(port))
        )
        output = tmp_path / 'download'
        cli.run_setup(cli.SetupDownload(output=output, port=Path(port)))
        assert sorted(p.name for p in output.iterdir()) == [
            'Other.toml',
            'Show.toml',
            'device-globals.toml',
            'sessions',
            'song.mid',
        ]
        manifests = list((output / 'sessions').glob('*/cntrl-session.toml'))
        assert len(manifests) == 1
        manifest = tomlkit.parse(manifests[0].read_text()).unwrap()
        assert manifest['defaults'] == {'Show': '', 'Other': ''}
        assert set(manifest['baselines']) == {'Show', 'Other'}
        assert all(
            (manifests[0].parent / p).is_file() for p in manifest['baselines'].values()
        )
        assert (output / 'song.mid').read_bytes() == midi
        rebuilt = compile_inputs(
            data_files.Sources(document=[str(output / 'Show.toml')], target=target)
        )
        assert rebuilt.names == ['Other', 'Show']
        assert midi_assets.collect(
            rebuilt.setups, {p: p.read_bytes() for p in output.glob('*.toml')}
        ) == {'song.mid': midi}
        # Selecting only Show still downloads its live companion and assets.
        selected = tmp_path / 'selected'
        cli.run_setup(
            cli.SetupDownload(names=['Show'], output=selected, port=Path(port))
        )
        assert sorted(p.name for p in selected.iterdir()) == [
            'Other.toml',
            'Show.toml',
            'device-globals.toml',
            'sessions',
            'song.mid',
        ]
        blocked = tmp_path / 'blocked'
        blocked.mkdir()
        (blocked / 'song.mid').write_bytes(b'existing MIDI')
        command = cli.SetupDownload(names=['Show'], output=blocked, port=Path(port))
        with pytest.raises(compiler_errors.CompilationError, match='--force/-f'):
            cli.run_setup(command)
        assert [p.name for p in blocked.iterdir()] == ['song.mid']
        assert (blocked / 'song.mid').read_bytes() == b'existing MIDI'
        cli.run_setup(command.model_copy(update={'force': True}))
        assert (blocked / 'song.mid').read_bytes() == midi
        # A missing asset must also leave a nonexistent output directory untouched.
        (device / 'cntrl/midi/song.mid').unlink()
        missing = tmp_path / 'missing'
        with pytest.raises(FileNotFoundError):
            cli.run_setup(cli.SetupDownload(output=missing, port=Path(port)))
        assert not missing.exists()


@pytest.mark.parametrize(
    ('method', 'arguments', 'reply', 'message'),
    [
        ('download', ('Show',), 'CNTRL FILE missing bcd', 'invalid download response'),
        (
            'download_midi',
            ('song.mid',),
            'CNTRL MIDI_FILE missing',
            'invalid MIDI_FILE file response',
        ),
        ('memory', (), 'CNTRL MEMORY 8 8', 'runtime memory use exhausts target memory'),
        ('catalogue', (), 'CNTRL INVALID 2f', 'invalid catalogue entry'),
        ('catalogue', (), 'CNTRL ENTRY 41 0 data 1234', 'invalid catalogue entry'),
        ('current', (), 'CNTRL CURRENT ff', 'invalid selection response'),
        (
            'download_starts',
            (),
            'CNTRL STARTS SIZE n/a',
            'invalid startup counter size',
        ),
        (
            'download_state',
            ('/cntrl/state',),
            'CNTRL STATE n/a',
            'invalid device state size',
        ),
        (
            'download_bundle',
            (),
            'CNTRL BUNDLE 1 n/a',
            'invalid bundle checksum response',
        ),
        ('download_movie', (8,), 'CNTRL SPLASH SIZE n/a', 'invalid movie asset length'),
        ('download_font', (8,), 'CNTRL FONT n/a', 'invalid font asset length'),
        ('recover_deployment', (), 'CNTRL DEPLOY 0 2 0', 'deployment recovery status'),
    ],
)
def test_invalid_usb_replies_are_classified(
    monkeypatch: pytest.MonkeyPatch,
    method: str,
    arguments: tuple[str | int, ...],
    reply: str,
    message: str,
) -> None:
    client = transport.SetupClient(transport.SerialConnection(Path('/unused')))
    monkeypatch.setattr(client, 'request', lambda command: reply)
    with pytest.raises(transport.UsbReplyError, match=message):
        getattr(client, method)(*arguments)


def test_progress_reply_is_not_returned_as_the_command_result() -> None:
    connection = transport.SerialConnection(Path('/unused'))
    connection.received.extend(
        transport.Frame(kind=transport.Kind.text, session=1, sequence=1, payload=x)
        for x in (b'CNTRL WAIT\n', b'CNTRL WAIT\n', b'CNTRL OK\n')
    )
    assert connection.line() == 'CNTRL OK'


def test_unconfirmed_batch_deletion_stops_before_usb(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connect = Mock(side_effect=AssertionError('unexpected USB open'))
    monkeypatch.setattr(transport, 'SerialConnection', connect)
    monkeypatch.setattr(sys.stdin, 'isatty', lambda: False)
    monkeypatch.setattr(
        sys, 'argv', ['cntrl', 'setup', 'del', 'Show', '--port', '/unused']
    )
    with pytest.raises(SystemExit, match='interactive confirmation or --yes'):
        cli.main()
    connect.assert_not_called()


def test_unrepresentable_commit_date_is_reported_as_a_pedal_reply_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entry = transport.SetupEntry(name='Show', modified=2**80, length=116, checksum=0)
    client = Mock()
    client.catalogue.return_value = [entry]
    monkeypatch.setattr(transport, 'SetupClient', Mock(return_value=client))
    monkeypatch.setattr(transport, 'SerialConnection', Mock(return_value=nullcontext()))
    monkeypatch.setattr(sys, 'argv', ['cntrl', 'setup', '--port', '/unused'])
    with pytest.raises(SystemExit, match='Show: invalid commit timestamp'):
        cli.main()


def test_end_of_input_cancels_setup_deletion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = Mock()
    client.catalogue.return_value = [
        transport.SetupEntry(name='Show', modified=0, length=116, checksum=0)
    ]
    monkeypatch.setattr(transport, 'SetupClient', Mock(return_value=client))
    monkeypatch.setattr(transport, 'SerialConnection', Mock(return_value=nullcontext()))
    monkeypatch.setattr(sys.stdin, 'isatty', lambda: True)
    monkeypatch.setattr('builtins.input', Mock(side_effect=EOFError))
    monkeypatch.setattr(
        sys, 'argv', ['cntrl', 'setup', 'del', 'Show', '--port', '/unused']
    )
    with pytest.raises(SystemExit, match='Input ended; setup deletion cancelled'):
        cli.main()
    client.delete.assert_not_called()


@pytest.mark.parametrize(
    ('failure_type', 'verification_error'),
    [
        (transport.UsbReplyError, False),
        (transport.UsbReplyError, True),
        (ValueError, False),
    ],
)
def test_deletion_reports_partial_results_for_usb_failures(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    failure_type: type[ValueError],
    verification_error: bool,
) -> None:
    failure = failure_type('deletion failed')
    client = Mock()
    client.delete.side_effect = failure
    entry = transport.SetupEntry(name='Show', modified=0, length=116, checksum=0)
    client.catalogue.side_effect = [
        [entry],
        transport.UsbReplyError('catalogue unavailable') if verification_error else [],
    ]
    monkeypatch.setattr(transport, 'SetupClient', Mock(return_value=client))
    monkeypatch.setattr(transport, 'SerialConnection', Mock(return_value=nullcontext()))
    monkeypatch.setattr(
        sys, 'argv', ['cntrl', 'setup', 'del', 'Show', '--port', '/unused', '--yes']
    )
    if isinstance(failure, transport.UsbReplyError):
        with pytest.raises(SystemExit, match='deletion failed'):
            cli.main()
        assert client.catalogue.call_count == 2
        message = (
            'Unable to verify partial deletion results: catalogue unavailable'
            if verification_error
            else 'Show: deleted before batch failure'
        )
        assert message in capsys.readouterr().err
    else:
        with pytest.raises(ValueError) as caught:
            cli.main()
        assert caught.value is failure
        client.catalogue.assert_called_once()


def test_reconnect_does_not_repeat_rotation_or_transfer_bytes(
    peer: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = bytes.fromhex((ROOT / 'firmware/test/show.golden').read_text())
    with NativePeer([str(peer)]) as port:
        with transport.SerialConnection(Path(port), timeout=1) as connection:
            client = transport.SetupClient(connection)
            write_frame = connection.write_frame
            read_frame = connection.read_frame
            writes = 0
            losses = 0
            data_frame = False

            def interrupted_write(frame: bytes) -> None:
                nonlocal writes, data_frame
                writes += 1
                data_frame = (
                    transport.Frame.decode(frame).payload
                    == data[: connection.usb_block_size]
                )
                if writes == 3:
                    write_frame(frame[: len(frame) // 2])
                    raise transport.UsbConnectionError('injected partial USB write')
                write_frame(frame)

            def lost_reply() -> transport.Frame:
                nonlocal losses
                result = read_frame()
                if data_frame and losses == 0:
                    losses += 1
                    raise transport.UsbConnectionError(
                        'injected lost data acknowledgement'
                    )
                return result

            monkeypatch.setattr(connection, 'write_frame', interrupted_write)
            monkeypatch.setattr(connection, 'read_frame', lost_reply)
            client.copy('A', data, False)
            assert losses == 1
            client.copy('B', data, False)
            client.select('A')
            losses = 0

            def lost_completion() -> transport.Frame:
                nonlocal losses
                result = read_frame()
                if result.payload == b'CNTRL OK\n' and losses < 3:
                    losses += 1
                    raise transport.UsbConnectionError(
                        'injected lost command completion'
                    )
                return result

            monkeypatch.setattr(connection, 'read_frame', lost_completion)
            monkeypatch.setattr(transport.time, 'sleep', lambda _: None)
            client.ok('CNTRL SETUP FORWARD')
            assert losses == 3
            assert client.current() == 'B'
            losses = 0
            client.ok(f'CNTRL HISTORY SAVE {b"A".hex()} 0 -')
            assert losses == 3
            revision = client.request(f'CNTRL HISTORY LIST {b"A".hex()} {2**64 - 1}')
            assert revision.split()[2] == '1'
            assert client.request(f'CNTRL HISTORY LIST {b"A".hex()} 1') == 'CNTRL END'
            assert client.download('A') == data


def test_usb_wait_backoff_keeps_retrying_until_control_c(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    connection = transport.SerialConnection(Path('/unplugged'))
    attempts = 0
    seconds = 0

    def unplugged(*args: object, **kwargs: object) -> None:
        nonlocal attempts
        attempts += 1
        raise FileNotFoundError('USB unplugged')

    def wait(duration: float) -> None:
        nonlocal seconds
        seconds += int(duration)
        if seconds == 15:
            raise KeyboardInterrupt

    monkeypatch.setattr(transport, 'Serial', unplugged)
    monkeypatch.setattr(transport.time, 'sleep', wait)
    with pytest.raises(KeyboardInterrupt):
        connection.__enter__()
    assert attempts == 6
    assert capsys.readouterr().err.splitlines() == [
        f'Waiting {n} seconds for USB: USB unplugged (hit control-C to exit)'
        for n in (1, 2, 4, 8)
    ]


@pytest.mark.parametrize(
    'response,message',
    [
        (
            transport.Frame(
                kind=transport.Kind.error,
                status=transport.Status.version,
                session=0xABC,
                sequence=1,
            ),
            'Binary USB status',
        ),
        (
            transport.Frame(kind=transport.Kind.text, session=0xABC, sequence=2),
            'Unexpected USB sequence',
        ),
    ],
)
def test_incompatible_usb_replies_fail_without_reconnecting(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    response: transport.Frame,
    message: str,
) -> None:
    connection = transport.SerialConnection(Path('unused'))
    monkeypatch.setattr(connection, 'connect', lambda: None)
    monkeypatch.setattr(connection, 'write_frame', lambda _: None)
    connection.session = 0xABC
    monkeypatch.setattr(connection, 'read_frame', lambda: response)

    def unexpected_wait(_: float) -> None:
        pytest.fail('A protocol error must not retry as a USB disconnection')

    monkeypatch.setattr(transport.time, 'sleep', unexpected_wait)
    try:
        with pytest.raises(transport.UsbProtocolError, match=message) as caught:
            with connection:
                pytest.fail('An incompatible handshake must not open a session')
        report = str(caught.value)
        assert report.startswith('ERROR: ')
        assert 'Port: unused' in report
        assert transport.__file__ in report
        assert 'session=abc, sequence=1, acknowledged_reply=0' in report
        assert 'usb_block_size=4096' in report
        assert repr(response.encode()) in report
        assert connection.serial is None
        assert 'Waiting' not in capsys.readouterr().err
    finally:
        connection.close()


def test_invalid_usb_fields_report_the_full_diagnostic(
    monkeypatch: pytest.MonkeyPatch, file_regression: 'FileRegressionFixture'
) -> None:
    connection = transport.SerialConnection(Path('unused'))
    connection.session = 0x1234
    connection.sequence = 9
    connection.acknowledged = 7
    monkeypatch.setattr(connection, 'connect', lambda: None)
    monkeypatch.setattr(connection, 'write_frame', lambda _: None)
    monkeypatch.setattr(
        connection,
        'read_frame',
        lambda: transport.Frame(
            kind=transport.Kind.error,
            status=transport.Status.invalid,
            session=0x1234,
            sequence=9,
            acknowledged=8,
        ),
    )
    with pytest.raises(transport.UsbProtocolError) as caught:
        connection.exchange(b'')
    file_regression.check(
        str(caught.value).replace(transport.__file__, '<transport.py>')
    )


def test_protocol_error_during_a_command_does_not_retry_session_cleanup(
    peer: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with NativePeer([str(peer)]) as port:
        connection = transport.SerialConnection(Path(port))
        reads = 0

        def invalid_response() -> transport.Frame:
            nonlocal reads
            reads += 1
            raise connection.protocol_error('Invalid USB frame', b'invalid')

        with pytest.raises(transport.UsbProtocolError, match='Invalid USB'):
            with connection:
                monkeypatch.setattr(connection, 'read_frame', invalid_response)
                transport.SetupClient(connection).request('CNTRL STATUS')
        assert reads == 1
        assert connection.serial is None


def test_midi_file_operations_survive_cpp_storage(peer: Path) -> None:
    target = models.Target.model_validate(
        compiler_inputs.read_document(ROOT / 'firmware/test/target.json')
    )
    data = compiler.compile_show(
        {
            'patch_lists': {
                'Files': [
                    {
                        'operation': 'play-midi-file',
                        'filename': '255-3.mid',
                        'outputs': ['din', 'trs'],
                        'speed': 1.5,
                        'reverse': True,
                    },
                    {'operation': 'record-midi-file', 'channels': [1, 16]},
                ]
            }
        },
        {},
        [],
        target,
    )
    with NativePeer([str(peer)]) as port:
        with transport.SerialConnection(Path(port)) as connection:
            client = transport.SetupClient(connection)
            client.copy('Files', data, False)
            assert client.download('Files') == data


@pytest.mark.parametrize('enveloped', [False, True])
def test_history_import_preserves_metadata_and_refuses_conflicting_retries(
    bundle_peer: Path,
    enveloped: bool,
) -> None:
    from cntrl.browser import history

    target = models.Target.model_validate(
        compiler_inputs.read_document(ROOT / 'firmware/test/target.json')
    )
    data = compiler.compile_show({}, {}, [], target)
    if enveloped:
        data = binary_format.wrap(data)
    revision = history.Revision(
        number=42, modified=1234567890, length=len(data), label='Before soundcheck'
    )
    with NativePeer([str(bundle_peer)]) as port:
        with transport.SerialConnection(Path(port)) as connection:
            client = transport.SetupClient(connection)
            expected = history.import_revision(client, 'Evening', revision, data)
            assert history.revisions(client, 'Evening') == [revision]
            assert (
                history.import_revision(client, 'Evening', revision, data) == expected
            )
            with pytest.raises(ValueError, match='history-import-conflict'):
                history.import_revision(
                    client,
                    'Evening',
                    revision.model_copy(update={'label': 'Conflicting'}),
                    data,
                )
            assert client.download('Evening', 42) == expected


def test_project_sync_reviews_all_setups_songs_selection_and_preferences(
    bundle_peer: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from cntrl.browser import songs

    project.create(tmp_path, 'Show', 'mc6-pro')
    project.add_setup(tmp_path, 'One')
    original = project.add_setup(tmp_path, 'Two')
    original_file = tmp_path / 'state/state.toml'
    before = original_file.read_bytes()
    target = tmp_path / 'target.toml'
    target.write_text(
        tomlkit.dumps(compiler_inputs.read_document(ROOT / 'firmware/test/target.json'))
    )
    monkeypatch.setattr(
        project_sync, 'controller_directory', lambda controller: tmp_path
    )
    request = transport.SetupClient.request

    def reply(client: transport.SetupClient, command: str) -> str:
        answer = request(client, command)
        return answer + ' model=mc6-pro' if command == 'CNTRL STATUS' else answer

    monkeypatch.setattr(transport.SetupClient, 'request', reply)
    pedal = original
    for name, duration in [('One', 0.2), ('Two', 0.4)]:
        pedal = project.with_changes(
            tmp_path,
            pedal,
            name,
            {'scrolling.horizontal_duration': duration},
            removed=[],
        )
    inputs, overrides = project.state_inputs(tmp_path, pedal, target)
    bundle = compile_inputs(inputs, overrides=overrides)
    profile = models.Target.model_validate(compiler_inputs.read_document(target))
    project_songs.add_song(tmp_path, 'Opening', ['Piano'], profile)
    song_data = project_songs.encode(tmp_path, project_songs.load(tmp_path), profile)
    original_file.write_bytes(before)
    project.add_setup(tmp_path, 'Local')
    project.select(tmp_path, 'Two')
    before = original_file.read_bytes()
    with NativePeer([str(bundle_peer), str(tmp_path / 'disk')]) as port:
        with transport.SerialConnection(Path(port)) as connection:
            client = transport.SetupClient(connection)
            client.copy_bundle(bundle.pack(), True)
            client.ok('CNTRL SETUP FINISH')
            client.select('One')
            songs.upload(client, song_data, True)
            client.set_global(0, 100)
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(
            'sys.argv', ['cntrl', 'project', 'sync', '--port', str(port)]
        )
        cli.main()
        report = Path(capsys.readouterr().out.splitlines()[-1])
        review = setup_sync_store.read_review(report)
        assert {c.setup for c in review.changes if c.scope == 'setup'} == {'One', 'Two'}
        assert {c.scope for c in review.changes} == {
            'selection',
            'setup',
            'device-global',
            'song',
        }
        assert original_file.read_bytes() == before
        with pytest.raises(setup_sync_store.SyncError, match='project sync'):
            setup_sync.apply_review(report)
        choices = [setup_sync_store.Choice.pedal for c in review.changes]
        with transport.SerialConnection(Path(port)) as connection:
            transport.SetupClient(connection).select('Two')
        with pytest.raises(
            setup_sync_store.SyncError, match='selected pedal setup changed'
        ):
            project_sync.apply(tmp_path, report, Path(port), choices)
        assert original_file.read_bytes() == before
        with transport.SerialConnection(Path(port)) as connection:
            transport.SetupClient(connection).select('One')
        document = tomlkit.parse(report.read_text()).unwrap()
        for change in document['changes']:
            change['choice'] = 'pedal'
        setup_sync_store.write_record(report, document)
        monkeypatch.setattr('sys.argv', [*sys.argv, '--apply', str(report)])
        cli.main()
        result = project.load(tmp_path)
        assert result.current == 'One'
        assert set(result.setup) == {'One', 'Two', 'Local'}
        assert result.setup['One'].edits['scrolling.horizontal_duration'] == 0.2
        assert result.setup['Two'].edits['scrolling.horizontal_duration'] == 0.4
        assert result.device.edits['values.0'] == 100
        assert project_songs.load(tmp_path).songs[0].name == 'Opening'

        empty = tmp_path / 'empty'
        project.create(empty, 'Another Show', 'mc6-pro')
        report = project_sync.preview(empty, Path(port))
        review = setup_sync_store.read_review(report)
        assert {c.setup for c in review.changes if c.scope == 'membership'} == {
            'One',
            'Two',
        }
        skip = [
            setup_sync_store.Choice.host
            if c.scope == 'membership'
            else setup_sync_store.Choice.pedal
            for c in review.changes
        ]
        with pytest.raises(setup_sync_store.SyncError, match='Import One'):
            project_sync.apply(empty, report, Path(port), skip)
        assert not project.load(empty).setup
        project_sync.apply(
            empty,
            report,
            Path(port),
            [setup_sync_store.Choice.pedal for c in review.changes],
        )
        imported = project.load(empty)
        assert set(imported.setup) == {'One', 'Two'}
        assert imported.current == 'One'
        assert (
            project.current_settings(empty, imported).scrolling.horizontal_duration
            == 0.2
        )
        assert project_songs.load(empty).songs[0].name == 'Opening'


def test_project_copy_replaces_state_after_confirmation(
    bundle_peer: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from cntrl.browser import backups, project_copy, songs, storage_info, zip_backup
    from cntrl.browser.state import Section

    target = tmp_path / 'target.toml'
    target.write_text(
        tomlkit.dumps(compiler_inputs.read_document(ROOT / 'firmware/test/target.json'))
    )
    profile = backups.read_target(target)
    monkeypatch.setattr(
        project_copy, 'controller_directory', lambda controller: tmp_path
    )
    folder = tmp_path / 'show'
    project.create(folder, 'Show', 'mc6-pro')
    project.add_setup(folder, 'Live')
    project.add_setup(folder, 'Encore')
    project.select(folder, 'Live')
    project.edit_field(folder, Section.device, 'values.0', '123')
    project_songs.add_song(folder, 'Hello', ['Piano'], profile)
    project_songs.add_setlist(folder, 'First', ['Hello'], profile)
    old = tmp_path / 'old'
    project.create(old, 'Old', 'mc6-pro')
    project.add_setup(old, 'Retired')
    project_songs.add_song(old, 'Goodbye', ['Flute'], profile)
    project_songs.add_song(old, 'Hello', ['Piano', 'Flute'], profile)
    project_songs.add_setlist(old, 'Last', ['Goodbye'], profile)
    prior = project_copy.prepare(old, project.load(old), target)

    # The generic receiver has no SD card scan or activation journal.
    report = storage_info.StorageInfo(
        capacity_bytes=10**8,
        allocation_unit_bytes=4096,
        usable_bytes=10**8,
        free_bytes=10**8,
        used_bytes=0,
    )
    monkeypatch.setattr(storage_info, 'scan', lambda client: report)
    commands = []
    request = transport.SetupClient.request

    def reply(client: transport.SetupClient, command: str) -> str:
        if command.startswith('CNTRL DEPLOY '):
            commands.append(command)
            if command.endswith('STATUS'):
                return 'CNTRL DEPLOY 0 0 1'
            return 'CNTRL OK'
        response = request(client, command)
        return response + ' model=mc6-pro' if command == 'CNTRL STATUS' else response

    monkeypatch.setattr(transport.SetupClient, 'request', reply)
    with NativePeer([str(bundle_peer), str(tmp_path / 'disk')]) as port:
        with transport.SerialConnection(Path(port)) as connection:
            client = transport.SetupClient(connection)
            source_archive.upload(client, prior.archive)
            client.copy_bundle(prior.bundle, True)
            client.ok('CNTRL SETUP FINISH')
            client.select('Retired')
            songs.upload(client, prior.image.library, True)
            client.set_global(0, 100)
            client.set_name_and_contact('Old owner')
            before = project_copy.Image.read(client)
        monkeypatch.chdir(folder)
        monkeypatch.setattr(
            'sys.argv', ['cntrl', 'project', 'copy', '--port', str(port)]
        )
        monkeypatch.setattr('builtins.input', lambda prompt: 'no')
        cli.main()
        captured = capsys.readouterr()
        output = captured.err + captured.out
        for item in [
            'Retired',
            'Goodbye',
            'Last',
            'name_and_contact',
            'cancelled',
            'songs / Hello / patches (2 to 1)',
        ]:
            assert item in output
        assert not commands
        with transport.SerialConnection(Path(port)) as connection:
            assert project_copy.Image.read(transport.SetupClient(connection)) == before
        monkeypatch.setattr('builtins.input', lambda prompt: 'COPY')
        with monkeypatch.context() as broken:
            broken.setattr(
                zip_backup,
                'save_backup',
                Mock(side_effect=backups.BackupError('backup failed')),
            )
            with pytest.raises(SystemExit, match='backup failed'):
                cli.main()
        assert not commands
        with monkeypatch.context() as stale:
            read_image = project_copy.Image.read
            reads = 0

            def changed(client: transport.SetupClient) -> project_copy.Image:
                nonlocal reads
                reads += 1
                image = read_image(client)
                return (
                    image if reads == 1 else image.model_copy(update={'selected': ''})
                )

            stale.setattr(project_copy.Image, 'read', changed)
            with pytest.raises(SystemExit, match='changed after confirmation'):
                cli.main()
        assert commands == ['CNTRL DEPLOY STATUS']
        existing = set(project.sync_root(folder).glob('copy-*/before.zip'))
        with monkeypatch.context() as lost:
            lost.setattr(
                transport.SetupClient,
                'recover_deployment',
                Mock(side_effect=transport.UsbReplyError('lost connection')),
            )
            with pytest.raises(SystemExit, match='lost connection'):
                cli.main()
        # A retry checks the entire committed State without starting a second copy.
        monkeypatch.setattr('builtins.input', lambda prompt: pytest.fail(prompt))
        cli.main()
        assert 'Copied and verified' in capsys.readouterr().out
        assert sum(c.startswith('CNTRL DEPLOY COMMIT') for c in commands) == 1
        with transport.SerialConnection(Path(port)) as connection:
            client = transport.SetupClient(connection)
            after = project_copy.Image.read(client)
            assert set(after.setups) == {'Live', 'Encore'}
            assert after.selected == 'Live'
            assert after.preferences.values == {0: 123}
            assert not after.preferences.name_and_contact
            library = songs.decode(after.library)
            assert [item.name for item in library.songs] == ['Hello']
            assert [item.name for item in library.setlists] == ['First']
        (backup,) = set(project.sync_root(folder).glob('copy-*/before.zip')) - existing
        snapshot = tmp_path / 'saved'
        zip_backup.read_archive(backup, snapshot)
        assert backups.read_setup_binaries(snapshot) == before.setups
        assert (snapshot / 'selected.txt').read_text() == 'Retired'
        assert (snapshot / 'songs.bin').read_bytes() == before.library
        assert (
            device_globals.load((snapshot / 'device-globals.toml').read_bytes())
            == before.preferences
        )
        assert setup_sync_store.baseline(project.sync_root(folder)) == after.setups
        monkeypatch.setattr(
            project_sync, 'controller_directory', lambda controller: tmp_path
        )
        review_path = project_sync.preview(folder, Path(port))
        assert not setup_sync_store.read_review(review_path).changes
        capsys.readouterr()

        pedal = devices.Device(name='CNTRL', port=Path(port))
        monkeypatch.setattr(devices, 'connected', lambda: [pedal])
        monkeypatch.setattr(sys, 'argv', ['cntrl', 'instr.keys.channel=3'])
        cli.main()
        assert capsys.readouterr().out == '3\n'
        with transport.SerialConnection(Path(port)) as connection:
            client = transport.SetupClient(connection)
            updated = project_copy.Image.read(client)
            for data in updated.setups.values():
                assert setup_sync.canonical(data)['instruments']['keys']['channel'] == 3
            client.set_global(0, 77)
        original = project.state_file(folder).read_bytes()
        monkeypatch.setattr('builtins.input', lambda prompt: 'no')
        monkeypatch.setattr(sys, 'argv', ['cntrl', 'setup.current=Encore'])
        with pytest.raises(SystemExit, match='cancelled'):
            cli.main()
        assert project.state_file(folder).read_bytes() == original
        with transport.SerialConnection(Path(port)) as connection:
            client = transport.SetupClient(connection)
            assert client.current() == 'Live'
            assert client.global_settings().values == {0: 77}
