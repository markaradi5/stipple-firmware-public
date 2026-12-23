# =============================================================================
# hardware.py  –  everything that touches the GPIO pins:
#   * PhotoButton : the push button on GPIO24 (input, config.PIN_BUTTON)
#   * Switch      : a MOSFET gate output (button light on GPIO27, flash on GPIO22)
#   * Backlight   : the SK6812 RGB strip on GPIO18, incl. the "breathing" effect
#
# On a laptop there are no GPIO pins, so each class has a SIMULATION mode that
# just prints what it would do. That lets you test the whole pipeline on a PC.
# =============================================================================

import logging      # nicer print(): adds time stamps and levels (INFO, WARNING...)
import math         # for the cosine curve of the breathing effect
import threading    # lets the breathing effect run "in the background"
import time
from pathlib import Path

import config

log = logging.getLogger(__name__)   # a logger named "hardware"


def _running_on_pi() -> bool:
    """Return True if this program runs on a Raspberry Pi.

    Linux on a Pi has a file /proc/device-tree/model that contains
    e.g. "Raspberry Pi 3 Model B Plus Rev 1.3". On Windows it does not exist.
    """
    model_file = Path("/proc/device-tree/model")
    try:
        return "Raspberry Pi" in model_file.read_text(errors="ignore")
    except OSError:          # file missing -> we are on a PC
        return False


ON_PI = _running_on_pi()     # checked once when the program starts

if ON_PI:
    # gpiozero = the standard, beginner-friendly GPIO library on Raspberry Pi OS
    from gpiozero import Button as _GpioButton
    from gpiozero import LED as _GpioOutput


# -----------------------------------------------------------------------------
# PhotoButton  –  INPUT on config.PIN_BUTTON
# -----------------------------------------------------------------------------
class PhotoButton:
    """The photo button. Presses only count while the device is 'armed'
    (= in standby). Presses during countdown/processing are ignored (F2).

    What a press means is decided when the button is let go:
      * short press                       -> a new session
      * held REPRINT_HOLD_S (3 s), let go -> reprint the last receipt
      * held SHUTDOWN_HOLD_S (10 s)       -> clean shutdown (fires while held)
    A release shorter than RELEASE_CONFIRM_S is contact flicker, not a real
    release: the press simply goes on. So a flickery button can't cut a hold short
    or turn one press into two."""

    def __init__(self):
        self._pressed = threading.Event()        # set when a press is ready for main.py
        self.shutdown_requested = threading.Event()  # set after a long hold (any time)
        self.reprint_requested = False           # True = the press was a 3 s hold
        self._armed = False                      # only accept presses in standby
        self._lock = threading.Lock()
        self._down = False                       # button currently held (flicker ignored)
        self._press_start = 0.0                  # when the current press began
        self._release_at = 0.0                   # when it was (probably) let go
        self._press_armed = False                # was the booth armed when it began?
        self._release_timer = None               # confirms a release after RELEASE_CONFIRM_S
        self._shutdown_timer = None              # fires after SHUTDOWN_HOLD_S held

        if ON_PI:
            # BUTTON_PULL_UP True: the button connects the pin to GND (PCB BTN_IN
            # with R13 pull-up), so LOW = pressed. False: the button connects the pin
            # to 3V3, the internal pull-down keeps it LOW when idle, so HIGH = pressed.
            self._btn = _GpioButton(config.PIN_BUTTON, pull_up=config.BUTTON_PULL_UP,
                                    bounce_time=config.BUTTON_DEBOUNCE_S)
            # gpiozero calls these automatically from its own thread
            self._btn.when_pressed = self._on_down
            self._btn.when_released = self._on_up
            log.info("Button ready on GPIO%d (hold %g s = reprint, hold %d s = shut "
                     "the Pi down)", config.PIN_BUTTON, config.REPRINT_HOLD_S,
                     config.SHUTDOWN_HOLD_S)
        else:
            # Simulation: a background thread waits for Enter on the keyboard
            threading.Thread(target=self._keyboard_loop, daemon=True).start()
            log.info("SIMULATION: Enter = press the photo button, 'r' + Enter = 3 s hold "
                     "(reprint), 'off' + Enter = 10 s hold")

    # ---- raw edges from gpiozero -------------------------------------------
    def _on_down(self):
        with self._lock:
            if self._release_timer is not None:      # released only briefly: flicker,
                self._release_timer.cancel()         # the same press goes on
                self._release_timer = None
                return
            if self._down:
                return
            self._down = True
            self._press_start = time.monotonic()
            self._press_armed = self._armed
            self._shutdown_timer = threading.Timer(config.SHUTDOWN_HOLD_S, self._on_held)
            self._shutdown_timer.daemon = True
            self._shutdown_timer.start()

    def _on_up(self):
        with self._lock:
            if not self._down or self._release_timer is not None:
                return
            self._release_at = time.monotonic()
            self._release_timer = threading.Timer(config.RELEASE_CONFIRM_S,
                                                  self._release_confirmed)
            self._release_timer.daemon = True
            self._release_timer.start()

    def _release_confirmed(self):
        with self._lock:
            self._release_timer = None
            if not self._down:
                return
            self._down = False
            if self._shutdown_timer is not None:
                self._shutdown_timer.cancel()
                self._shutdown_timer = None
            if self.shutdown_requested.is_set():     # the 10 s hold already did its job
                return
            held = self._release_at - self._press_start
            if self._press_armed:
                self.reprint_requested = held >= config.REPRINT_HOLD_S
                self._pressed.set()

    def _on_held(self):
        """Button held for SHUTDOWN_HOLD_S: staff want the Pi off. Works in any
        state; main.py finishes a running session first, then shuts down."""
        with self._lock:
            if not self._down:
                return
        log.warning("Button held %d s -> shutdown requested", config.SHUTDOWN_HOLD_S)
        self.shutdown_requested.set()
        self._pressed.set()                  # wake up a waiting standby loop

    def _keyboard_loop(self):
        """Simulation only: Enter = press, 'r' + Enter = 3 s hold, 'off' = 10 s hold."""
        while True:
            try:
                line = input().strip().lower()
            except EOFError:        # no keyboard (e.g. started from a script)
                return
            if line == "off":
                self.shutdown_requested.set()
                self._pressed.set()
            elif self._armed:
                self.reprint_requested = (line == "r")
                self._pressed.set()

    def take_reprint(self) -> bool:
        """True once if the last press was a 3 s hold (then forgets it)."""
        r, self.reprint_requested = self.reprint_requested, False
        return r

    def wait_for_press(self, timeout=None) -> bool:
        """Wait until a press that began in standby is finished (or a shutdown is
        requested). Returns True then, False when `timeout` seconds passed first."""
        self._armed = True
        end = None if timeout is None else time.monotonic() + timeout
        try:
            # wait in small steps so Ctrl+C still stops the program instantly
            while not self._pressed.wait(timeout=0.2):
                if end is not None and time.monotonic() > end:
                    return False
            self._pressed.clear()
            return True
        finally:
            self._armed = False     # ignore new presses until next standby


# -----------------------------------------------------------------------------
# Switch  –  OUTPUT driving a MOSFET gate (button light GPIO27, flash GPIO22)
# -----------------------------------------------------------------------------
class Switch:
    """A simple on/off output. HIGH (3.3 V) on the gate turns the MOSFET on,
    which lets current flow through the LED (strip) it controls."""

    def __init__(self, pin: int, name: str):
        self.name = name
        self.pin = pin
        self._out = _GpioOutput(pin) if ON_PI else None
        log.info("%s output on GPIO%d%s", name, pin, "" if ON_PI else " (simulated)")

    def on(self):
        if self._out:
            self._out.on()
        else:
            log.debug("SIM %s ON", self.name)

    def off(self):
        if self._out:
            self._out.off()
        else:
            log.debug("SIM %s OFF", self.name)


# -----------------------------------------------------------------------------
# Backlight  –  on GPIO18, either an SK6812 RGB strip or a plain LED string
# -----------------------------------------------------------------------------
class HardwarePWM:
    """The Pi's built-in PWM generator, driven through Linux sysfs (/sys/class/pwm).

    gpiozero's PWM is made by software toggling the pin, which is only clean up to
    ~1 kHz and stutters when the CPU is busy. The hardware block makes a clean
    signal at any frequency (here 20 kHz) with zero CPU load. It needs the line
        dtoverlay=pwm,pin=18,func=2
    in /boot/firmware/config.txt (then GPIO18 = PWM channel 0), and root rights
    to write the sysfs files (the booth runs with sudo).
    Same interface as gpiozero's PWMLED: set .value between 0.0 and 1.0."""

    def __init__(self, frequency_hz: int, channel: int = 0):
        chips = sorted(Path("/sys/class/pwm").glob("pwmchip*"))
        if not chips:
            raise OSError("no hardware PWM (is dtoverlay=pwm,pin=18,func=2 in config.txt?)")
        self._dir = chips[0] / f"pwm{channel}"
        if not self._dir.exists():
            (chips[0] / "export").write_text(str(channel))
            for _ in range(50):                      # the kernel creates the folder async
                if (self._dir / "period").exists():
                    break
                time.sleep(0.02)
        self._period_ns = round(1e9 / frequency_hz)
        self._write("enable", 0)
        self._write("duty_cycle", 0)                 # duty must never exceed the period
        self._write("period", self._period_ns)
        self._write("enable", 1)
        self._value = 0.0

    def _write(self, name, val):
        (self._dir / name).write_text(str(val))

    @property
    def value(self) -> float:
        return self._value

    @value.setter
    def value(self, v: float):
        v = max(0.0, min(1.0, v))
        if v != self._value:
            self._write("duty_cycle", round(v * self._period_ns))
            self._value = v

    def close(self):
        try:
            self._write("duty_cycle", 0)
            self._write("enable", 0)
        except OSError:
            pass


class Backlight:
    """Controls the backlight: breathing effect, steady light, alarm, off.

    BACKLIGHT_TYPE "rgb":    addressable SK6812 strip - colour + brightness per pixel.
    BACKLIGHT_TYPE "single": plain single-colour LED string on a MOSFET. Only the
                             brightness can change (PWM duty cycle on the gate);
                             the colour is whatever LEDs you fitted (e.g. blue)."""

    def __init__(self):
        self._pixels = None
        self._pwm = None
        self.single = config.BACKLIGHT_TYPE == "single"
        if self.single:
            if ON_PI:
                # value 0.0 = off ... 1.0 = fully on. Hardware PWM first (clean, any
                # frequency), else gpiozero's software PWM (max ~1 kHz, can flicker).
                try:
                    if config.PIN_RGB_DATA != 18:
                        raise OSError("hardware PWM is only set up for GPIO18")
                    self._pwm = HardwarePWM(config.SINGLE_LED_PWM_HZ)
                    log.info("Single-colour backlight: hardware PWM on GPIO18 at %d Hz",
                             config.SINGLE_LED_PWM_HZ)
                except OSError as e:
                    from gpiozero import PWMLED
                    self._pwm = PWMLED(config.PIN_RGB_DATA, frequency=500)
                    log.warning("Hardware PWM not available (%s) - software PWM on "
                                "GPIO%d at 500 Hz", e, config.PIN_RGB_DATA)
            else:
                log.info("Single-colour backlight simulated")
        elif ON_PI:
            # These two libraries are installed by install.sh (they need sudo
            # to run, because they use the Pi's DMA hardware to send the
            # very precise timing the SK6812 LEDs need).
            import board       # pin names like board.D18
            import neopixel    # driver for WS2812/SK6812 LEDs
            pin = getattr(board, f"D{config.PIN_RGB_DATA}")
            order = neopixel.GRBW if config.RGB_IS_RGBW else neopixel.GRB
            self._pixels = neopixel.NeoPixel(
                pin, config.RGB_PIXEL_COUNT,
                brightness=1.0,       # we scale brightness ourselves
                auto_write=False,     # only send data when we call show()
                pixel_order=order)
            log.info("RGB backlight: %d pixels on GPIO%d",
                     config.RGB_PIXEL_COUNT, config.PIN_RGB_DATA)
        else:
            log.info("RGB backlight simulated")

        self._stop = threading.Event()   # tells the breathing/blink thread to stop
        self._thread = None
        self._effect = None              # "breathe", "blink" or None

    # -- low level ------------------------------------------------------------
    def _fill(self, rgb, level: float):
        """Set every pixel to colour `rgb` scaled by `level` (0.0 .. 1.0).
        Single-colour string: the colour can't change, so only its brightness is used
        (the brightest of r/g/b, e.g. (0, 60, 255) -> 100 %)."""
        if self.single:
            if self._pwm is not None:
                self._pwm.value = max(0.0, min(1.0, level * max(rgb) / 255))
            return
        r, g, b = (int(c * level) for c in rgb)
        if self._pixels is not None:
            colour = (r, g, b, 0) if config.RGB_IS_RGBW else (r, g, b)
            self._pixels.fill(colour)
            self._pixels.show()      # actually send the data down the strip

    # -- effects --------------------------------------------------------------
    def _breathe_loop(self):
        """Runs in its own thread: smooth up-and-down glow, like breathing."""
        period = 60.0 / config.BREATH_BPM       # 15 bpm -> 4.0 s per breath
        start = time.monotonic()
        lo, hi = config.BREATH_MIN_LEVEL, config.BREATH_MAX_LEVEL
        while not self._stop.is_set():
            # phase goes 0 -> 1 once per breath
            phase = ((time.monotonic() - start) % period) / period
            # (1 - cos)/2 is a smooth wave from 0 up to 1 and back to 0
            wave = (1 - math.cos(2 * math.pi * phase)) / 2
            # gamma correction: LEDs look too bright at low values otherwise
            level = lo + (hi - lo) * (wave ** config.BREATH_GAMMA)
            self._fill(config.BREATH_COLOUR, level)
            self._stop.wait(1 / config.BREATH_FPS)   # sleep until next frame

    def start_breathing(self):
        """Start the blue breathing glow (standby mode)."""
        if self._thread and self._thread.is_alive() and self._effect == "breathe":
            return                                   # already breathing
        self.stop_breathing()                        # stops any other effect (e.g. alarm blink)
        self._stop.clear()
        self._effect = "breathe"
        self._thread = threading.Thread(target=self._breathe_loop, daemon=True)
        self._thread.start()
        log.info("Backlight: breathing (%s, %d bpm)", config.BREATH_COLOUR, config.BREATH_BPM)

    def stop_breathing(self):
        """Stop the breathing thread and wait until it has really stopped."""
        self._stop.set()
        if self._thread:
            self._thread.join()
        self._thread = None
        self._effect = None

    def steady(self, rgb, level: float):
        """Stop breathing and show one fixed colour/brightness."""
        self.stop_breathing()
        self._fill(rgb, level)
        log.info("Backlight: steady %s at %d %%", rgb, level * 100)

    def _blink_loop(self):
        """Runs in its own thread: fast on/off blinking (2 per second)."""
        on = True
        while not self._stop.is_set():
            self._fill((255, 255, 255), 1.0 if on else 0.0)
            on = not on
            self._stop.wait(0.25)

    def alarm(self):
        """Out-of-service signal. RGB strip: steady red. Single-colour string: it can't
        turn red, so it blinks fast instead - clearly different from the slow breathing."""
        self.stop_breathing()
        if self.single:
            self._stop.clear()
            self._effect = "blink"
            self._thread = threading.Thread(target=self._blink_loop, daemon=True)
            self._thread.start()
            log.info("Backlight: alarm (fast blinking)")
        else:
            self._fill(config.OUT_OF_SERVICE_COLOUR, config.COUNTDOWN_BACKLIGHT_LEVEL)
            log.info("Backlight: alarm (steady %s)", config.OUT_OF_SERVICE_COLOUR)

    def off(self):
        self.stop_breathing()
        self._fill((0, 0, 0), 0)
