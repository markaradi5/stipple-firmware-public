# =============================================================================
# printer.py  –  prints the photo strip on the INF 80 mm thermal printer.
#
# The printer speaks ESC/POS: a stream of bytes where special "escape"
# sequences mean "print this picture", "make text big", "cut the paper" ...
# Linux exposes a USB receipt printer as the file /dev/usb/lp0 (kernel driver
# "usblp", built in), so printing = writing bytes to that file. No driver,
# no CUPS, no extra library.
#
# On a PC the job is not sent anywhere: a PNG preview and the raw byte stream
# are saved next to the session's photos so you can check them.
# =============================================================================

import logging
import os
import select
import time
from pathlib import Path

from PIL import Image, ImageOps

import config
import template
from hardware import ON_PI

log = logging.getLogger(__name__)

ESC, GS, DLE = b"\x1b", b"\x1d", b"\x10"
INIT = ESC + b"@"                    # reset the printer to its defaults
CENTER = ESC + b"a\x01"              # centre text
LEFT = ESC + b"a\x00"
BIG = ESC + b"!\x30"                 # double height + double width text
NORMAL = ESC + b"!\x00"
CUT = GS + b"V\x42\x00"              # feed to the cutter, then partial cut
PAPER_STATUS = DLE + b"\x04\x04"     # "tell me about the paper sensor" (1 byte answer)
BAND_ROWS = 255                      # send big pictures in strips of <=255 rows


def build_strip(dithered_frames, code: str | None = None) -> Image.Image:
    """One tall 1-bit image for the printer.
    With a template (config.TEMPLATE_PATH): photos + code placed into it (template.py).
    Without: the photos stacked under each other with a white gap."""
    if template.enabled():
        return template.compose(dithered_frames, code)
    w = config.PRINTER_WIDTH_PX
    gap = config.PRINT_GAP_PX
    height = sum(f.height for f in dithered_frames) + gap * (len(dithered_frames) - 1)
    strip = Image.new("1", (w, height), 1)              # 1 = white in Pillow's 1-bit mode
    y = 0
    for f in dithered_frames:
        strip.paste(f, ((w - f.width) // 2, y))
        y += f.height + gap
    return strip


def raster_bytes(img: Image.Image) -> bytes:
    """ESC/POS 'GS v 0' raster commands for a 1-bit image.
    Pillow stores white as bit 1, the printer wants BLACK as bit 1 -> invert."""
    img = img.convert("1")
    if img.width % 8:
        raise ValueError("image width must be a multiple of 8")
    row_bytes = img.width // 8
    out = bytearray()
    for top in range(0, img.height, BAND_ROWS):          # one command per band of rows
        band = img.crop((0, top, img.width, min(top + BAND_ROWS, img.height)))
        data = bytes(b ^ 0xFF for b in band.tobytes())   # invert: black = 1
        out += GS + b"v0\x00"                            # GS v 0, mode 0 (normal size)
        out += bytes([row_bytes & 0xFF, row_bytes >> 8,  # width in bytes  (xL xH)
                      band.height & 0xFF, band.height >> 8])  # height in rows (yL yH)
        out += data
    return bytes(out)


class Printer:
    def __init__(self):
        self.path = config.PRINTER_DEVICE

    # ------------------------------------------------------------------ status
    def wait_until_present(self, timeout=config.PRINTER_BOOT_S) -> bool:
        """After the printer branch switches on, the printer needs a few seconds to boot
        and appear as /dev/usb/lp0."""
        if not ON_PI:
            return True
        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout:
            if os.path.exists(self.path):
                return True
            time.sleep(0.2)
        log.error("Printer not found at %s (USB cable? printer branch on?)", self.path)
        return False

    def paper_status(self) -> str:
        """'ok', 'out' or 'unknown'. Sends DLE EOT 4 and reads the 1-byte answer.
        Bits 5+6 set = paper end. Some cheap printers don't answer -> 'unknown'."""
        if not ON_PI or not config.PAPER_CHECK:
            return "ok"
        if not os.path.exists(self.path):
            return "out"
        try:
            fd = os.open(self.path, os.O_RDWR | os.O_NONBLOCK)
        except OSError as e:
            log.warning("Cannot open printer for status: %s", e)
            return "unknown"
        try:
            os.write(fd, PAPER_STATUS)
            ready, _, _ = select.select([fd], [], [], 0.5)   # wait max 0.5 s for an answer
            if not ready:
                return "unknown"
            answer = os.read(fd, 1)
            if not answer:
                return "unknown"
            return "out" if answer[0] & 0x60 else "ok"
        except OSError:
            return "unknown"
        finally:
            os.close(fd)

    # ------------------------------------------------------------------ printing
    def job_bytes(self, strip: Image.Image, code: str | None) -> bytes:
        """The complete byte stream for one strip."""
        job = INIT + raster_bytes(strip) + b"\n"
        if code and config.PRINT_CODE and not template.enabled():   # template has it already
            job += CENTER + NORMAL + b"Your photo code\n" + BIG + code.encode("ascii") + b"\n" + NORMAL
            if config.PRINT_SITE_TEXT:
                job += config.PRINT_SITE_TEXT.encode("ascii", "replace") + b"\n"
            job += LEFT
        job += b"\n\n\n"                                  # a little paper below the text
        if config.PRINT_CUT:
            job += CUT
        return job

    def print_strip(self, strip: Image.Image, code: str | None, preview_dir: Path | None = None):
        job = self.job_bytes(strip, code)
        if not ON_PI:
            # simulation: keep a preview + the raw bytes instead of printing
            if preview_dir:
                preview_dir.mkdir(parents=True, exist_ok=True)
                strip.save(preview_dir / "print_preview.png")
                (preview_dir / "print_job.bin").write_bytes(job)
            log.info("SIM printed %d x %d strip (%d KB ESC/POS) for code %s",
                     strip.width, strip.height, len(job) // 1024, code)
            return
        t0 = time.monotonic()
        with open(self.path, "wb", buffering=0) as f:     # unbuffered: bytes go straight out
            view = memoryview(job)
            while view:                                   # write() may take only part of it
                n = f.write(view)
                view = view[n:]
        log.info("Printed %d x %d strip for code %s in %.1f s",
                 strip.width, strip.height, code, time.monotonic() - t0)
