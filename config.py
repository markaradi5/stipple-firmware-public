# =============================================================================
# config.py  –  ALL settings for the Stipple firmware live in this one file.
#
# Change numbers here instead of digging through the other files.
# Every other module does "import config" and reads these values.
# =============================================================================

from pathlib import Path   # Path = a convenient way to handle folder/file paths

# -----------------------------------------------------------------------------
# WHAT HARDWARE IS FITTED  (or use the command-line switches
# --no-power-board / --single-led for one run)
# -----------------------------------------------------------------------------
POWER_BOARD_FITTED = True     # True = the final PCB (PCB.kicad_sch) is connected: the Pi
                              # switches the LED and printer branches (LED_EN, PRINT_EN)
                              # and watches PWR_FAIL. False = ignore PWR_FAIL (bench
                              # tests without the board; LED_EN/PRINT_EN are still driven).
BACKLIGHT_TYPE = "single"        # "rgb"    = SK6812 addressable strip, data on GPIO18
                              # "single" = plain single-colour LED string (e.g. blue) switched
                              #            by a MOSFET whose gate gets PWM from GPIO18
SINGLE_LED_PWM_HZ = 20000     # PWM frequency for the single-colour string. 20 kHz = above
                              # hearing (no coil/LED whine) and no flicker on camera.
                              # No breathing (steady light)? Check the MOSFET: string GND
                              # must share the Pi's GND, and source/drain must not be swapped.
                              # Needs the Pi's HARDWARE PWM on GPIO18: the line
                              # "dtoverlay=pwm,pin=18,func=2" in /boot/firmware/config.txt
                              # (install.sh adds it). Without it the code falls back to
                              # gpiozero's software PWM at 500 Hz.

# -----------------------------------------------------------------------------
# GPIO PINS  (BCM numbering = the "GPIOxx" names, NOT the physical pin 1..40)
# -----------------------------------------------------------------------------
PIN_BUTTON = 24        # INPUT : physical pin 18. The booth's button is wired between
                       #         pin 17 (3V3) and pin 18, so it reads LOW when idle and
                       #         HIGH when pressed (internal pull-DOWN, see BUTTON_PULL_UP).
                       #         The PCB's BTN_IN (GPIO17, pin 11, button to GND, R13
                       #         pull-up) is not used: for that, PIN_BUTTON = 17 and
                       #         BUTTON_PULL_UP = True.
BUTTON_PULL_UP = False # False = pressed is HIGH (button to 3V3). True = pressed is LOW
                       #         (button to GND).
PIN_BUTTON_LED = 27    # OUTPUT: BTN_LED, pin 13 -> Q6 IRLZ44N, button light on 24 V
PIN_RGB_DATA = 18      # OUTPUT: RGB_DATA, pin 12 -> R17 330R -> J9 DIN.
                       #         "rgb": SK6812 data. "single": 20 kHz PWM for the gate
                       #         of the MOSFET that switches the plain LED string.
PIN_FLASH = 22         # OUTPUT: FLASH, pin 15 -> Q5 IRLZ44N, flash LEDs on +5VL

# --- power board (final PCB, sections A-F) ------------------------------------
PIN_LED_EN = 25        # OUTPUT: LED_EN, pin 22 -> Q2/Q1: 24 V to Buck 2 (+5VL = flash
                       #         + backlight). HIGH = on, R6 100k keeps it off at boot.
PIN_PRINT_EN = 16      # OUTPUT: PRINT_EN, pin 36 -> Q4/Q3: 24 V to the printer.
                       #         HIGH = on, R10 100k keeps it off at boot.
PIN_PWR_FAIL = 23      # INPUT : PWR_FAIL, pin 16. LOW = 24 V OK, HIGH = 24 V failing
                       #         (R1 + 10 V + 8V2 zeners + LTV-817, R2 10k pull-up)
BRANCH_STAGGER_S = 0.2  # switch the LED branch on, wait, then the printer branch
POWER_OK_CONFIRM_S = 2.0  # after a dip, 24 V must be back this long before the
                          # branches switch on again
SHUTDOWN_HOLD_S = 10   # hold the photo button this long = clean shutdown of the Pi
                       # (to start again, switch the 24 V off and on)

# -----------------------------------------------------------------------------
# RGB BACKLIGHT (SK6812 addressable strip)
# -----------------------------------------------------------------------------
RGB_PIXEL_COUNT = 20          # number of LEDs on the strip – COUNT YOURS and fix this
RGB_IS_RGBW = False           # True if your SK6812 strip has a 4th (white) LED per pixel
BREATH_COLOUR = (0, 60, 255)  # standby colour (R, G, B), 0..255 each – a calm blue
BREATH_BPM = 10               # "breaths" per minute -> 15 = one slow glow cycle every 4 s
BREATH_MIN_LEVEL = 0.05       # dimmest point of the breath (0.0 = off, 1.0 = full).
                              # Single LED string: this IS the PWM duty cycle. Below ~0.4 the
                              # software PWM visibly flickers, so the breath stays in 0.4..0.9
BREATH_MAX_LEVEL = 0.90       # brightest point of the breath (= max PWM duty cycle)
BREATH_FPS = 100               # how many brightness updates per second (smoothness)
BREATH_GAMMA = 1.4            # 1.0 = plain smooth wave, no pause at the bottom (2.2 lingered dim)
COUNTDOWN_BACKLIGHT_LEVEL = 0.6  # steady backlight brightness while the photo is taken

# -----------------------------------------------------------------------------
# COUNTDOWN + CAPTURE
# -----------------------------------------------------------------------------
PHOTOS_PER_SESSION = 3        # requirement F3 says 3 photos; set to 1 for quick tests
# One session: the button light goes off (it comes back on in standby). Then for
# each photo the FLASH shows the countdown: it pulses, stays on steadily so the
# camera's auto-exposure settles on the lit faces, the photo is taken, and the
# flash goes off again. 3 photos x (2.5 s blinking + 1.0 s steady) = 10.5 s.
FLASH_PULSE_TIME_S = 2.5      # how long the flash blinks before each photo
FLASH_PULSE_SLOW_S = 0.3      # blinking starts slow: on 0.3 s, off 0.3 s ...
FLASH_PULSE_FAST_S = 0.04     # ... and speeds up to on 0.04 s, off 0.04 s just before the shot
FLASH_HOLD_S = 1.0            # flash steadily on before each shot (exposure settles)
FOCUS_DELAY_S = 2.5           # autofocus starts this long after the press, at the
                              # earliest when the flash stops pulsing (so it focuses
                              # in steady light). If focus isn't done when the first
                              # photo is due, the flash stays on and the photo waits.
BUTTON_DEBOUNCE_S = 0.05      # ignore contact bounce shorter than 50 ms
RELEASE_CONFIRM_S = 0.1       # a release shorter than this is contact flicker: the press
                              # goes on. A short press starts its session this much after
                              # letting go.
REPRINT_HOLD_S = 2.0          # hold the button this long, then let go = reprint the last
                              # receipt (SHUTDOWN_HOLD_S still shuts down)

# Camera Module 3: full resolution is 4608 x 2592. Half of that (2304 x 1296)
# is much faster and lighter on the Pi 3B+'s 1 GB of RAM and is plenty for print.
CAMERA_REQUIRED = True        # False = if no camera is found, log a warning and use
                              # test pictures (MOCK_IMAGE_PATH or a gradient) instead of
                              # stopping. Set True for the finished booth.
CAPTURE_SIZE = (2304, 1296)

# -----------------------------------------------------------------------------
# IMAGE PROCESSING
# -----------------------------------------------------------------------------
PRINTER_WIDTH_PX = 576        # INF 80 mm printer: 72 mm print width x 203 DPI (8 dots/mm)
                              # = 576 dots per line. Must be a multiple of 8.
CONTRAST_CUTOFF_PERCENT = 10   # autocontrast ignores the darkest/brightest 10 % of pixels
EXTRA_CONTRAST = 1.0        # 1.0 = no change, >1 = punchier (helps faces in 1-bit)
SHARPEN_PERCENT = 150         # unsharp mask after resizing to 576 px: brings back the edges the
                              # shrink softened. 0 = off, 80..150 = normal, >200 = crunchy
SHARPEN_RADIUS = 1.5          # in printer dots: how wide an edge gets boosted
DOT_SIZE = 2                    # size of one stipple dot in printer dots (0.125 mm each):
                              # 1 = finest, 2 = clearly visible dots, 3 = bold, coarse
DITHER_MODE = "floyd-steinberg"      # "atkinson"        = crisp, graphic, more contrast (old-Mac look)
                              # "floyd-steinberg" = smoother greys, softer edges
                              # "plus"            = little "+" shapes (see PLUS_SCALE, PLUS_GAP)
PLUS_SCALE = 1                # DITHER_MODE "plus": each pattern dot = PLUS_SCALE x PLUS_SCALE
                              # printer dots (1 = a 3-dot "+", 2 = a 6-dot "+", ...)
PLUS_GAP = 0                  # DITHER_MODE "plus": blank dots between the "+" cells
                              # (0 = cells touch, 1 = each "+" stands on its own)
PHOTO_SQUARE = True           # crop each photo to a 1:1 square (centre of the camera frame)

# -----------------------------------------------------------------------------
# RECEIPT TEMPLATE  (template.py). All numbers are pixels of the TEMPLATE FILE itself
# (measured on the original image); they are scaled to the 576-dot printer width.
# -----------------------------------------------------------------------------
TEMPLATE_PATH = "templates/tek_expo_sdu_2026.png"   # "" = no template: plain photo strip
                                         # (630 x 2000; border x 20-609, y 27-1968)
TEMPLATE_PHOTO_AREA = (22, 30, 607, 1780) # left, top, right, bottom of the empty space the
                                         # 3 photos share (inside the border, above the
                                         # stipple logo, whose top is at y 1782)
TEMPLATE_GAP = 15                        # white space between/around the photos
TEMPLATE_CODE_FIRST_CELL = (130.5, 1802) # left, top of the 1st code character: the cell
                                         # right after "CODE: " (C at x 35, caps top y 1802)
TEMPLATE_CODE_CELL = 15.85               # monospace advance of the template's text
TEMPLATE_CODE_GLYPH = (13, 22)           # width, height of a capital/digit in the template text
CODE_FONTS = [                           # first one that exists draws the code
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",   # Pi (fonts-dejavu-core)
    "C:/Windows/Fonts/consolab.ttf",                              # Windows laptop preview
]

# -----------------------------------------------------------------------------
# THERMAL PRINTER  (INF 80 mm receipt printer, auto-cutter, USB, ESC/POS commands)
# -----------------------------------------------------------------------------
PRINTER_DEVICE = "/dev/usb/lp0"   # Linux creates this when the printer is plugged in
                                  # over USB (kernel driver "usblp", no install needed)
PRINTER_BOOT_S = 10               # wait up to 10 s for it after its branch switches on
PRINT_GAP_PX = 16                 # white gap between the photos on the strip (2 mm)
PRINT_CODE = True                 # print the photo code under the photos as printer text
                                  # (skipped when a template is used: the code is in the
                                  # template, after "5130030-")
PRINT_CUT = True                  # use the auto-cutter after each strip
PAPER_CHECK = True                # ask the printer for paper status before a session
                                  # (requirement F8). Set False if your printer never answers.

# -----------------------------------------------------------------------------
# OUT OF SERVICE (no paper, 24 V failing)
# -----------------------------------------------------------------------------
OUT_OF_SERVICE_COLOUR = (255, 0, 0)   # backlight colour while the booth can't work

# -----------------------------------------------------------------------------
# STORAGE ON THE SD CARD (the Pi's non-volatile storage)
# -----------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent     # the folder this file is in
CAPTURE_DIR = BASE_DIR / "captures"            # one sub-folder per photo session
USED_CODES_FILE = BASE_DIR / "used_codes.txt"  # every code ever handed out
SAVE_JPEG_QUALITY = 92                         # 0..100, higher = bigger, nicer files
KEEP_LAST_SESSIONS = 25       # the newest 25 sessions always stay in captures/; older ones
                              # are deleted once they are uploaded (never before, so no
                              # photo is lost while the internet is down). 0 = delete each
                              # session right after its upload. With the read-only SD card
                              # captures/ is in RAM: ~1.2 MB per session (25 = ~30 MB).
SAVE_DEBUG_IMAGES = False     # True = also keep the grey + dithered versions (debugging)

# -----------------------------------------------------------------------------
# UPLOAD TO THE WEBSITE  (Phase B of your sequence diagrams)
# -----------------------------------------------------------------------------
# Leave SITE_URL or DEVICE_KEY empty ("") for DRY-RUN mode: nothing is sent,
# the log just shows what WOULD be uploaded.
SITE_URL = "https://www.stipple.dk"   # no slash at the end. Use www.: stipple.dk redirects
                                      # there, and a redirect would drop the device key
DEVICE_KEY = ""  # this booth's device key
PRINT_SITE_TEXT = "stipple.dk"   # printed under the code (only without a template)
UPLOAD_ENDPOINT = "/api/photos"
UPLOAD_LONG_EDGE_PX = 2000    # diagram: "downscale X frames to ~2000px long edge"
UPLOAD_RETRY_SECONDS = 30     # how often the background worker retries the queue
UPLOAD_TIMEOUT_S = 30         # give up on one attempt after 30 s (retry later)

# -----------------------------------------------------------------------------
# PHOTO CODE
# -----------------------------------------------------------------------------
CODE_LENGTH = 6               # 6 characters, like "K7M2QX" in the sequence diagrams
# Allowed characters: digits and capitals WITHOUT the look-alikes 0/O, 1/I/L,
# so visitors can't mistype a code from the print. 31 symbols ^ 6 ≈ 887 million codes.
CODE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"

# -----------------------------------------------------------------------------
# LAPTOP SIMULATION
# -----------------------------------------------------------------------------
# On a PC (no GPIO, no camera) the firmware runs in simulation mode:
# press Enter = button press, and a generated test picture replaces the camera.
# Put a path to a real photo here to use that instead of the generated picture.
MOCK_IMAGE_PATH = ""          # e.g. r"C:\Pictures\test.jpg"
