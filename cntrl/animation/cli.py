"""Isolated splash preparation/upload commands; no firmware flashing."""

import sys
from pathlib import Path
from typing import Annotated

import tyro
from pydantic import BaseModel

from ..browser import devices
from ..browser.compiler_inputs import read_document
from ..browser.models import Target
from ..browser.transport import SerialConnection, SetupClient
from .asset import inspect_asset, prepare_movie


class Prepare(BaseModel, frozen=True):
    source: Annotated[Path, tyro.conf.Positional]
    output: Path
    target: Path


class Upload(BaseModel, frozen=True):
    asset: Annotated[Path, tyro.conf.Positional]
    port: Path | None = None


def upload_asset(port: Path, data: bytes) -> str:
    """Use an independent, chunk-acknowledged protocol for SD-sized assets."""
    inspect_asset(data)
    with SerialConnection(port) as connection:
        return SetupClient(connection).copy_movie(data)


def main() -> None:
    options = tyro.cli(Prepare | Upload, prog='python -m cntrl.animation.cli')
    try:
        if isinstance(options, Prepare):
            target = Target.model_validate(read_document(options.target))
            geometry = target.animation
            if geometry is None:
                raise ValueError('target must declare animation geometry')
            data = prepare_movie(options.source, geometry)
            info = inspect_asset(data)
            options.output.parent.mkdir(parents=True, exist_ok=True)
            options.output.write_bytes(data)
            print(
                f'{options.output}: {info.frames} frames, '
                f'{info.duration_ms} ms, {info.size} bytes'
            )
        else:
            print(
                upload_asset(
                    devices.select_port(options.port), options.asset.read_bytes()
                )
            )
    except KeyboardInterrupt:
        sys.exit(130)
    except (OSError, ValueError) as error:
        sys.exit(str(error))


if __name__ == '__main__':
    main()
