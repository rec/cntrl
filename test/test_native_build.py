"""Ninja rebuilds host executables when their actual inputs change."""

from pathlib import Path

from cntrl.firmware import native_tests
from cntrl.firmware.native_build import build_native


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
