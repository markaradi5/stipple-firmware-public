#!/bin/bash
# =============================================================================
# install.sh  –  run ONCE on the Raspberry Pi to install everything the
# firmware needs:   cd ~/stipple-firmware && bash install.sh
# =============================================================================
set -e   # stop immediately if any command fails
cd "$(dirname "$0")"

echo "== 1/6  System packages (camera, GPIO, images, HTTP) =="
sudo apt update
sudo apt install -y python3-picamera2 python3-gpiozero python3-pil \
                    python3-numpy python3-requests fonts-dejavu-core python3-venv python3-dev

echo "== 2/6  Virtual environment (keeps extra packages separate) =="
# --system-site-packages: the venv can still use picamera2 and gpiozero from apt
python3 -m venv --system-site-packages venv

echo "== 3/6  RGB LED driver (SK6812 on GPIO18) =="
./venv/bin/pip install rpi_ws281x adafruit-circuitpython-neopixel adafruit-blinka

echo "== 4/6  Always-on settings: hardware watchdog + small RAM-only logs =="
# If the whole Pi freezes (not just the program), the SoC's watchdog resets it
# after 15 s and the booth starts again by itself.
sudo mkdir -p /etc/systemd/system.conf.d /etc/systemd/journald.conf.d
printf '[Manager]\nRuntimeWatchdogSec=15\n' | sudo tee /etc/systemd/system.conf.d/stipple-watchdog.conf > /dev/null
# Logs live in RAM only (the SD card becomes read-only anyway) and stay small.
printf '[Journal]\nStorage=volatile\nRuntimeMaxUse=50M\n' | sudo tee /etc/systemd/journald.conf.d/stipple.conf > /dev/null

echo "== 5/6  Turn off analog audio (it shares GPIO18's PWM with the LED strip) =="
CFG=/boot/firmware/config.txt
NEED_REBOOT=0
if grep -q '^dtparam=audio=on' "$CFG"; then
    sudo sed -i 's/^dtparam=audio=on/dtparam=audio=off/' "$CFG"; NEED_REBOOT=1
elif ! grep -q '^dtparam=audio=off' "$CFG"; then
    echo 'dtparam=audio=off' | sudo tee -a "$CFG" > /dev/null; NEED_REBOOT=1
fi
# Hardware PWM on GPIO18 for the single-colour backlight (clean 20 kHz, see config.py).
# Harmless for the RGB strip: the neopixel driver takes the pin over when it starts.
if ! grep -q '^dtoverlay=pwm,pin=18,func=2' "$CFG"; then
    echo 'dtoverlay=pwm,pin=18,func=2' | sudo tee -a "$CFG" > /dev/null; NEED_REBOOT=1
fi

echo "== 6/6  Autostart: the booth starts by itself at every power-on =="
sed "s#/home/mark/stipple-firmware#$(pwd)#g" stipple.service | sudo tee /etc/systemd/system/stipple.service > /dev/null
sudo systemctl daemon-reload
sudo systemctl enable stipple
echo "   (stop it for manual tests with:  sudo systemctl stop stipple)"

echo
[ "$NEED_REBOOT" = 1 ] && echo ">>> Reboot once now:  sudo reboot"
echo "Test one session:    sudo systemctl stop stipple; sudo ./venv/bin/python main.py --test"
echo "Live log:            sudo journalctl -u stipple -f"
echo "LAST STEP, when everything works - make the SD card read-only (safe to unplug):"
echo "                     sudo bash tools/readonly.sh on && sudo reboot"
