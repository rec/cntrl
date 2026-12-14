"""Export an offline comparison of CNTRL's bundled fonts."""

import sys
from base64 import b64encode
from html import escape
from io import BytesIO
from pathlib import Path
from typing import Annotated

import tyro
from PIL import Image
from pydantic import BaseModel, Field

from ..fonts.bitmap import BitmapRaster
from ..fonts.catalogue import bundled_sources
from ..fonts.outline import MissingGlyphs, Outline, Raster
from . import setup_sync_store


class FontBook(BaseModel, frozen=True):
    """Render sample text in every bundled font and write a self-contained HTML page."""

    text: Annotated[list[str], tyro.conf.Positional, Field(min_length=1)]
    font_size: int = Field(default=16, ge=1, le=255)
    """Sample size in pixels for outline fonts."""


class FontBookError(ValueError):
    """A font book could not be generated or saved."""


def run(command: FontBook) -> None:
    text = ' '.join(command.text)
    if not text.strip():
        raise FontBookError('Enter some text to render.')
    output = Path('font-book.html')
    try:
        html = render_book(text, command.font_size).encode('utf-8')
        if sys.stdout.isatty():
            setup_sync_store.replace(output, html)
            print(f'Wrote {output}')
        else:
            sys.stdout.buffer.write(html)
            sys.stdout.buffer.flush()
    except (OSError, ValueError) as error:
        raise FontBookError(str(error)) from error


def render_book(text: str, size: int) -> str:
    fonts = bundled_sources()
    bitmap = Path(__file__).parents[1] / 'fonts/bitmap_samples/TamzenBold7x13.cfont'
    sections = []
    for name in sorted([*fonts, bitmap.stem], key=str.casefold):
        if name == bitmap.stem:
            raster = BitmapRaster(bitmap)
            native_size = next(iter(raster.characters))
            label = f'{name} · {native_size} px (native bitmap)'
            missing = sorted(set(text) - raster.characters[native_size].keys())
            sample = (
                missing_sample(MissingGlyphs(missing))
                if missing
                else specimen(raster, native_size, text)
            )
        else:
            label = f'{name} · {size} px'
            try:
                outline = Outline(
                    fonts[name], hinting='auto', require_pinned_freetype=False
                )
                sample = specimen(outline, size, text)
            except MissingGlyphs as error:
                sample = missing_sample(error)
        sections.append(f'<section><h2>{escape(label)}</h2>{sample}</section>')
    return (
        HTML_HEADER
        + f'<h1>CNTRL font book</h1><p class="sample">{escape(text)}</p>\n'
        + '\n'.join(sections)
        + '\n</main>\n</body>\n</html>\n'
    )


def missing_sample(error: MissingGlyphs) -> str:
    return f'<p>Missing glyphs: {escape(str(error))}</p>'


def specimen(raster: Raster, size: int, text: str) -> str:
    run = raster.shape(size, text)
    image = Image.new('1', (max(1, run.width) + 2, max(1, run.bottom - run.top) + 2), 1)
    for identifier, x, y in run.positions:
        glyph = raster.glyph(size, identifier)
        if glyph.pixels:
            mask = Image.frombytes('1', (glyph.width, glyph.height), glyph.pixels)
            image.paste(
                0, (1 + x + glyph.left - run.left, 1 + y - glyph.top - run.top), mask
            )
    with BytesIO() as data:
        image.save(data, format='PNG')
        source = 'data:image/png;base64,' + b64encode(data.getvalue()).decode('ascii')
    return (
        '<div class="specimens">'
        + ''.join(
            f'<figure><figcaption>{scale}×</figcaption><img src="{source}" '
            f'width="{image.width * scale}" height="{image.height * scale}" '
            f'alt="{escape(text)}"></figure>'
            for scale in (1, 4)
        )
        + '</div>'
    )


HTML_HEADER = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>CNTRL font book</title>
<style>
body { margin: 0; font: 1rem system-ui, sans-serif; color: #242424;
       background: #f7f6f2; }
main { max-width: 62rem; margin: auto; padding: 1rem; }
h1 { margin: .5rem 0; }
.sample { white-space: pre-wrap; overflow-wrap: anywhere; }
section { margin-block: 1.25rem; padding: 1rem; background: white;
          border: 1px solid #ddd; }
h2 { font-size: 1rem; margin: 0 0 .75rem; }
.specimens { display: flex; flex-wrap: wrap; align-items: flex-start; gap: 1.25rem; }
figure { margin: 0; max-width: 100%; overflow-x: auto; }
figcaption { font-size: .75rem; margin-bottom: .35rem; }
img { display: block; image-rendering: pixelated; }
</style>
</head>
<body>
<main>
"""
