# =============================================================================
# storage.py  –  saves one photo session to the SD card.
#
# Folder layout (one folder per button press):
#   captures/20261115-143012_K7M2QX/
#       1_colour.jpg   1_grey.png   1_dithered.png
#       2_colour.jpg   ...
#       metadata.json   <- code, time, file names, upload status
#
# The uploader keeps the newest KEEP_LAST_SESSIONS folders and deletes older
# ones once the website has them. With the read-only SD
# card (tools/readonly.sh) all of this lives in RAM and is gone at power-off.
# =============================================================================

import json
import shutil
import logging
from datetime import datetime
from pathlib import Path

import config

log = logging.getLogger(__name__)


def save_session(code: str, captured_at: datetime, frames: list) -> Path:
    """Write all frames of one session to disk and return the folder path."""
    folder = config.CAPTURE_DIR / f"{captured_at:%Y%m%d-%H%M%S}_{code}"
    folder.mkdir(parents=True, exist_ok=True)   # create it (and captures/)

    files = []
    for i, frame in enumerate(frames, start=1):   # i = 1, 2, 3 ...
        colour_name = f"{i}_colour.jpg"
        frame["colour"].save(folder / colour_name, quality=config.SAVE_JPEG_QUALITY)
        if config.SAVE_DEBUG_IMAGES:
            frame["grey"].save(folder / f"{i}_grey.png")
            frame["dithered"].save(folder / f"{i}_dithered.png")
        files.append(colour_name)

    meta = {
        "code": code,
        "captured_at": captured_at.isoformat(),   # e.g. 2026-11-15T14:30:12+00:00
        "colour_files": files,                    # what the uploader sends
        "upload_status": "pending",               # pending/uploaded/dry_run/...
    }
    write_meta(folder, meta)
    log.info("Saved session to %s", folder)
    return folder


def delete_session(folder: Path):
    """Remove a session folder (uploader.prune: older than the newest 25, uploaded)."""
    shutil.rmtree(folder, ignore_errors=True)
    log.info("Deleted local copy %s", folder.name)


def read_meta(folder: Path) -> dict:
    return json.loads((folder / "metadata.json").read_text())


def write_meta(folder: Path, meta: dict):
    (folder / "metadata.json").write_text(json.dumps(meta, indent=2))
