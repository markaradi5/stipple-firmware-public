# Stipple firmware

> **This repo is a copy of the firmware running on the booth. It has not been verified byte-for-byte against the Pi. Do not deploy from this repo to the Pi until changes can be tested on the device.**

Firmware for the Stipple photo booth. One button press takes 3 photos, turns them into black-and-white "stipple" (dithered) images, prints them as a strip with a 6-character photo code on a thermal receipt printer, and queues the colour photos for upload to a website.

Everything in this README describes the code as it is in this repo. Anything that can't be confirmed from the code is marked **TODO – ask team**. Known problems and open questions are in [docs/known-issues.md](docs/known-issues.md), and the original handover notes are in [docs/handover.md](docs/handover.md).

## What the code does

`main.py` runs one loop per visitor (see the header comment in `main.py`):

1. **Health check**: `booth_problem()` checks the 24 V (PWR_FAIL), the printer and the paper. If something is wrong the booth goes *out of service* and re-checks every second, and comes back by itself when it's fixed.
2. **Standby**: the backlight "breathes" and the button light is on. It waits for a button press, waking every 5 s to re-check.
3. **Code**: `codes.new_code()` makes a random 6-character code and remembers it in `used_codes.txt`.
4. **Countdown + capture**: the button light goes off. For each photo the flash pulses (`FLASH_PULSE_TIME_S`), stays on steadily (`FLASH_HOLD_S`) so the exposure settles, the photo is taken into RAM, and the flash goes off (`PHOTOS_PER_SESSION`, currently 3). Autofocus runs once, when the first pulsing ends. The button light comes back on when the booth is in standby again.
5. **Process**: `processing.process()` converts to greyscale, auto-contrast, resize to the printer width (576 dots), sharpen and dither to 1-bit.
6. **Framing**: not built.
7. **Print**: `printer.build_strip()` + `Printer.print_strip()` write ESC/POS bytes (the printer's command language) to `/dev/usb/lp0`, with the code underneath and a paper cut.
8. **Save**: `storage.save_session()` writes the 3 colour photos and `metadata.json` to `captures/<date-time>_<code>/`. The uploader keeps the newest `KEEP_LAST_SESSIONS` (25) sessions and deletes older ones once they are uploaded; a session still waiting for the internet is never deleted. With the read-only SD card `captures/` lives in RAM (~1.2 MB per session) and is empty after a power cut.
9. **Upload**: a background thread (`uploader.py`) sends pending sessions to `POST {SITE_URL}/api/photos`. `SITE_URL` is `https://www.stipple.dk` (with `www.`: `stipple.dk` redirects there, and a redirect would drop the device key). If `SITE_URL` or `DEVICE_KEY` is empty it only logs a **dry run**.

## Hardware

Wired as in the final PCB schematic (`General/Electronics/PCB.pdf`, `PCB/PCB.kicad_sch` in the team folder).

- Raspberry Pi 4 B (the Pi 3B+ works too), powered by Buck 1 from the always-on branch.
- Raspberry Pi Camera Module 3 (Picamera2, capture size 2304×1296). `CAMERA_REQUIRED = True`: without a camera the program stops with an error (systemd retries every 3 s). Set it to `False` on the bench to use test pictures instead.
- INF 80 mm USB thermal receipt printer, ESC/POS, 576 dots wide, with auto-cutter, on its own switched 24 V branch.
- Big photo button with a 24 V button light, white LED flash on +5VL, and the backlight on GPIO18 (a single-colour LED string or an SK6812 RGB strip, `BACKLIGHT_TYPE`).
- PCB power board: F1 fuse, D1 + C1/C2 (2×2200 µF) hold-up for the Pi, LED branch (Q1/Q2 → Buck 2 → +5VL), printer branch (Q3/Q4), power-fail sense (zeners + LTV-817).

**Current settings in `config.py`:** `POWER_BOARD_FITTED = True`, `BACKLIGHT_TYPE = "single"` (blue LED string). The PCB routes GPIO18 through R17 (330 Ω) to J9 DIN, made for an SK6812 strip; a plain LED string needs its own MOSFET on that signal.

### Pins (BCM numbering, from `config.py`)

| GPIO | Header pin | Direction | Net on the PCB | Used for | Setting |
|---|---|---|---|---|---|
| 24 | 18 | input, internal pull-down | (wired to the header, not BTN_IN) | big photo button (to 3V3 on pin 17, HIGH = pressed); hold 10 s = shutdown | `PIN_BUTTON`, `BUTTON_PULL_UP` |
| 27 | 13 | output | BTN_LED | button light via Q6 | `PIN_BUTTON_LED` |
| 18 | 12 | output | RGB_DATA | backlight: 20 kHz PWM (single string) or SK6812 data | `PIN_RGB_DATA` |
| 22 | 15 | output | FLASH | white flash via Q5 | `PIN_FLASH` |
| 25 | 22 | output | LED_EN | LED branch on (24 V → Buck 2 → +5VL) | `PIN_LED_EN` |
| 16 | 36 | output | PRINT_EN | printer branch on | `PIN_PRINT_EN` |
| 23 | 16 | input | PWR_FAIL | LOW = 24 V OK, HIGH = 24 V failing | `PIN_PWR_FAIL` |

LED_EN and PRINT_EN are pulled down by 100k on the PCB, so both branches are off until the booth program switches them on.

## Power: switching on and off without a person

- **On:** plug in / switch on the 24 V. The Pi boots and `stipple.service` starts the booth (~30 s). The program switches the LED branch on, then the printer branch, and waits for the printer.
- **Off:** just cut the 24 V. PWR_FAIL goes HIGH within milliseconds, the program switches both branches, the flash and the button light off. C1/C2 only keep the Pi alive for ~0.1 s, far too short for a shutdown, so the SD card is kept **read-only** (`tools/readonly.sh on`): every write goes to RAM, nothing is ever half-written on the card, and cutting the power can't corrupt it. The price: photos that weren't uploaded before the power cut are lost, and `used_codes.txt` starts empty after each boot (6 characters from 31 symbols = 887 million codes, so a repeat is very unlikely; the website answers 409 if it happens).
- **Short dip:** if the 24 V comes back before the Pi dies, the booth waits until PWR_FAIL has been LOW for `POWER_OK_CONFIRM_S` (2 s), switches the branches back on and returns to standby once the printer is there.
- **Clean shutdown by hand:** hold the photo button for `SHUTDOWN_HOLD_S` (10 s). A session started by the press still finishes first. The Pi then halts; to start it again, switch the 24 V off and on.
- **Frozen Pi:** the hardware watchdog (`RuntimeWatchdogSec=15`, set by `install.sh`) resets it, and the booth starts again.

## Dependencies

There is no requirements file; everything is installed by `install.sh`, and nothing is pinned to a version.

- **apt** (`install.sh`): `python3-picamera2 python3-gpiozero python3-pil python3-numpy python3-requests fonts-dejavu-core python3-venv python3-dev`
- **pip, into `venv/`** (`install.sh`): `rpi_ws281x adafruit-circuitpython-neopixel adafruit-blinka`. These are only imported when `BACKLIGHT_TYPE = "rgb"`.
- **On a PC (simulation):** Python 3.10 or newer, plus Pillow. `requests` is only imported when a real upload is attempted.

**TODO – ask team:** the exact OS and Python version on the booth, and the installed package versions (`./venv/bin/pip freeze`). The handover says Python 3.13 on Pi OS Lite 64-bit; the previous README said Bookworm.

## How it starts

- `install.sh` (run once on the Pi) installs the packages, creates `venv/` with access to the apt packages, sets the hardware watchdog and RAM-only logs, turns off analog audio, adds the hardware-PWM overlay to `/boot/firmware/config.txt`, copies `stipple.service` to `/etc/systemd/system/` (with the folder it was run from) and **enables autostart**.
- `stipple.service` runs `venv/bin/python main.py` as **root**, from the install folder, with `Restart=always` (restart 3 s after a crash). Root is needed by the RGB LED driver, the hardware-PWM files and the shutdown.
- Last step on a finished booth: `sudo bash tools/readonly.sh on && sudo reboot`.

### Updating the code on a read-only booth

```bash
sudo bash tools/readonly.sh off && sudo reboot   # 1. writable again
#                                                  2. copy the new code / edit config.py
sudo bash tools/readonly.sh on  && sudo reboot   # 3. read-only again
```

Changes made while read-only is on are **lost** at the next power-off. `sudo bash tools/readonly.sh status` shows the mode.

## Running it

```bash
sudo systemctl stop stipple                # stop the autostarted booth first
sudo ./venv/bin/python main.py            # normal booth loop (Ctrl+C to stop)
sudo ./venv/bin/python main.py --test     # one session right away, no button, then exit
sudo ./venv/bin/python main.py --hwtest   # test each part one by one, then exit
```

| Flag | Effect |
|---|---|
| `--test` | run one session immediately, then exit |
| `--hwtest` | button light, flash, backlight, button, camera and printer in turn, with one log line each |
| `--no-power-board` | same as `POWER_BOARD_FITTED = False` (ignore PWR_FAIL), for this run only. `--no-protection` still works |
| `--single-led` | same as `BACKLIGHT_TYPE = "single"`, for this run only |

Logs go to stdout. Under systemd, view them with `journalctl -u stipple -f`.

### On a PC (simulation)

On anything that isn't a Raspberry Pi, the code simulates the hardware automatically (`hardware.py` checks `/proc/device-tree/model`):

- pressing Enter acts as the button, typing `off` + Enter acts as the 10 s hold;
- the camera returns a generated test picture, or the file in `MOCK_IMAGE_PATH`;
- nothing is printed: `print_preview.png` and `print_job.bin` (the exact printer bytes) are saved in the session's `captures/` folder.

```bash
python main.py --test --no-power-board --single-led
```

### Printer test from Windows

`windows_print_test.py` (Windows only) prints a test pattern or a photo directly on the USB printer, using the same processing and printer code as the Pi. Its output files `windows_print_preview.png` and `windows_print_job.bin` are not committed.

```bash
python windows_print_test.py              # test pattern
python windows_print_test.py photo.jpg    # a photo
python windows_print_test.py --dry-run    # only write the preview + bytes
python windows_print_test.py --list       # list USB printers found
```

It needs Pillow. The script also loads a local copy from a `.winlib/` folder next to it (`python -m pip install --target .winlib pillow`), which is not committed.

## Configuration

All settings are in `config.py`, grouped by topic: fitted hardware, GPIO pins and power board, backlight, countdown, image processing, printer, out-of-service, storage, upload, photo code and simulation. There are no environment variables or `.env` file.

Note that some comments in `config.py` don't match the values next to them. The **values** are what the code uses. See [docs/known-issues.md](docs/known-issues.md).

## Troubleshooting

| Symptom (log) | Where in the code | Check |
|---|---|---|
| `Printer not found at /dev/usb/lp0` | `printer.py` | USB cable; printer powered; printer branch on (D6 lit) |
| `OUT OF SERVICE: printer out of paper (or cover open)` | `main.py` `booth_problem()` | paper and cover. The booth returns to standby on its own when fixed |
| `24 V FAILING (PWR_FAIL HIGH)`, `OUT OF SERVICE: 24 V supply failing` | `power.py` | the 24 V dropped below ~19-20 V; the booth recovers by itself when it's back |
| `Hardware PWM not available … software PWM … 500 Hz` | `hardware.py` | `dtoverlay=pwm,pin=18,func=2` in `/boot/firmware/config.txt` (added by `install.sh`), then reboot |
| `Printing failed: …` | `main.py` | the session continues without a print; see known issues |
| `DRY RUN – would POST …` | `uploader.py` | `SITE_URL` or `DEVICE_KEY` is empty |
| `Server rejected the device key (401)` | `uploader.py` | `DEVICE_KEY` doesn't match the website |
| `NO CAMERA … using test pictures` | `camera.py` | ribbon cable; the camera must be plugged in before the Pi boots |
| Booth restarts every few seconds | `stipple.service` | an unhandled error at start-up; read `journalctl -u stipple` |

## Project structure

| File | What it does |
|---|---|
| `main.py` | Entry point: start-up, booth loop, out-of-service handling, `--test` / `--hwtest` |
| `config.py` | Every setting |
| `hardware.py` | Button, MOSFET outputs, backlight effects; Pi detection and PC simulation |
| `camera.py` | Camera Module 3 via Picamera2 (test pictures on a PC) |
| `processing.py` | Greyscale, contrast, resize, sharpen, dither (Floyd–Steinberg or Atkinson) |
| `printer.py` | Builds the strip; ESC/POS raster, text and cut; paper status |
| `power.py` | Power board: LED and printer branch switching, power-fail handling, shutdown |
| `codes.py` | Random 6-character photo codes |
| `storage.py` | Saves sessions to `captures/` |
| `uploader.py` | Background upload queue (dry run until configured) |
| `install.sh` | One-time setup on the Pi |
| `stipple.service` | systemd unit for autostart |
| `tools/readonly.sh` | Read-only SD card on/off (overlay file system) |
| `windows_print_test.py` | Windows-only printer test tool |
| `.vscode/` | VS Code run configurations for the Windows printer test |
| `docs/` | Handover notes and known issues |

Not in git (see `.gitignore`): `venv/`, `.winlib/`, `captures/`, `used_codes.txt`, `__pycache__/`, test images and generated outputs.
