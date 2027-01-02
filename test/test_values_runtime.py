from pathlib import Path

from cntrl.browser import compiler, compiler_inputs, models
from cntrl.firmware import native_tests


def test_values_on_shared_runtime(
    native_programs: native_tests.NativePrograms, tmp_path: Path
) -> None:
    fixtures = native_programs.source_root / 'firmware' / 'test'
    target = models.Target.model_validate(
        compiler_inputs.read_document(fixtures / 'target.json')
    )
    setup = compiler_inputs.read_document(fixtures / 'values.toml')
    document = tmp_path / 'values.setup'
    document.write_bytes(compiler.compile_show(setup, {}, [], target))
    native_tests.run_native(
        [str(native_programs.build('test/test_values.cpp')), str(document)]
    )
