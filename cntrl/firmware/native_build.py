"""Build host programs with CMake and Ninja."""

import os
import subprocess
import sys
from hashlib import sha256
from pathlib import Path
from shutil import which


def build_native(
    sources: list[Path],
    output: Path,
    *,
    includes: list[Path],
    options: list[str],
    definitions: list[str] | None = None,
    revision: str = '',
    check: bool = True,
) -> subprocess.CompletedProcess[bytes]:
    windows = sys.platform == 'win32'
    compiler = os.environ.get('CXX', 'cl' if windows else 'c++')
    tools = {}
    for name in ('cmake', 'ninja', compiler):
        if (path := which(name)) is None:
            raise FileNotFoundError(f'{name} is required to build CNTRL host programs')
        tools[name] = Path(path).absolute().as_posix()
    output = output.resolve()
    if windows:
        output = output.with_suffix('.exe')
    output.parent.mkdir(parents=True, exist_ok=True)
    sources = [p.resolve() for p in sources]
    includes = [p.resolve() for p in includes]
    arguments = {
        'COMPILER': tools[compiler],
        'NINJA': tools['ninja'],
        'SOURCES': ';'.join(p.as_posix() for p in sources),
        'INCLUDES': ';'.join(p.as_posix() for p in includes),
        'DEFINITIONS': ';'.join(definitions or ()),
        'OPTIONS': ';'.join(options),
        'REVISION': revision,
    }
    # Keep one Ninja tree per build configuration. Ninja tracks file dependencies.
    # Generated sources and headers stay with the fixture or emulator directory.
    environment = [os.environ.get(k) for k in BUILD_ENVIRONMENT]
    if any(p.is_relative_to(output.parent) for p in sources + includes):
        base = output.parent / '.native-build'
        name = output.stem
        configuration: object = tools
    else:
        base = Path('build/native').resolve()
        name = sources[0].stem
        configuration = arguments
    identity = sha256(repr((configuration, environment)).encode()).hexdigest()[:16]
    build = base / f'{name}-{identity}'
    core_include = next(
        (p for p in includes if (p.parent / 'src/document.cpp').is_file()), None
    )
    if core_include is not None:
        core_configuration = (
            core_include.as_posix(),
            tools,
            options,
            definitions,
            bool(revision),
            environment,
        )
        core_identity = sha256(repr(core_configuration).encode()).hexdigest()[:16]
        arguments['CORE_DIRECTORY'] = (
            Path('build/native').resolve() / f'core-{core_identity}'
        ).as_posix()
        arguments['CORE_INCLUDE'] = core_include.as_posix()
    arguments.update(
        BUILD_DIRECTORY=build.as_posix(),
        PROGRAM='native_program.exe' if windows else 'native_program',
        OUTPUT=output.as_posix(),
        OUTPUT_DIRECTORY=output.parent.as_posix() if output.parent in includes else '',
    )
    return subprocess.run(
        [
            tools['cmake'],
            *(f'-D{k}={v}' for k, v in arguments.items()),
            '-P',
            str(Path(__file__).with_name('native_build') / 'build.cmake'),
        ],
        check=check,
        timeout=420,
    )


BUILD_ENVIRONMENT = (
    'CXXFLAGS',
    'LDFLAGS',
    'CPATH',
    'CPLUS_INCLUDE_PATH',
    'LIBRARY_PATH',
    'SDKROOT',
    'MACOSX_DEPLOYMENT_TARGET',
    'CL',
    '_CL_',
    'INCLUDE',
    'LIB',
    'LIBPATH',
)
