# =============================================================================
# power.py  -  the power switches and the power-fail signal on the final PCB
#              (PCB.kicad_sch, sections A-F).
#
#   24 V --F1--+--D1--C1/C2 (2x2200 uF)--> Buck 1 --> Pi        (always on)
#              |
#              +--Q1 IRF4905 <- Q2 BS170 <- LED_EN   (GPIO25) --> Buck 2 -> +5VL
#              |                                      (+5VL feeds the flash and backlight)
#              +--Q3 IRF4905 <- Q4 BS170 <- PRINT_EN (GPIO16) --> printer 24 V
#              |
#              +--R1 + 10 V + 8V2 zener --> LTV-817 --> PWR_FAIL (GPIO23)
#
#   LED_EN / PRINT_EN : HIGH = branch on. R6/R10 (100k) pull the BS170 gates
#                       down, so every branch is OFF while the Pi isn't driving.
#   PWR_FAIL          : LOW  = 24 V is fine (the opto conducts above ~19-20 V)
#                       HIGH = 24 V is dropping or gone (R2 pulls up to 3V3)
#
# What happens when the 24 V goes away (mains switched off, plug pulled):
#   1. PWR_FAIL goes HIGH within a few ms. D1 stops the caps from feeding the
#      branches, so C1/C2 keep only the Pi alive, for roughly 0.1 s.
#   2. We switch the LED and printer branches off at once (defined state, no
#      half-printed strip) and the booth goes "out of service".
#   3a. The 24 V really is gone: the Pi simply loses power. That is SAFE because
#       the SD card is read-only (overlay file system, see tools/readonly.sh):
#       nothing is ever half-written. When power returns the Pi boots and
#       stipple.service starts the booth by itself.
#   3b. It was only a short dip: once PWR_FAIL has been LOW again for
#       POWER_OK_CONFIRM_S, the branches switch back on and the booth carries on.
# =============================================================================

import logging
import threading
import time

import config
from hardware import ON_PI, Switch

log = logging.getLogger(__name__)


class PowerBoard:
    def __init__(self):
        self.power_failed = threading.Event()   # set while the 24 V is failing/gone
        self._on_fail_callbacks = []             # extra things to switch off (flash...)
        self.led_branch = Switch(config.PIN_LED_EN, "LED branch (LED_EN)")
        self.printer_branch = Switch(config.PIN_PRINT_EN, "Printer branch (PRINT_EN)")
        self._sense = None
        if ON_PI and config.POWER_BOARD_FITTED:
            from gpiozero import DigitalInputDevice
            # pull_up=False = the Pi's weak internal pull-DOWN. On the board R2
            # (10k to 3V3) easily wins, so HIGH still means "failing". Without a
            # board the pin then reads LOW = "fine" instead of floating.
            self._sense = DigitalInputDevice(config.PIN_PWR_FAIL, pull_up=False)
            self._sense.when_activated = self._power_lost      # LOW -> HIGH edge
            log.info("Power-fail sense on GPIO%d (LOW = 24 V OK)", config.PIN_PWR_FAIL)
        elif not config.POWER_BOARD_FITTED:
            log.warning("POWER BOARD NOT FITTED: PWR_FAIL is ignored")

    # ------------------------------------------------------------------ state
    def supply_ok(self) -> bool:
        """True while the 24 V is fine (or when there is no sense input)."""
        return self._sense is None or not self._sense.is_active

    def leds_ok(self) -> bool:
        return not self.power_failed.is_set()

    def printer_ok(self) -> bool:
        return not self.power_failed.is_set()

    def on_fail(self, callback):
        """Register something to switch off the moment the 24 V fails."""
        self._on_fail_callbacks.append(callback)

    # ------------------------------------------------------------- switching
    def start(self):
        """Switch the branches on: LEDs first, then the printer (it needs ~10 s to boot)."""
        if not self.supply_ok():
            log.error("24 V is not OK at start-up (PWR_FAIL is HIGH) - branches stay OFF")
            self.power_failed.set()
            return
        self.led_branch.on()
        time.sleep(config.BRANCH_STAGGER_S)      # don't switch both inrushes at once
        self.printer_branch.on()
        log.info("LED and printer branches ON")

    def stop(self):
        """Everything off (program end, shutdown)."""
        self.printer_branch.off()
        self.led_branch.off()

    # ----------------------------------------------------------- power fail
    def _power_lost(self):
        """Runs in gpiozero's thread on the PWR_FAIL rising edge. Keep it short."""
        if self.power_failed.is_set():
            return
        self.power_failed.set()
        self.stop()
        for cb in self._on_fail_callbacks:
            try:
                cb()
            except Exception:
                pass
        log.warning("24 V FAILING (PWR_FAIL HIGH) - branches OFF. If the power is really "
                    "gone the Pi just stops; the read-only SD card is safe.")

    def try_recover_power(self) -> bool:
        """Call regularly while power_failed is set. Returns True once the 24 V has
        been back for POWER_OK_CONFIRM_S and the branches are on again."""
        if not self.power_failed.is_set():
            return True
        t_end = time.monotonic() + config.POWER_OK_CONFIRM_S
        while time.monotonic() < t_end:
            if not self.supply_ok():
                return False                     # still dipping - try again later
            time.sleep(0.05)
        log.info("24 V is back and stable - switching the branches on again")
        self.power_failed.clear()
        self.start()
        return not self.power_failed.is_set()


def shutdown_pi():
    """Clean power-off of the Pi (long press on the photo button). The Pi halts;
    to start it again the 24 V has to be switched off and on."""
    import os
    import subprocess
    log.warning("SHUTTING DOWN the Raspberry Pi (long press)")
    if not ON_PI:
        log.info("SIMULATION: would run 'systemctl poweroff' now")
        return
    if hasattr(os, "sync"):
        os.sync()
    subprocess.run(["systemctl", "poweroff"], check=False)
