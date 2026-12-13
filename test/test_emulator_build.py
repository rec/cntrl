"""The emulator reports its linked revision without recompiling unchanged code."""

import subprocess
from pathlib import Path

import pytest

from cntrl import crashes
from cntrl.browser import compiler_inputs, models
from cntrl.emulator import backend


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

    source.write_text('#error build failed\n')
    with pytest.raises(subprocess.CalledProcessError):
        backend.build(target, output, root)
    assert subprocess.check_output([str(executable)], text=True).strip() == 'abcdef0'
