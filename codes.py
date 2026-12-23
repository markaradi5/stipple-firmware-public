# =============================================================================
# codes.py  –  creates the unique 6-character photo code (requirement C1),
# e.g. "K7M2QX", as used in the sequence diagrams (SITE_URL/p/K7M2QX).
#
# Codes are random (so nobody can guess the next one) and never repeat on
# this device: every code handed out is remembered in used_codes.txt.
# The website must still check uniqueness across ALL booths (409 = taken).
# =============================================================================

import logging
import secrets      # cryptographically secure randomness (better than "random")

import config

log = logging.getLogger(__name__)


def _load_used() -> set:
    """Read all previously used codes from the file into a set."""
    if config.USED_CODES_FILE.exists():
        return set(config.USED_CODES_FILE.read_text().split())
    return set()


def new_code() -> str:
    """Return a new, never-used code like 'K7M2QX'."""
    used = _load_used()
    while True:
        # pick CODE_LENGTH random characters from the allowed alphabet
        code = "".join(secrets.choice(config.CODE_ALPHABET)
                       for _ in range(config.CODE_LENGTH))
        if code not in used:
            break
    # remember it, so this device never hands it out again
    with open(config.USED_CODES_FILE, "a") as f:
        f.write(code + "\n")
    log.info("New photo code: %s", code)
    return code
