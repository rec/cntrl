"""Build host programs with CMake and Ninja."""

import os
import subprocess
import sys
from hashlib import sha256
from pathlib import Path
from shutil import which

from ..file_lock import writer_lock


def build_native(
    sources: list[Path],
    output: Path,
    *,
    includes: list[Path],
    options: list[str],
    definitions: list[str] | None = None,
    revision: str = '',
    cache: Path | None = None,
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
    cache = (cache if cache is not None else Path('build/native')).resolve()
    if any(p.is_relative_to(output.parent) for p in sources + includes):
        base = output.parent / '.native-build'
        name = output.stem
        configuration: object = tools
    else:
        base = cache
        name = sources[0].stem
        configuration = arguments
    identity = sha256(repr((base, configuration, environment)).encode()).hexdigest()[
        :16
    ]
    build = base / f'{name}-{identity}'
    cmake = tools['cmake']
    project = Path(__file__).with_name('native_build')
    core_include = next(
        (p for p in includes if (p.parent / 'src/document.cpp').is_file()), None
    )
    if core_include is not None:
        core_configuration = (
            cache,
            core_include.as_posix(),
            project.resolve().as_posix(),
            tools,
            options,
            definitions,
            bool(revision),
            environment,
            which('ccache'),
        )
        core_identity = sha256(repr(core_configuration).encode()).hexdigest()[:16]
        core = cache / f'core-{core_identity}'
        arguments['CORE_DIRECTORY'] = core.as_posix()
        with writer_lock(core, operation='native library build', timeout=180):
            # Ninja regenerates its build graph if the CMake inputs change.
            if not (core / 'build.ninja').is_file():
                result = subprocess.run(
                    [
                        cmake,
                        '-S',
                        str(project),
                        '-B',
                        str(core),
                        '-G',
                        'Ninja',
                        f'-DCMAKE_CXX_COMPILER={tools[compiler]}',
                        f'-DCMAKE_MAKE_PROGRAM={tools["ninja"]}',
                        f'-DCNTRL_CORE_INCLUDE={core_include.as_posix()}',
                        f'-DCNTRL_DEFINITIONS={arguments["DEFINITIONS"]}',
                        f'-DCNTRL_OPTIONS={arguments["OPTIONS"]}',
                    ],
                    check=check,
                    timeout=60,
                )
                if result.returncode:
                    return result
            result = subprocess.run(
                [cmake, '--build', str(core)], check=check, timeout=180
            )
            if result.returncode:
                return result
    arguments.update(
        BUILD_DIRECTORY=build.as_posix(),
        PROGRAM='native_program.exe' if windows else 'native_program',
        OUTPUT=output.as_posix(),
        OUTPUT_DIRECTORY=output.parent.as_posix() if output.parent in includes else '',
    )
    return subprocess.run(
        [
            cmake,
            *(f'-D{k}={v}' for k, v in arguments.items()),
            '-P',
            str(project / 'build.cmake'),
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
