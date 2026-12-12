"""Prepare dimension-driven RGB565 animation streams for bounded playback."""

import struct
from collections.abc import Iterator
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageChops, ImageSequence
from pydantic import BaseModel, Field

from .. import source_files


class AnimationFormatError(ValueError):
    """An animation asset contains invalid or unsupported wire data."""


class Stream(BaseModel, frozen=True):
    mirror_x: bool = False
    mirror_y: bool = False


class Geometry(BaseModel, frozen=True):
    width: int = Field(ge=1, le=65535)
    height: int = Field(ge=1, le=65535)
    streams: list[Stream] = Field(
        default_factory=lambda: [Stream()], min_length=1, max_length=65535
    )

    @property
    def frame_bytes(self) -> int:
        return 4 + self.width * self.height * len(self.streams) * 2


class AnimationInfo(BaseModel, frozen=True):
    frames: int
    duration_ms: int
    size: int
    width: int
    height: int
    streams: int


def encode_frames(frames: bytes, durations: list[int], geometry: Geometry) -> bytes:
    """Encode normal images, applying explicit transforms to each output stream."""
    if not 1 <= len(durations) <= 65535:
        raise ValueError('animation needs 1..65535 frames')
    stride = geometry.width * geometry.height * 2
    if len(frames) != len(durations) * stride:
        raise ValueError('RGB565 data does not match the frame count and geometry')
    if HEADER.size + len(durations) * geometry.frame_bytes > 0xFFFFFFFF:
        raise ValueError('prepared animation exceeds the 32-bit asset size')
    pixels = memoryview(frames)
    return _encode(
        ((d, pixels[i * stride : (i + 1) * stride]) for i, d in enumerate(durations)),
        geometry,
    )


def inspect_asset(data: bytes) -> AnimationInfo:
    if len(data) < HEADER.size:
        raise AnimationFormatError('truncated animation header')
    magic, version, width, height, streams, count, pixel_format, size = (
        HEADER.unpack_from(data)
    )
    if magic != b'CNSA' or version != 2 or pixel_format != 1:
        raise AnimationFormatError('expected a version-2 RGB565 CNSA animation asset')
    frame_bytes = 4 + width * height * streams * 2
    if (
        not width
        or not height
        or not streams
        or not count
        or size != len(data)
        or size != HEADER.size + count * frame_bytes
    ):
        raise AnimationFormatError('animation geometry, frame count and size disagree')
    total = 0
    for offset in range(HEADER.size, size, frame_bytes):
        (duration,) = struct.unpack_from('<I', data, offset)
        if not 1 <= duration <= 0x7FFFFFFF:
            raise AnimationFormatError('invalid animation frame duration')
        total += duration
    return AnimationInfo(
        frames=count,
        duration_ms=total,
        size=size,
        width=width,
        height=height,
        streams=streams,
    )


def prepare_movie(
    source: Path,
    geometry: Geometry,
    *,
    source_snapshots: dict[Path, bytes] | None = None,
) -> bytes:
    """Convert image animations or stills to logical output streams."""
    with Image.open(BytesIO(source_files.read(source, source_snapshots))) as image:
        if image.format not in ('GIF', 'WEBP', 'PNG', 'JPEG'):
            raise ValueError(f'{source}: expected GIF, WebP, PNG or JPEG')
        return _encode(_movie_frames(image, geometry), geometry)


def _movie_frames(
    image: Image.Image, geometry: Geometry
) -> Iterator[tuple[int, memoryview]]:
    default_duration = 100 if getattr(image, 'is_animated', False) else 1000
    for f in ImageSequence.Iterator(image):
        f.load()
        duration = int(f.info.get('duration', default_duration) or default_duration)
        scale = max(
            round(geometry.width * 1.2) / f.width,
            round(geometry.height * 1.2) / f.height,
        )
        enlarged = f.convert('RGB').resize(
            (round(f.width * scale), round(f.height * scale)),
            Image.Resampling.LANCZOS,
        )
        left = (enlarged.width - geometry.width) // 2
        top = (enlarged.height - geometry.height) // 2
        cropped = enlarged.crop(
            (left, top, left + geometry.width, top + geometry.height)
        )
        # Pack the two big-endian bytes using Pillow's channel operations.
        red, green, blue = cropped.split()
        high = ImageChops.add(red.point(RED), green.point(GREEN_HIGH))
        low = ImageChops.add(green.point(GREEN_LOW), blue.point(BLUE))
        yield duration, memoryview(Image.merge('LA', (high, low)).tobytes())


def _encode(frames: Iterator[tuple[int, memoryview]], geometry: Geometry) -> bytes:
    output = BytesIO()
    output.seek(HEADER.size)
    row_bytes = geometry.width * 2
    frame_bytes = geometry.frame_bytes
    count = 0
    for count, (duration, pixels) in enumerate(frames, 1):
        if count > 65535:
            raise ValueError('animation needs 1..65535 frames')
        if type(duration) is not int or not 1 <= duration <= 0x7FFFFFFF:
            raise ValueError('frame durations must be integers in 1..2147483647 ms')
        if output.tell() + frame_bytes > 0xFFFFFFFF:
            raise ValueError('prepared animation exceeds the 32-bit asset size')
        output.write(struct.pack('<I', duration))
        for y in range(geometry.height):
            for stream in geometry.streams:
                source_y = geometry.height - y - 1 if stream.mirror_y else y
                start = source_y * row_bytes
                row = pixels[start : start + row_bytes]
                if stream.mirror_x:
                    output.write(row.cast('H')[::-1].tobytes())
                else:
                    output.write(row)
    if not count:
        raise ValueError('animation needs 1..65535 frames')
    size = output.tell()
    output.seek(0)
    output.write(
        HEADER.pack(
            b'CNSA',
            2,
            geometry.width,
            geometry.height,
            len(geometry.streams),
            count,
            1,
            size,
        )
    )
    return output.getvalue()


RED = [i & 0xF8 for i in range(256)]
GREEN_HIGH = [i >> 5 for i in range(256)]
GREEN_LOW = [(i & 0x1C) << 3 for i in range(256)]
BLUE = [i >> 3 for i in range(256)]
HEADER = struct.Struct('<4s6HI')
