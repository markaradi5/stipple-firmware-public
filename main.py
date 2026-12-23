# =============================================================================
# main.py  –  the Stipple pipeline. Start this file to run the booth.
#
#   On the Pi : sudo ./venv/bin/python main.py          (normal operation)
#               sudo ./venv/bin/python main.py --test   (one session right away, then exit)
#               sudo ./venv/bin/python main.py --hwtest (check each part one by one)
#   On a PC   : python main.py [--test | --hwtest]      (simulation: Enter = button)
#
#   Bench test without the PCB? Add  --no-power-board  (PWR_FAIL is ignored)
#   and/or  --single-led  (plain LED string instead of the RGB strip). Or set
#   POWER_BOARD_FITTED / BACKLIGHT_TYPE in config.py.
#
# Start-up (stipple.service starts this automatically at power-on):
#   0. POWER       LED branch (Buck 2: flash + backlight), then printer branch ON
#
# Pipeline (one loop per visitor):
#   1. STANDBY     blue breathing backlight (15 bpm), button light steady on
#   2. COUNTDOWN   breathing stops, button light off; per photo the flash blinks, slow to fast
#                  (FLASH_PULSE_TIME_S), then stays on (FLASH_HOLD_S); focus once,
#                  when the first pulsing ends
#   3. CAPTURE     photo into RAM, flash off (repeat 2+3 for PHOTOS_PER_SESSION photos)
#                  -> breathing back on; button light on again in standby
#   4. PROCESS     greyscale, contrast, resize to 576 dots, 1-bit dither
#   5. FRAMING     skipped for now (a web page can upload a template later)
#   6. PRINT       photos stacked into one strip + the photo code, then cut
#   7. KEEP        photos stay in RAM (last_session) AND are saved to the SD card
#   8. UPLOAD      background queue (dry-run until SITE_URL/DEVICE_KEY are set)
#
# If something is wrong (24 V failing, no paper) the booth goes OUT OF
# SERVICE: red backlight, button light off, presses ignored (F8). It comes
# back by itself when the problem is gone.
#
# Switching off: just cut the 24 V (the SD card is read-only, see
# tools/readonly.sh), or hold the photo button SHUTDOWN_HOLD_S seconds for a
# clean shutdown.
# =============================================================================

import argparse
import logging
import threading
import time
from datetime import datetime, timezone

from PIL import Image

import config
from camera import Camera
from codes import new_code
from hardware import ON_PI, Backlight, PhotoButton, Switch
from printer import Printer, build_strip
from processing import process
from power import PowerBoard, shutdown_pi
from storage import read_meta, save_session
from uploader import UploadWorker

log = logging.getLogger("stipple")

# The most recent session stays in RAM (volatile memory) until the next one
# replaces it. Keeping ALL sessions in RAM would fill the Pi's 1 GB quickly.
last_session = None


# =============================================================================
# helpers
# =============================================================================
def flash_countdown(flash: Switch):
    """The countdown before one photo: the flash blinks for FLASH_PULSE_TIME_S,
    starting slow and speeding up (each on and each off lasts FLASH_PULSE_SLOW_S
    at the start, shrinking to FLASH_PULSE_FAST_S at the end). Then it stays on
    for FLASH_HOLD_S so the camera's auto-exposure settles. The flash is left ON
    for the shot."""
    start = time.monotonic()
    total = config.FLASH_PULSE_TIME_S
    while (elapsed := time.monotonic() - start) < total:
        progress = elapsed / total                      # 0.0 at the start -> 1.0 at the end
        half = (config.FLASH_PULSE_SLOW_S
                + (config.FLASH_PULSE_FAST_S - config.FLASH_PULSE_SLOW_S) * progress)
        flash.on()
        time.sleep(half)
        flash.off()
        time.sleep(half)
    flash.on()
    time.sleep(config.FLASH_HOLD_S)


def reprint_last(printer: Printer, flash: Switch, button_led: Switch):
    """Button held 3 s in standby: print the last receipt again. Uses the one in
    RAM; after a restart, rebuilds the newest saved session from its colour photos
    (with the current settings)."""
    log.info("Button held %g s -> reprint", config.REPRINT_HOLD_S)
    button_led.off()                                   # busy: presses don't count
    for _ in range(2):                                 # two quick flashes = "reprint"
        flash.on(); time.sleep(0.1); flash.off(); time.sleep(0.1)
    if last_session is not None:
        strip, code = last_session["strip"], last_session["code"]
    else:
        strip = code = None
        for folder in sorted(config.CAPTURE_DIR.glob("*_*"), reverse=True):
            try:
                meta = read_meta(folder)
                frames = [process(Image.open(folder / n).convert("RGB"))[1]
                          for n in meta["colour_files"]]
            except (OSError, ValueError, KeyError):
                continue                               # broken folder: try the one before
            strip, code = build_strip(frames, meta["code"]), meta["code"]
            break
        if strip is None:
            log.warning("Reprint: no session to print yet")
            return
    try:
        printer.print_strip(strip, code)
        log.info("Reprinted %s", code)
    except OSError as e:
        log.error("Reprint failed: %s", e)


def booth_problem(power: PowerBoard, printer: Printer) -> str | None:
    """Why the booth can't take photos right now, or None if everything is fine."""
    if power.power_failed.is_set():
        return "24 V supply failing"
    if printer.paper_status() == "out":
        return "printer out of paper (or cover open)"
    return None


def out_of_service(reason, backlight, button_led, flash, power, printer, button):
    """Show the 'out of service' state until the problem is gone (or staff
    hold the button for a shutdown)."""
    log.warning("OUT OF SERVICE: %s", reason)
    flash.off()
    button_led.off()
    if power.leds_ok():
        backlight.alarm()          # RGB strip: steady red / single LED string: fast blinking
    else:
        backlight.off()            # no 24 V on the LED branch anyway
    while not button.shutdown_requested.is_set():
        time.sleep(1)
        if power.power_failed.is_set():
            if power.try_recover_power():       # 24 V back and stable -> branches on
                backlight.alarm()               # still out of service until the printer is back
        if booth_problem(power, printer) is None:
            log.info("Problem solved - back to standby")
            return


# =============================================================================
# one visitor
# =============================================================================
def run_session(camera, backlight, button_led, flash, printer, uploader):
    """Everything that happens after one button press."""
    global last_session

    # ---- 2. COUNTDOWN + 3. CAPTURE --------------------------------------
    backlight.steady(config.BREATH_COLOUR, config.COUNTDOWN_BACKLIGHT_LEVEL)  # stop breathing
    code = new_code()                                  # e.g. "K7M2QX"
    captured_at = datetime.now(timezone.utc)           # time in UTC for the server
    frames = []                                        # list of photos (in RAM)

    # The flash shows the countdown, so the button light stays off for the whole
    # session; the standby loop switches it on again when presses count again.
    button_led.off()
    # Pulsing starts immediately. Autofocus runs in the background, but only once
    # people have had time to pose AND the flash has stopped pulsing, so it focuses
    # in steady light. The first photo waits for focus if it isn't done yet.
    def delayed_focus():
        time.sleep(max(config.FOCUS_DELAY_S, config.FLASH_PULSE_TIME_S))
        camera.focus()

    focusing = threading.Thread(target=delayed_focus, name="autofocus", daemon=True)
    focusing.start()
    for i in range(config.PHOTOS_PER_SESSION):
        flash_countdown(flash)                         # pulse, then steady on
        focusing.join()                                # only waits if focus is still busy
        log.info("Photo %d of %d", i + 1, config.PHOTOS_PER_SESSION)
        flash.on()                                     # make sure it's on for the shot
        frames.append({"colour": camera.capture()})    # ... click. Pillow image, held in RAM
        flash.off()                                    # off again until the next countdown

    backlight.start_breathing()                        # back to the calm glow

    # ---- 4. PROCESS -------------------------------------------------------
    t0 = time.monotonic()
    for frame in frames:
        frame["grey"], frame["dithered"] = process(frame["colour"])
    log.info("Processed %d photos in %.1f s", len(frames), time.monotonic() - t0)

    # ---- 5. FRAMING + 6. PRINT ----------------------------------------------
    # build_strip puts the photos and the code into the receipt template (template.py)
    strip = build_strip([f["dithered"] for f in frames], code)
    folder_name = f"{captured_at:%Y%m%d-%H%M%S}_{code}"
    try:
        printer.print_strip(strip, code, preview_dir=config.CAPTURE_DIR / folder_name)
    except OSError as e:                               # unplugged, paper jam, branch tripped ...
        log.error("Printing failed: %s", e)

    # ---- 7. KEEP in RAM + save to SD card ---------------------------------
    last_session = {"code": code, "captured_at": captured_at, "frames": frames, "strip": strip}
    folder = save_session(code, captured_at, frames)

    # ---- 8. UPLOAD (background) -------------------------------------------
    uploader.wake.set()        # tell the worker there is something new
    log.info("Session %s done -> %s", code, folder.name)


# =============================================================================
# hardware test (--hwtest): every part on its own, with a clear log line each
# =============================================================================
def hardware_test(button, button_led, flash, backlight, camera, printer, power):
    step = lambda text: log.info("---- HWTEST: %s", text)       # noqa: E731

    if config.POWER_BOARD_FITTED:
        step("power board: 24 V " + ("OK (PWR_FAIL LOW)" if power.supply_ok() else "FAILING (PWR_FAIL HIGH)")
             + ", LED + printer branches " + ("ON" if power.leds_ok() else "OFF"))
    else:
        step("power board: not fitted (--no-power-board), PWR_FAIL ignored")

    step("button light: ON for 2 s")
    button_led.on(); time.sleep(2); button_led.off()

    step("flash: ON for 1 s")
    flash.on(); time.sleep(1); flash.off()

    step("backlight: breathing for 4 s")
    backlight.start_breathing(); time.sleep(4)
    step("backlight: alarm for 3 s")
    backlight.alarm(); time.sleep(3)
    backlight.off()

    step("button: press it within 10 s")
    log.info("button %s", "PRESSED - OK" if button.wait_for_press(timeout=10) else "NOT pressed (timeout)")

    step("camera: one photo")
    camera.focus()
    photo = camera.capture()
    config.CAPTURE_DIR.mkdir(parents=True, exist_ok=True)
    photo.save(config.CAPTURE_DIR / "hwtest_photo.jpg", quality=90)
    log.info("saved %s", config.CAPTURE_DIR / "hwtest_photo.jpg")

    step(f"printer: paper status = {printer.paper_status()}, printing a test strip")
    _grey, dithered = process(photo)
    printer.print_strip(build_strip([dithered], "TEST00"), "TEST", preview_dir=config.CAPTURE_DIR / "hwtest")
    step("done - check the log above for anything that is not OK")


# =============================================================================
# start-up + main loop
# =============================================================================
def main():
    parser = argparse.ArgumentParser(description="Stipple photo booth")
    parser.add_argument("--test", action="store_true",
                        help="run one session immediately (no button), then exit")
    parser.add_argument("--hwtest", action="store_true",
                        help="test each part (lights, button, camera, printer) one by one, then exit")
    parser.add_argument("--no-power-board", "--no-protection", action="store_true",
                        help="ignore PWR_FAIL, e.g. on the bench (same as POWER_BOARD_FITTED = False)")
    parser.add_argument("--single-led", action="store_true",
                        help="plain LED string instead of the RGB strip (same as BACKLIGHT_TYPE = 'single')")
    args = parser.parse_args()
    # command-line switches override config.py for this run only
    if args.no_power_board:
        config.POWER_BOARD_FITTED = False
    if args.single_led:
        config.BACKLIGHT_TYPE = "single"

    # Log format: time, level, module, message
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(name)-10s %(message)s",
                        datefmt="%H:%M:%S")
    log.info("Stipple starting (%s) - power board: %s, backlight: %s",
             "Raspberry Pi" if ON_PI else "SIMULATION on PC",
             "fitted" if config.POWER_BOARD_FITTED else "NOT fitted", config.BACKLIGHT_TYPE)
    config.CAPTURE_DIR.mkdir(parents=True, exist_ok=True)

    # ---- 0. POWER: switch the LED and printer branches on ------------------
    power = PowerBoard()
    power.start()

    # ---- set up all hardware once ---------------------------------------
    button = PhotoButton()
    button_led = Switch(config.PIN_BUTTON_LED, "Button light")
    flash = Switch(config.PIN_FLASH, "Flash")
    power.on_fail(flash.off)        # 24 V failing -> these go off at once too
    power.on_fail(button_led.off)
    backlight = Backlight()
    camera = Camera()
    printer = Printer()
    if power.printer_ok():
        printer.wait_until_present()
    uploader = UploadWorker()
    uploader.start()            # background thread starts working the queue

    shutdown = False
    try:
        if args.hwtest:
            hardware_test(button, button_led, flash, backlight, camera, printer, power)
            return
        while True:
            # ---- staff held the button: clean shutdown ----------------------
            if button.shutdown_requested.is_set():
                shutdown = True
                break

            # ---- can the booth work at all? ---------------------------------
            problem = booth_problem(power, printer)
            if problem:
                if args.test:
                    log.error("--test aborted: %s", problem)
                    break
                out_of_service(problem, backlight, button_led, flash, power, printer, button)
                continue

            # ---- 1. STANDBY -------------------------------------------------
            flash.off()
            button_led.on()
            backlight.start_breathing()
            log.info("STANDBY – waiting for the button")
            if not args.test:
                # wake up every 5 s to re-check faults / paper while nobody presses
                if not button.wait_for_press(timeout=5):
                    continue
                if button.shutdown_requested.is_set():
                    continue            # long hold -> shutdown at the top of the loop
                if booth_problem(power, printer):
                    continue            # something broke just now -> out of service
                if button.take_reprint():
                    reprint_last(printer, flash, button_led)
                    continue            # back to standby

            log.info("Button pressed!" if not args.test else "--test: starting a session")
            run_session(camera, backlight, button_led, flash, printer, uploader)
            if args.test:
                time.sleep(1)           # let the uploader log its dry run
                break

    except KeyboardInterrupt:                # Ctrl+C in the terminal
        log.info("Stopping...")
    finally:
        # always leave the hardware in a safe, dark state
        backlight.off()
        flash.off()
        button_led.off()
        camera.close()
        power.stop()                         # LED + printer branches OFF
        log.info("Bye")
    if shutdown:
        shutdown_pi()


if __name__ == "__main__":     # only run main() when this file is started directly
    main()
