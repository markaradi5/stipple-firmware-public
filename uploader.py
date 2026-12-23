# =============================================================================
# uploader.py  –  Phase B of your sequence diagram: background upload queue.
#
# Runs in its own thread, completely separate from the photo pipeline, so the
# booth NEVER waits for the network (requirement F7 / C2).
#
# Every UPLOAD_RETRY_SECONDS (or right after a new session) it looks at all
# folders in captures/ whose metadata says "not uploaded yet", and sends them:
#
#   POST {SITE_URL}/api/photos
#   Header : Authorization: Bearer <DEVICE_KEY>
#   Form   : code=K7M2QX, captured_at=2026-11-15T14:30:12+00:00
#   Files  : photos = 1.jpg, 2.jpg, 3.jpg   (colour, ~2000 px long edge)
#
# Server answers (from the diagram):
#   200 -> accepted            -> mark "uploaded"
#   401 -> unknown device key  -> keep, log an error, retry later
#   409 -> code already used   -> mark "code_conflict" (needs a new code)
#   anything else / no network -> keep and retry later
#
# The field names "code", "captured_at" and "photos" are our assumption –
# they must match what the website's /api/photos route expects.
# =============================================================================

import io
import logging
import threading
from pathlib import Path

from PIL import Image

import config
import storage

log = logging.getLogger(__name__)


class UploadWorker(threading.Thread):
    def __init__(self):
        # daemon=True: this thread stops automatically when the program ends
        super().__init__(daemon=True, name="uploader")
        self.wake = threading.Event()   # main.py sets this after each session

    def run(self):
        """The thread's endless loop."""
        while True:
            try:
                self.process_queue()
            except Exception:                    # never let the thread die
                log.exception("Upload worker error")
            # sleep until woken by a new session, or until the retry time
            self.wake.wait(timeout=config.UPLOAD_RETRY_SECONDS)
            self.wake.clear()

    def process_queue(self):
        if not config.CAPTURE_DIR.exists():
            return
        # sorted() -> oldest session first (folder names start with date/time)
        for meta_file in sorted(config.CAPTURE_DIR.glob("*/metadata.json")):
            folder = meta_file.parent
            meta = storage.read_meta(folder)
            status = meta.get("upload_status")
            if status in ("uploaded", "code_conflict"):
                continue                         # finished, nothing to do
            if status == "dry_run" and not config.SITE_URL:
                continue                         # already logged once
            self.upload_one(folder, meta)
        self.prune()

    @staticmethod
    def prune():
        """Keep the newest KEEP_LAST_SESSIONS sessions. Older ones are deleted,
        but only when they are finished (uploaded, or rejected by the server) -
        a session still waiting for the internet is never thrown away."""
        folders = sorted(f.parent for f in config.CAPTURE_DIR.glob("*/metadata.json"))
        old = folders[:-config.KEEP_LAST_SESSIONS] if config.KEEP_LAST_SESSIONS > 0 else folders
        for folder in old:
            try:
                status = storage.read_meta(folder).get("upload_status")
            except (OSError, ValueError):
                continue
            if status in ("uploaded", "code_conflict"):
                storage.delete_session(folder)

    @staticmethod
    def _jpeg_bytes(path: Path) -> bytes:
        """Load a photo, shrink it to ~2000 px long edge, return JPEG bytes."""
        img = Image.open(path)
        img.thumbnail((config.UPLOAD_LONG_EDGE_PX, config.UPLOAD_LONG_EDGE_PX))
        buf = io.BytesIO()                       # a "file" that lives in RAM
        img.save(buf, format="JPEG", quality=85)
        return buf.getvalue()

    def upload_one(self, folder: Path, meta: dict):
        code = meta["code"]
        photos = [(f"{i}.jpg", self._jpeg_bytes(folder / name))
                  for i, name in enumerate(meta["colour_files"], start=1)]

        # ---- DRY RUN: no website configured yet ----------------------------
        if not config.SITE_URL or not config.DEVICE_KEY:
            sizes = ", ".join(f"{n} {len(b) // 1024} KB" for n, b in photos)
            log.info("DRY RUN – would POST %s for code %s: %s",
                     config.UPLOAD_ENDPOINT, code, sizes)
            meta["upload_status"] = "dry_run"
            storage.write_meta(folder, meta)
            return

        # ---- real upload ----------------------------------------------------
        import requests        # HTTP library (preinstalled on Raspberry Pi OS)
        url = config.SITE_URL.rstrip("/") + config.UPLOAD_ENDPOINT
        try:
            resp = requests.post(
                url,
                headers={"Authorization": f"Bearer {config.DEVICE_KEY}"},
                data={"code": code, "captured_at": meta["captured_at"]},
                files=[("photos", (name, data, "image/jpeg")) for name, data in photos],
                timeout=config.UPLOAD_TIMEOUT_S)
        except requests.RequestException as e:
            # no Wi-Fi, DNS error, timeout ... -> perfectly normal, try later
            log.warning("Upload of %s failed (%s) – will retry", code, e.__class__.__name__)
            return

        if resp.status_code == 200:
            meta["upload_status"] = "uploaded"
            log.info("Uploaded %s OK", code)
        elif resp.status_code == 409:
            meta["upload_status"] = "code_conflict"
            log.error("Code %s already exists on the server (409)", code)
        elif resp.status_code == 401:
            log.error("Server rejected the device key (401) – check DEVICE_KEY")
        else:
            log.warning("Upload of %s got HTTP %d – will retry", code, resp.status_code)
        storage.write_meta(folder, meta)
