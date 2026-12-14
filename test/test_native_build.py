"""Ninja rebuilds host executables when their actual inputs change."""

from pathlib import Path

import pytest

from cntrl.firmware import native_tests
from cntrl.firmware.native_build import build_native


def test_native_library_configures_once_and_rebuilds_after_an_edit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    include = tmp_path / 'firmware/include'
    include.mkdir(parents=True)
    core = include.parent / 'src'
    core.mkdir()
    document = core / 'document.cpp'
    document.write_text('int value() { return 11; }\n')
    (core / 'messages.cpp').touch()
    (core / 'midi_routing.cpp').touch()
    source = tmp_path / 'runner.cpp'
    source.write_text('int value();\nint main() { return value(); }\n')
    runner = native_tests.executable(tmp_path / 'runner')

    build_native([source], runner, includes=[include], options=[])
    assert native_tests.run_native([str(runner)], check=False).returncode == 11
    assert 'build/native/core-' in capfd.readouterr().out

    document.write_text('int value() { return 22; }\n')
    build_native([source], runner, includes=[include], options=[])
    assert native_tests.run_native([str(runner)], check=False).returncode == 22
    output = capfd.readouterr().out
    assert 'document.cpp' in output
    assert 'runner.cpp' not in output
    assert not any(
        'Build files have been written to:' in line and 'build/native/core-' in line
        for line in output.splitlines()
    )


def test_native_build_tracks_the_headers_the_program_includes(tmp_path: Path) -> None:
    source = tmp_path / 'runner.cpp'
    source.write_text('#include "value.h"\nint main() { return VALUE; }\n')
    header = tmp_path / 'value.h'
    header.write_text('#define VALUE 11\n')
    unused = tmp_path / 'unused.h'
    unused.write_text('#define UNUSED 1\n')
    runner = native_tests.executable(tmp_path / 'runner')

    build_native([source], runner, includes=[tmp_path], options=[])
    assert native_tests.run_native([str(runner)], check=False).returncode == 11
    before = runner.stat().st_mtime_ns

    unused.write_text('#define UNUSED 2\n')
    build_native([source], runner, includes=[tmp_path], options=[])
    assert runner.stat().st_mtime_ns == before

    header.write_text('#define VALUE 22\n')
    build_native([source], runner, includes=[tmp_path], options=[])
    assert native_tests.run_native([str(runner)], check=False).returncode == 22
