"""Compile exact show text into portable, sparse SD font assets."""

import struct
from pathlib import Path
from zlib import crc32

from .. import source_files
from ..browser import models
from .bitmap import BitmapRaster
from .catalogue import SIZES, bundled_sources
from .outline import CHARACTER, GLYPH, POSITION, RUN, MissingGlyphs, Outline, Raster


class FontDecodeError(ValueError):
    """A sparse bitmap font asset has invalid wire data."""


def pack(
    outline: Raster,
    selected: dict[int, list[str]],
    metrics: dict[int, models.FontMetrics] | None = None,
    *,
    runtime_characters: str = '-0123456789',
    hinted_advances: bool = False,
    prepared_runs: bool = True,
) -> bytes:
    entries = []
    for size, texts in sorted(selected.items()):
        runs = {t: outline.shape(size, t) for t in sorted(set(texts))}
        identifiers = sorted({p[0] for r in runs.values() for p in r.positions})
        glyphs = [outline.glyph(size, i) for i in identifiers]
        index = bytearray()
        pixels = bytearray()
        for g in glyphs:
            index.extend(
                GLYPH.pack(g.identifier, g.width, g.height, g.left, g.top, len(pixels))
            )
            pixels.extend(g.pixels)
        # Numbers change on the pedal. Reserve their individual glyphs and
        # advances; all other text is drawn using its complete prepared run.
        characters = [t for t in runs if len(t) == 1 and t in runtime_characters]
        for c in characters:
            r = runs[c]
            if len(r.positions) != 1:
                raise ValueError(f'cannot use {c!r} as a runtime glyph')
            index.extend(
                CHARACTER.pack(
                    ord(c),
                    identifiers.index(r.positions[0][0]),
                    round(outline.glyph(size, r.positions[0][0]).advance)
                    if hinted_advances
                    else r.width,
                )
            )
        for text, run in runs.items() if prepared_runs else []:
            encoded = text.encode('utf-8')
            index.extend(
                RUN.pack(len(encoded), run.left, run.width, len(run.positions))
            )
            index.extend(encoded)
            for identifier, x, y in run.positions:
                index.extend(POSITION.pack(identifiers.index(identifier), x, y))
        top = min((r.top for r in runs.values()), default=0)
        bottom = max(1, max((r.bottom for r in runs.values()), default=0))
        if isinstance(outline, Outline):
            bottom = max(bottom, outline.descent(size))
        height, baseline = (
            (metrics[size].line_height, metrics[size].top)
            if metrics
            else (max(1, bottom - top), -top)
        )
        fields = [
            size,
            2,
            0,
            0,
            0,
            0,
            0,
            *struct.pack(
                '<HHH', len(glyphs), len(runs) if prepared_runs else 0, len(characters)
            ),
            height,
            baseline,
        ]
        if any(not 0 <= v <= 255 for v in fields):
            raise ValueError('font metrics exceed display limits')
        entries.append(ENTRY.pack(*fields, len(index), len(pixels)) + index + pixels)
    return HEADER.pack(b'CFN2', len(entries)) + b''.join(entries)


def entries(data: bytes) -> dict[int, tuple[list[int], bytes, bytes]]:
    if not 8 <= len(data) <= MAX_ASSET:
        raise FontDecodeError('font asset exceeds 2 MiB or is truncated')
    magic, count = HEADER.unpack_from(data)
    if magic != b'CFN2' or not 1 <= count <= 255:
        raise FontDecodeError('invalid font asset header')
    result = {}
    offset = HEADER.size
    for _ in range(count):
        if offset + ENTRY.size > len(data):
            raise FontDecodeError('truncated font descriptor')
        fields = list(ENTRY.unpack_from(data, offset))
        size, ni, nd = fields[0], fields[-2], fields[-1]
        offset += ENTRY.size
        if (
            not size
            or size in result
            or fields[1:7] != [2, 0, 0, 0, 0, 0]
            or not fields[13]
            or offset + ni + nd > len(data)
        ):
            raise FontDecodeError('invalid font descriptor')
        result[size] = (
            fields,
            data[offset : offset + ni],
            data[offset + ni : offset + ni + nd],
        )
        offset += ni + nd
    if offset != len(data):
        raise FontDecodeError('trailing font asset data')
    return result


def decode(data: bytes, name: str, key: int) -> models.FontFace:
    sizes = {}
    try:
        for size, (f, index, pixels) in entries(data).items():
            ng, nr, nc = struct.unpack('<HHH', bytes(f[7:13]))
            glyphs = []
            offset = 0
            previous = -1
            pixel_end = 0
            for _ in range(ng):
                identifier, w, h, left, _top, start = GLYPH.unpack_from(index, offset)
                end = start + (w + 7) // 8 * h
                if identifier <= previous or start != pixel_end or end > len(pixels):
                    raise FontDecodeError('invalid sparse glyph')
                previous, pixel_end = identifier, end
                glyphs.append((w, left))
                offset += GLYPH.size
            if pixel_end != len(pixels):
                raise FontDecodeError('trailing font pixels')
            characters = {}
            for _ in range(nc):
                code, glyph, advance = CHARACTER.unpack_from(index, offset)
                if (
                    glyph >= ng
                    or code < 32
                    or 127 <= code < 160
                    or code > 0x10FFFF
                    or 0xD800 <= code <= 0xDFFF
                    or chr(code) in characters
                    or advance < 0
                ):
                    raise FontDecodeError('invalid runtime character')
                w, left = glyphs[glyph]
                characters[chr(code)] = [advance, left, w]
                offset += CHARACTER.size
            runs = {}
            for _ in range(nr):
                n, left, width, count = RUN.unpack_from(index, offset)
                offset += RUN.size
                if n > 63 or offset + n + count * POSITION.size > len(index):
                    raise FontDecodeError('truncated font run')
                text = index[offset : offset + n].decode('utf-8')
                if (
                    text in runs
                    or any(ord(c) < 32 or ord(c) == 127 for c in text)
                    or width < 0
                ):
                    raise FontDecodeError('invalid font run')
                runs[text] = [left, width]
                offset += n
                for _ in range(count):
                    glyph, x, y = POSITION.unpack_from(index, offset)
                    if glyph >= ng or abs(x) > 32700 or abs(y) > 32700:
                        raise FontDecodeError('invalid glyph position')
                    offset += POSITION.size
            if offset != len(index):
                raise FontDecodeError('trailing font index data')
            sizes[size] = models.FontMetrics(
                line_height=f[13], top=f[14], runs=runs, characters=characters
            )
    except (struct.error, UnicodeError, OverflowError) as error:
        raise FontDecodeError(f'{name}: truncated or invalid sparse font') from error
    return models.FontFace(name=name, id=255, asset=key, sizes=sizes)


class Preparation:
    def __init__(
        self,
        show: models.Setup,
        target: models.Target,
        requests: list[tuple[int, str, models.Style, int, int, int]],
        contexts: list[str],
        source_snapshots: dict[Path, bytes] | None = None,
    ) -> None:
        self.outlines: dict[str, Outline | BitmapRaster] = {}
        self.data: dict[str, bytes] = {}
        self.selected: dict[str, dict[int, list[str]]] = {}
        self.names: list[str] = []
        variants: dict[str, tuple[str, float]] = {}
        defaults = {f.name: f.horizontal_scale for f in target.fonts}
        names: dict[str, list[str]] = {}
        locations: dict[tuple[str, str], list[str]] = {}
        for (code, text, style, *_), context in zip(requests, contexts, strict=True):
            family = style.font_name or 'Arimo'
            scale = style.horizontal_scale
            if scale is None:
                scale = defaults.get(family, 1.0)
            name = family if scale == 1 else f'{family}@{scale}x'
            self.names.append(name)
            variants[name] = family, scale
            texts = [text] + (
                list(NUMBERS)
                if code in NUMERIC_FIELDS
                else ['true', 'false']
                if code == 18
                else [*NUMBERS, '?', 'true', 'false']
                if code == 26
                else list(SWITCH_STATES)
                if code == 22
                else []
            )
            names.setdefault(name, []).extend(texts)
            for t in texts:
                locations.setdefault((name, t), []).append(context)
        builtins = bundled_sources()
        resources = {n: Path(p) for n, p in target.font_sources.items()}
        faces = {f.name: f for f in target.fonts}
        errors = []
        for name, texts in names.items():
            family, scale = variants[name]
            source = show.fonts.get(name, show.fonts.get(family))
            resource = resources.get(family)
            embedded = (
                source is None
                and family in faces
                and scale == defaults.get(family, 1.0)
                and (
                    family in target.ui_fonts
                    and (
                        any(m.characters for m in faces[family].sizes.values())
                        or all(32 <= ord(c) < 127 for t in texts for c in t)
                    )
                    or resource is not None
                    and resource.suffix == '.cfont'
                    and any(m.characters for m in faces[family].sizes.values())
                )
            )
            # Preserve authored Unicode outside the shared repertoire through
            # the existing sparse outline path, at the target's declared sizes.
            requires_outline = (
                embedded
                and family in builtins
                and not all(
                    any(
                        t in m.runs
                        or m.characters
                        and all(c in m.characters for c in t)
                        or not m.characters
                        and all(32 <= ord(c) < 127 for c in t)
                        for m in faces[family].sizes.values()
                    )
                    for t in texts
                )
            )
            if embedded and not requires_outline:
                face = faces[family].model_copy(update={'name': name})
                for t in sorted(set(texts)):
                    if not any(
                        t in m.runs
                        or m.characters
                        and all(c in m.characters for c in t)
                        or not m.characters
                        and all(32 <= ord(c) < 127 for c in t)
                        for m in face.sizes.values()
                    ):
                        missing = sorted(
                            {
                                c
                                for c in t
                                if not any(
                                    c in m.characters for m in face.sizes.values()
                                )
                            },
                            key=ord,
                        )
                        errors.append(
                            f'{name}: {MissingGlyphs(missing)} '
                            f'({", ".join(locations[name, t])})'
                        )
                faces[name] = face
                continue
            if requires_outline:
                path = builtins[family]
            elif source is not None:
                path = Path(source)
            elif resource is not None:
                path = (
                    resource
                    if resource.suffix.lower() != '.cfont'
                    or family not in target.ui_fonts
                    else None
                )
            else:
                path = builtins.get(family)
            native = (
                not requires_outline
                and source is None
                and resource is not None
                and resource.suffix.lower() == '.cfont'
                and scale != 1
            )
            if native:
                path = resource
            if path is None:
                if name not in faces:
                    errors.append(f'unknown font {name!r}')
                else:
                    for t in sorted(set(texts)):
                        missing = sorted(
                            {c for c in t if not 32 <= ord(c) <= 126}, key=ord
                        )
                        if missing:
                            errors.append(
                                f'{name}: {MissingGlyphs(missing)} '
                                f'({", ".join(dict.fromkeys(locations[name, t]))})'
                            )
                continue
            if (
                family in show.fonts
                and family in faces
                and family not in builtins
                and path.suffix != '.cfont'
            ):
                errors.append(f'{name}: font name already exists')
                continue
            if path.suffix == '.cfont' and not native:
                if scale != 1 and name not in show.fonts:
                    raise ValueError(
                        f'{family}: changing a compiled font scale '
                        'requires its original font file'
                    )
                data = source_files.read(path, source_snapshots)
                face = decode(data, name, crc32(data))
                self.data[name] = data
                for t in set(texts):
                    if not any(
                        t in m.runs
                        or (m.characters and all(c in m.characters for c in t))
                        for m in face.sizes.values()
                    ):
                        errors.append(
                            f'{name}: text {t!r} is absent from the compiled font; '
                            f'rebuild with its original font file '
                            f'({", ".join(dict.fromkeys(locations[name, t]))})'
                        )
            else:
                outline = (
                    BitmapRaster(path, scale, source_snapshots=source_snapshots)
                    if native
                    else Outline(path, scale, source_snapshots=source_snapshots)
                )
                self.outlines[name] = outline
                available_sizes = (
                    outline.tables
                    if isinstance(outline, BitmapRaster)
                    else faces[family].sizes
                    if source is None and resource is not None and family in faces
                    else SIZES
                )
                valid = []
                validation_size = next(iter(available_sizes))
                for t in sorted(set(texts)):
                    try:
                        outline.shape(validation_size, t)
                        valid.append(t)
                    except ValueError as error:
                        errors.append(
                            f'{name}: {error} ({", ".join(locations[name, t])})'
                        )
                sizes = {}
                for s in available_sizes:
                    runs = {t: outline.shape(s, t) for t in valid}
                    top = min((r.top for r in runs.values()), default=0)
                    bottom = max(1, max((r.bottom for r in runs.values()), default=0))
                    if isinstance(outline, Outline):
                        bottom = max(bottom, outline.descent(s))
                    sizes[s] = models.FontMetrics(
                        line_height=max(1, bottom - top),
                        top=-top,
                        runs={t: [r.left, r.width] for t, r in runs.items()},
                    )
                face = models.FontFace(name=name, id=255, sizes=sizes)
            faces[name] = face
        if errors:
            raise ValueError('\n'.join(errors))
        self.target = target.model_copy(update={'fonts': list(faces.values())})
        self.show = show

    def use(self, name: str, size: int, code: int, text: str) -> None:
        if name not in self.outlines and name not in self.data:
            return
        texts = self.selected.setdefault(name, {}).setdefault(size, [])
        texts.append(text)
        texts.extend(
            list(NUMBERS)
            if code in NUMERIC_FIELDS
            else ['true', 'false']
            if code == 18
            else [*NUMBERS, '?', 'true', 'false']
            if code == 26
            else list(SWITCH_STATES)
            if code == 22
            else []
        )

    def finish(self) -> tuple[models.Setup, dict[str, int], dict[int, bytes]]:
        keys = {}
        assets = {}
        paths = {}
        for name, selected in self.selected.items():
            data = (
                self.data[name]
                if name in self.data
                else pack(
                    self.outlines[name],
                    selected,
                    next(f.sizes for f in self.target.fonts if f.name == name),
                )
            )
            key = crc32(data)
            if not key or key in assets and assets[key] != data:
                raise ValueError('font checksum collision or reserved checksum')
            decode(data, name, key)
            keys[name] = key
            assets[key] = data
            paths[name] = f'fonts/{key:08x}.cfont'
        return self.show.model_copy(update={'fonts': paths}), keys, assets


HEADER = struct.Struct('<4sI')
ENTRY = struct.Struct('<15BII')
MAX_ASSET = 2 * 1024 * 1024
NUMBERS = '-0123456789'
NUMERIC_FIELDS = (2, 3, 4, 5, 16, 17, 19, 20, 21, 24)
SWITCH_STATES = (
    'Off',
    'On',
    'Pending',
    'Completed locally',
    'Unknown remote state',
    'Failed / unknown',
)
