# =============================================================================
# processing.py  –  turns a colour photo into a printable black-and-white image.
#
# Steps (requirement F4):  colour -> greyscale -> more contrast ->
#                          resize to exact printer width -> sharpen -> 1-bit dither
# =============================================================================

from PIL import Image, ImageEnhance, ImageFilter, ImageOps

import config
import template


def process(colour: Image.Image):
    """Return (grey, dithered) versions of one colour photo.

    grey     : 8-bit greyscale image at printer width, sharpened = exactly what
               gets dithered (for checking/tuning)
    dithered : 1-bit image (only pure black and pure white dots) = what
               a thermal printer can actually print
    """
    # 0) Square crop: keep the centre of the 16:9 camera frame (2304x1296 -> 1296x1296).
    #    Done first, so lamps cut off at the sides don't affect the auto-contrast.
    if config.PHOTO_SQUARE:
        side = min(colour.size)
        left = (colour.width - side) // 2
        top = (colour.height - side) // 2
        colour = colour.crop((left, top, left + side, top + side))

    # 1) Greyscale: throw away colour, keep brightness (0 = black, 255 = white)
    grey = ImageOps.grayscale(colour)

    # 2) Auto-contrast: stretch the darkest pixels to black and the brightest
    #    to white, ignoring the extreme CONTRAST_CUTOFF_PERCENT on each side
    #    (so one bright lamp in the background doesn't ruin it).
    grey = ImageOps.autocontrast(grey, cutoff=config.CONTRAST_CUTOFF_PERCENT)

    # 3) A little extra contrast – faces survive 1-bit dithering better
    grey = ImageEnhance.Contrast(grey).enhance(config.EXTRA_CONTRAST)

    # 4) Resize, keeping the shape (aspect ratio). LANCZOS = high-quality downscaling.
    #    DOT_SIZE 1: straight to printer width (576 px), one image pixel = one printer dot.
    #    DOT_SIZE 2/3: to 1/2 or 1/3 of that; after dithering each pixel is blown up to a
    #    2x2 / 3x3 block of printer dots -> bigger, clearly visible stipple dots.
    #    With a template the photo must fit its square slot instead of the full width.
    #    DOT_SIZE may be a fraction (e.g. 1.5): the blow-up then alternates 1- and
    #    2-dot blocks, which averages out to 1.5 (a printer dot can't be split).
    dot = max(1.0, float(config.DOT_SIZE))
    if config.DITHER_MODE == "plus":
        dot = plus_cell_size()          # one image pixel = one "+" cell
    target = template.photo_side() if template.enabled() else config.PRINTER_WIDTH_PX
    width = int(target / dot)
    height = round(grey.height * width / grey.width)
    grey = grey.resize((width, height), Image.LANCZOS)

    # 5) Sharpen: shrinking 2304 -> 576 px softens edges; an unsharp mask boosts
    #    the brightness difference across edges so outlines survive the dither.
    if config.SHARPEN_PERCENT > 0:
        grey = grey.filter(ImageFilter.UnsharpMask(radius=config.SHARPEN_RADIUS,
                                                   percent=config.SHARPEN_PERCENT,
                                                   threshold=2))

    # 6) Dither to 1 bit: grey areas become patterns of dots (the "stipple" look).
    if config.DITHER_MODE == "plus":
        dithered = plus_render(grey)    # already at full size: cells of printer dots
    elif config.DITHER_MODE == "atkinson":
        dithered = atkinson(grey)
    else:
        dithered = grey.convert("1", dither=Image.Dither.FLOYDSTEINBERG)

    # 7) Big dots: scale back up to printer width. NEAREST copies each pixel into a
    #    dot x dot block (no smoothing), so the dots stay sharp-edged squares.
    if dot > 1:
        full = (round(width * dot), round(height * dot))
        grey = grey.resize(full, Image.NEAREST)
        if config.DITHER_MODE != "plus":
            dithered = dithered.resize(full, Image.NEAREST)

    return grey, dithered


# -----------------------------------------------------------------------------
# "plus" mode: the photo is built from little "+" shapes instead of stipple dots.
# Every image pixel becomes one cell of 3x3 pattern dots (+ PLUS_GAP blank dots on
# the right and bottom). Light = empty, then a centre dot, then a "+" of 5 dots,
# dark = the "+" with its corners filled (a solid 3x3 block). With a gap, the
# darkest level also fills the gap. The levels are chosen with error diffusion
# (Floyd-Steinberg on the cell grid), so gradients stay smooth.
# -----------------------------------------------------------------------------
_PLUS_3 = [                       # 1 = black dot
    [0, 0, 0, 0, 0, 0, 0, 0, 0],  # empty
    [0, 0, 0, 0, 1, 0, 0, 0, 0],  # centre dot
    [0, 1, 0, 1, 1, 1, 0, 1, 0],  # "+"  (5 dots)
    [1, 1, 1, 1, 1, 1, 1, 1, 1],  # "+" with the corners filled (9 dots)
]


def plus_cell_size() -> int:
    """Size of one "+" cell in printer dots."""
    return (3 + config.PLUS_GAP) * config.PLUS_SCALE


def _plus_patterns():
    """(darkness 0..1, cell pattern as rows of 0/1) for each level."""
    g = config.PLUS_GAP
    n = 3 + g
    levels = []
    for p in _PLUS_3:
        cell = [[0] * n for _ in range(n)]
        for i, v in enumerate(p):
            cell[i // 3][i % 3] = v
        levels.append(cell)
    if g:                                   # darkest: the whole cell, gap included
        levels.append([[1] * n for _ in range(n)])
    return [(sum(map(sum, c)) / (n * n), c) for c in levels]


def plus_render(grey: Image.Image) -> Image.Image:
    """grey: one pixel per cell. Returns the 1-bit image at cell size x pixels."""
    w, h = grey.size
    levels = _plus_patterns()
    values = [lv for lv, _ in levels]                   # darkness of each level, rising
    # a level is picked when the wanted darkness is below the midpoint to the next one
    mids = [(a + b) / 2 for a, b in zip(values, values[1:])]
    last = len(values) - 1
    dark = [1.0 - v / 255.0 for v in grey.tobytes()]   # 0 = white, 1 = black
    choice = bytearray(w * h)
    for y in range(h):
        row = y * w
        for x in range(w):
            i = row + x
            want = dark[i]
            k = 0
            while k < last and want >= mids[k]:
                k += 1
            choice[i] = k
            err = want - values[k]
            if err:
                if x + 1 < w:
                    dark[i + 1] += err * 0.4375         # 7/16
                if y + 1 < h:
                    if x > 0:
                        dark[i + w - 1] += err * 0.1875  # 3/16
                    dark[i + w] += err * 0.3125          # 5/16
                    if x + 1 < w:
                        dark[i + w + 1] += err * 0.0625  # 1/16
    # stamp: one ready-made tile per level, pasted into the output (fast, in C)
    cw = (3 + config.PLUS_GAP) * config.PLUS_SCALE      # cell width in printer dots
    tiles = []
    for _, pattern in levels:
        n = len(pattern)
        t = Image.frombytes("L", (n, n), bytes(0 if v else 255 for r in pattern for v in r))
        tiles.append(t.resize((cw, cw), Image.NEAREST))
    out = Image.new("L", (w * cw, h * cw), 255)
    for y in range(h):
        row = y * w
        for x in range(w):
            k = choice[row + x]
            if k:
                out.paste(tiles[k], (x * cw, y * cw))
    return out.convert("1", dither=Image.Dither.NONE)
