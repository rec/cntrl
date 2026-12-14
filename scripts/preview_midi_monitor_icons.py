"""Render the 8 × 8 MIDI Monitor icon drafts at native size and 3×.

Run with: uv run --no-sync python -m scripts.preview_midi_monitor_icons
"""

import tomllib
from pathlib import Path

import tyro
from PIL import Image, ImageDraw
from pydantic import BaseModel

from cntrl.fonts.catalogue import bundled_sources
from cntrl.fonts.outline import Outline


class PreviewMidiMonitorIcons(BaseModel, frozen=True):
    output: Path = Path('build/midi-monitor-icons')


def draw_text(
    image: Image.Image,
    outline: Outline,
    text: str,
    size: int,
    x: int,
    y: int,
    height: int,
    color: str,
) -> None:
    glyphs = [outline.glyph(size, outline.face.get_char_index(ord(c))) for c in text]
    top = max(g.top for g in glyphs)
    bottom = min(g.top - g.height for g in glyphs if g.height)
    baseline = y + (height - (top - bottom)) // 2 + top
    for glyph in glyphs:
        if glyph.pixels:
            mask = Image.frombytes('1', (glyph.width, glyph.height), glyph.pixels)
            origin = (x + glyph.left, baseline - glyph.top)
            if origin[0] + glyph.width > image.width:
                raise ValueError(f'{text!r} does not fit at {size} px')
            image.paste(color, origin, mask)
        x += round(glyph.advance)


def render(icons: dict[str, str], outline: Outline, size: int) -> Image.Image:
    width, header, row_height = 160, 16, size + 2
    image = Image.new('RGB', (width, header + len(icons) * row_height + 3), '#fff8d8')
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, width - 1, header - 1), fill='black')
    draw_text(
        image,
        outline,
        f'{size} px text / {row_height} px rows',
        10,
        5,
        0,
        header,
        'white',
    )
    for index, (label, bitmap) in enumerate(icons.items()):
        rows = bitmap.splitlines()
        if len(rows) != 8 or any(len(r) != 8 or set(r) - {'.', '#'} for r in rows):
            raise ValueError(
                f'{label!r} must contain eight rows of eight . or # pixels'
            )
        y = header + index * row_height
        top = y + (row_height - 8) // 2
        for dy, row in enumerate(rows):
            for dx, pixel in enumerate(row):
                if pixel == '#':
                    draw.point((5 + dx, top + dy), fill='black')
        draw_text(image, outline, label, size, 17, y, row_height, 'black')
    return image


def main() -> None:
    options = tyro.cli(PreviewMidiMonitorIcons)
    root = Path(__file__).resolve().parents[1]
    with (root / 'firmware/assets/midi-monitor-icons.toml').open('rb') as file:
        icons = tomllib.load(file)
    outline = Outline(bundled_sources()['Arimo'], hinting='auto')
    small, large = (render(icons, outline, s) for s in (8, 10))
    comparison = Image.new(
        'RGB', (small.width + 8 + large.width, large.height), '#ffffff'
    )
    comparison.paste(small, (0, 0))
    comparison.paste(large, (small.width + 8, 0))

    options.output.mkdir(parents=True, exist_ok=True)
    small.save(options.output / '8px.png')
    large.save(options.output / '10px.png')
    comparison.save(options.output / 'actual.png')
    comparison.resize(
        (comparison.width * 3, comparison.height * 3), Image.Resampling.NEAREST
    ).save(options.output / 'zoom.png')


if __name__ == '__main__':
    main()
