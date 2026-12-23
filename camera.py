# =============================================================================
# camera.py  –  takes photos with the Raspberry Pi Camera Module 3.
#
# The heavy lifting (sensor, exposure, autofocus, colour) is done by the
# Picamera2 library that comes with Raspberry Pi OS. We only ask for pictures.
# On a laptop a generated test picture is returned instead.
# =============================================================================

import logging
import time
from datetime import datetime

from PIL import Image, ImageDraw   # Pillow: the standard Python image library

import config
from hardware import ON_PI

log = logging.getLogger(__name__)


class Camera:
    def __init__(self):
        self._cam = None
        self._count = 0
        if ON_PI:
            try:
                self._start_pi_camera()
            except Exception as e:
                if config.CAMERA_REQUIRED:
                    raise
                # CAMERA_REQUIRED = False: carry on without a camera
                self._cam = None
                log.warning("NO CAMERA (%s) - using test pictures instead", e)
        else:
            log.info("Camera simulated (generated test pictures)")

    def _start_pi_camera(self):
            from picamera2 import Picamera2      # preinstalled on Raspberry Pi OS
            from libcamera import controls       # names for camera settings

            self._cam = Picamera2()
            # "still" configuration = optimised for single photos (not video).
            # buffer_count=2 keeps memory use low on the Pi 3B+.
            cfg = self._cam.create_still_configuration(
                main={"size": config.CAPTURE_SIZE}, buffer_count=2)
            self._cam.configure(cfg)
            # Camera Module 3 has autofocus. "Auto" mode = focus only when asked:
            # focus() runs one full sweep right before each burst of photos, so the
            # lens is sharp on whoever stands there at that moment.
            self._cam.set_controls({"AfMode": controls.AfModeEnum.Auto})
            self._cam.start()
            # give auto-exposure / white balance / focus a moment to settle
            time.sleep(1.0)
            log.info("Camera Module 3 started at %dx%d", *config.CAPTURE_SIZE)

    def focus(self):
        """One full autofocus sweep (~0.5-1 s). Called once right before a burst of
        photos; the lens then stays at that distance ("Auto" mode) for the burst."""
        if self._cam is None:
            return
        t0 = time.monotonic()
        focused = self._cam.autofocus_cycle()       # blocks until the lens has focused
        log.info("Autofocus %s in %.1f s", "OK" if focused else "FAILED", time.monotonic() - t0)

    def capture(self) -> Image.Image:
        """Take one photo and return it as a Pillow image, kept in RAM only."""
        self._count += 1
        if self._cam is not None:
            # capture_image returns a Pillow image straight from memory –
            # nothing is written to the SD card here.
            img = self._cam.capture_image("main").convert("RGB")
        else:
            img = self._fake_photo()
        log.info("Captured photo #%d (%dx%d)", self._count, img.width, img.height)
        return img

    def _fake_photo(self) -> Image.Image:
        """Simulation: load MOCK_IMAGE_PATH, or draw a gradient test picture."""
        if config.MOCK_IMAGE_PATH:
            return Image.open(config.MOCK_IMAGE_PATH).convert("RGB")
        w, h = config.CAPTURE_SIZE
        img = Image.linear_gradient("L").resize((w, h)).convert("RGB")
        draw = ImageDraw.Draw(img)
        draw.ellipse((w * 0.35, h * 0.15, w * 0.65, h * 0.85), fill=(200, 160, 130))  # a "face"
        draw.text((40, 40), f"TEST PHOTO {self._count}  {datetime.now():%H:%M:%S}",
                  fill=(255, 0, 0))
        return img

    def close(self):
        if self._cam is not None:
            self._cam.stop()
            self._cam.close()
