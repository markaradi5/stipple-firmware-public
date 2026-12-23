# =============================================================================
# template.py  –  puts the 3 square photos and the photo code into the receipt
# template (a black-and-white PNG designed by the team, e.g. templates/tech_expo_sdu.png).
#
# All positions in config.py (TEMPLATE_*) are in the TEMPLATE FILE's own pixels,
# measured on the original image. The template is scaled to the printer width
# (576 dots) here, and every position is scaled with it. So a new template only
# needs new numbers in config.py, no code change.
#
#   +----------------------+   <- template border
#   |  +----------------+  |
#   |  |    photo 1     |  |   TEMPLATE_PHOTO_AREA = the empty space the photos
#   |  +----------------+  |   share; the 3 squares are stacked in it with
#   |  |    photo 2     |  |   TEMPLATE_GAP between them and around them
#   |  +----------------+  |
#   |  |    photo 3     |  |
#   |  +----------------+  |
#   |  SKU: 5130030-K7M2QX |   <- code drawn character by character into the
#   +----------------------+      monospace grid of the template text
# =============================================================================

from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

import config

HERE = Path(__file__).resolve().parent


def enabled() -> bool:
    return bool(config.TEMPLATE_PATH)


@lru_cache(maxsize=1)
def _template():
    """(1-bit template at printer width, scale factor template px -> printer dots)."""
    src = Image.open(HERE / config.TEMPLATE_PATH).convert("L")
    scale = config.PRINTER_WIDTH_PX / src.width
    size = (config.PRINTER_WIDTH_PX, round(src.height * scale))
    grey = src.resize(size, Image.LANCZOS)
    return grey.point(lambda v: 255 if v >= 128 else 0).convert("1"), scale


def _photo_slots():
    """Top-left corners and side length (printer dots) of the 3 square photo slots."""
    _, s = _template()
    left, top, right, bottom = (v * s for v in config.TEMPLATE_PHOTO_AREA)
    gap = config.TEMPLATE_GAP * s
    n = config.PHOTOS_PER_SESSION
    side = int(min(right - left - 2 * gap, (bottom - top - (n + 1) * gap) / n))
    x = round(left + (right - left - side) / 2)
    free = (bottom - top) - n * side                 # spread the left-over space evenly
    step = free / (n + 1)
    return [(x, round(top + step * (i + 1) + side * i)) for i in range(n)], side


def photo_side() -> int:
    """Side length in printer dots that processing.py should make each photo."""
    return _photo_slots()[1]


def _font(px_height: int):
    """First code font that exists (Pi: DejaVu Sans Mono Bold, laptop: Consolas Bold)."""
    for path in config.CODE_FONTS:
        try:
            return ImageFont.truetype(path, px_height * 2)   # oversize, scaled down per glyph
        except OSError:
            continue
    raise OSError("none of CODE_FONTS found - install fonts-dejavu-core")


def _draw_code(strip: Image.Image, code: str, scale: float):
    """Draw the code one character per cell of the template's monospace grid.
    Each glyph is scaled to the template digits' height (and squeezed to their
    width if the font's letter is wider), then thresholded to pure black/white."""
    x0, y0 = config.TEMPLATE_CODE_FIRST_CELL       # left edge + top of the 1st code char
    cell = config.TEMPLATE_CODE_CELL * scale        # character advance
    gw = round(config.TEMPLATE_CODE_GLYPH[0] * scale)
    gh = round(config.TEMPLATE_CODE_GLYPH[1] * scale)
    font = _font(gh)
    for i, ch in enumerate(code):
        big = Image.new("L", (gh * 3, gh * 3), 255)
        ImageDraw.Draw(big).text((gh // 2, gh // 4), ch, font=font, fill=0)
        box = big.point(lambda v: 255 - v).getbbox()
        if not box:
            continue
        glyph = big.crop(box)
        w = min(gw, round(glyph.width * gh / glyph.height))   # same height, max cell width
        glyph = glyph.resize((max(1, w), gh), Image.LANCZOS)
        mask = glyph.point(lambda v: 255 if v < 128 else 0)   # ink -> paste black here
        cx = x0 * scale + i * cell + (gw - w) / 2
        strip.paste(0, (round(cx), round(y0 * scale)), mask)


def compose(dithered_frames, code: str | None) -> Image.Image:
    """The full receipt: template + square photos + code. Returns a 1-bit image."""
    tpl, scale = _template()
    strip = tpl.copy()
    slots, side = _photo_slots()
    for (x, y), photo in zip(slots, dithered_frames):
        # processing.py makes photos exactly `side` wide (or 1-2 dots less with DOT_SIZE):
        # centre each in its slot
        strip.paste(photo, (x + (side - photo.width) // 2, y + (side - photo.height) // 2))
    if code:
        _draw_code(strip, code, scale)
    return strip
