"""The emulator reports its linked revision without recompiling unchanged code."""

import subprocess
from pathlib import Path

import pytest

from cntrl import crashes, entrypoint
from cntrl.browser import cli, compiler_inputs, models
from cntrl.emulator import backend, native_revision
from cntrl.emulator.cli import Emulate
from cntrl.emulator.errors import EmulatorError


def test_new_emulator_revision_relinks_without_recompiling_main(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / 'source/firmware/emulator/main.cpp'
    source.parent.mkdir(parents=True)
    source.write_text(
        '#include <cstdio>\n#include <cstdint>\n'
        'extern "C" const uint32_t cntrl_build_revision;\n'
        'namespace cntrl::emulator { const char *build_git_ref(); }\n'
        'int main() {\n'
        '    if (!cntrl_build_revision) return 1;\n'
        '    std::puts(cntrl::emulator::build_git_ref());\n'
        '}\n'
    )
    target = models.Target.model_validate(
        compiler_inputs.read_document(Path('firmware/test/target.json'))
    )
    root = tmp_path / 'source'
    output = tmp_path / 'output'
    revision = '1234567'

    def commit_id(_: Path) -> str:
        return revision

    monkeypatch.setattr(backend, 'commit_id', commit_id)
    monkeypatch.setattr(crashes, 'native_emulator_ref', '')
    executable = backend.build(target, output, root)
    assert crashes.native_emulator_ref == '1234567'
    capfd.readouterr()

    revision = 'abcdef0'
    assert backend.build(target, output, root) == executable
    log = capfd.readouterr().out
    assert 'build_revision.cpp' in log
    assert 'main.cpp' not in log
    assert crashes.native_emulator_ref == 'abcdef0'

    # A stale output must not become the next session after a checkout change.
    revision = '1234567'
    with monkeypatch.context() as patch:
        patch.setattr(backend, 'build_native', lambda *args, **kwargs: None)
        with pytest.raises(EmulatorError, match='abcdef0.*expected 1234567'):
            backend.build(target, output, root)
    assert not crashes.native_emulator_ref

    revision = ''
    with pytest.raises(EmulatorError, match='Cannot determine Git revision'):
        backend.build(target, output, root)
    revision = '1234567'

    source.write_text('#error build failed\n')
    with pytest.raises(subprocess.CalledProcessError):
        backend.build(target, output, root)
    assert subprocess.check_output([str(executable)], text=True).strip() == 'abcdef0'


def test_last_verified_emulator_is_scoped_to_its_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / 'activated'
    other = tmp_path / 'other'
    root.mkdir()
    other.mkdir()
    monkeypatch.chdir(other)
    monkeypatch.setattr(entrypoint, 'checkout', lambda: root)
    monkeypatch.setattr(crashes, 'checkout_ref', lambda root: 'a' * 40)
    monkeypatch.setattr(crashes, 'native_emulator_ref', 'a' * 7)
    assert Emulate().source_root == root
    assert Emulate(source_root=other).source_root == other
    executable = other / 'emulator'
    executable.write_bytes(b'original')
    native_revision.remember(root, executable)
    report = cli.Version(local=True).report()
    assert 'aaaaaaa (matches checkout HEAD)' in report
    assert str(executable) in report
    monkeypatch.setattr(crashes, 'checkout_ref', lambda root: 'b' * 40)
    assert 'differs from checkout HEAD' in cli.Version(local=True).report()
    executable.write_bytes(b'replaced')
    assert 'changed since verification' in cli.Version(local=True).report()
    executable.unlink()
    assert 'executable missing' in cli.Version(local=True).report()
    monkeypatch.setattr(entrypoint, 'checkout', lambda: other)
    assert 'none for this checkout' in cli.Version(local=True).report()


def test_unreadable_native_revision_blocks_launch(tmp_path: Path) -> None:
    with pytest.raises(EmulatorError, match='Cannot verify native emulator'):
        native_revision.verify(tmp_path / 'missing', 'abcdef0')
