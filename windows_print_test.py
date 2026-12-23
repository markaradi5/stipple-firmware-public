# =============================================================================
# windows_print_test.py  –  print one test picture on the INF 80 mm thermal
# printer straight from a Windows laptop (no printer driver needed).
#
# How Windows sees the printer: plugged in over USB it shows up as
# "GEZHI micro-printer" and Windows' built-in USB printer driver (usbprint)
# gives it a device path like
#     \\?\USB#VID_28E9&PID_0289#...#{28d78fad-5a12-11d1-ae5b-0000f803a8c2}
# This script finds that path and writes the raw ESC/POS bytes to it – the
# Windows twin of writing to /dev/usb/lp0 on the Raspberry Pi. No print queue,
# no pywin32, no admin rights.
#
# The bytes come from the SAME code the Pi uses:
#   processing.process()  -> greyscale, contrast, resize to 576 px, dither
#   printer.build_strip() -> stack frames into one strip
#   Printer.job_bytes()   -> INIT + GS v 0 raster + text + cut
#
# Usage (in C:\CLAUDE\stipple-firmware):
#   python windows_print_test.py                    # generated test pattern
#   python windows_print_test.py C:\path\photo.jpg  # a real photo
#   python windows_print_test.py --dry-run          # only save preview PNG + .bin
#   python windows_print_test.py --list             # show the USB printers found
# Needs Pillow. If it is not installed system-wide, install it next to this
# script (not system-wide):   python -m pip install --target .winlib pillow
# =============================================================================

import argparse
import ctypes
import sys
import time
from ctypes import wintypes
from pathlib import Path

HERE = Path(__file__).resolve().parent
if (HERE / ".winlib").is_dir():                     # local Pillow, see header
    sys.path.insert(0, str(HERE / ".winlib"))

from PIL import Image, ImageDraw, ImageFont          # noqa: E402

import config                                       # noqa: E402
import processing                                   # noqa: E402
from printer import Printer, build_strip            # noqa: E402

# ----------------------------------------------------------------------------- USB device lookup
# GUID_DEVINTERFACE_USBPRINT = {28d78fad-5a12-11d1-ae5b-0000f803a8c2}
class GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]


USBPRINT_GUID = GUID(0x28D78FAD, 0x5A12, 0x11D1,
                     (ctypes.c_ubyte * 8)(0xAE, 0x5B, 0x00, 0x00, 0xF8, 0x03, 0xA8, 0xC2))


class SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("InterfaceClassGuid", GUID),
                ("Flags", wintypes.DWORD), ("Reserved", ctypes.c_void_p)]


DIGCF_PRESENT, DIGCF_DEVICEINTERFACE = 0x02, 0x10
INVALID_HANDLE = ctypes.c_void_p(-1).value


def find_usb_printers() -> list[str]:
    """Device paths of all USB printers that are plugged in right now."""
    setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
    setupapi.SetupDiGetClassDevsW.restype = ctypes.c_void_p
    setupapi.SetupDiGetClassDevsW.argtypes = [ctypes.POINTER(GUID), wintypes.LPCWSTR,
                                              wintypes.HWND, wintypes.DWORD]
    setupapi.SetupDiEnumDeviceInterfaces.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                                     ctypes.POINTER(GUID), wintypes.DWORD,
                                                     ctypes.POINTER(SP_DEVICE_INTERFACE_DATA)]
    setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(SP_DEVICE_INTERFACE_DATA), ctypes.c_void_p,
        wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    setupapi.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]

    h = setupapi.SetupDiGetClassDevsW(ctypes.byref(USBPRINT_GUID), None, None,
                                      DIGCF_PRESENT | DIGCF_DEVICEINTERFACE)
    if h in (None, INVALID_HANDLE):
        return []
    paths = []
    try:
        i = 0
        while True:
            iface = SP_DEVICE_INTERFACE_DATA()
            iface.cbSize = ctypes.sizeof(iface)
            if not setupapi.SetupDiEnumDeviceInterfaces(h, None, ctypes.byref(USBPRINT_GUID),
                                                        i, ctypes.byref(iface)):
                break
            need = wintypes.DWORD()
            setupapi.SetupDiGetDeviceInterfaceDetailW(h, ctypes.byref(iface), None, 0,
                                                      ctypes.byref(need), None)
            buf = ctypes.create_string_buffer(need.value)
            # cbSize of SP_DEVICE_INTERFACE_DETAIL_DATA_W: 8 on 64-bit Python, 6 on 32-bit
            ctypes.c_uint32.from_buffer(buf).value = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
            if setupapi.SetupDiGetDeviceInterfaceDetailW(h, ctypes.byref(iface), buf, need,
                                                         None, None):
                paths.append(ctypes.wstring_at(ctypes.addressof(buf) + 4))
            i += 1
    finally:
        setupapi.SetupDiDestroyDeviceInfoList(h)
    return paths


def send_raw(path: str, data: bytes):
    """Write raw bytes to the USB printer (like writing to /dev/usb/lp0 on Linux)."""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = ctypes.c_void_p
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
    k32.WriteFile.argtypes = [ctypes.c_void_p, ctypes.c_char_p, wintypes.DWORD,
                              ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    GENERIC_WRITE, FILE_SHARE_RW, OPEN_EXISTING = 0x40000000, 0x3, 3
    h = k32.CreateFileW(path, GENERIC_WRITE, FILE_SHARE_RW, None, OPEN_EXISTING, 0, None)
    if h in (None, INVALID_HANDLE):
        raise OSError(ctypes.get_last_error(), "cannot open printer " + path)
    try:
        chunk = 4096
        for start in range(0, len(data), chunk):
            part = data[start:start + chunk]
            done = wintypes.DWORD()
            if not k32.WriteFile(h, part, len(part), ctypes.byref(done), None) or done.value != len(part):
                raise OSError(ctypes.get_last_error(),
                              f"write failed after {start + done.value} of {len(data)} bytes")
    finally:
        k32.CloseHandle(h)


# ----------------------------------------------------------------------------- picture
def test_pattern() -> Image.Image:
    """A colour test image: grey ramp, circles, fine lines and a label."""
    w, h = 1152, 640                                   # 2x printer width -> resized like a photo
    img = Image.new("RGB", (w, h), "white")
    d = ImageDraw.Draw(img)
    for x in range(w):                                 # horizontal black->white ramp
        g = round(255 * x / (w - 1))
        d.line([(x, 0), (x, 150)], fill=(g, g, g))
    for i, r in enumerate(range(200, 20, -30)):        # concentric circles
        c = 255 if i % 2 else 0
        d.ellipse([300 - r, 400 - r, 300 + r, 400 + r], fill=(c, c, c))
    for i in range(0, 400, 16):                        # fine line fan
        d.line([(650, 620), (650 + i, 200)], fill="black", width=2)
    try:
        font = ImageFont.truetype("arialbd.ttf", 90)
    except OSError:
        font = ImageFont.load_default()
    d.text((40, 160), "STIPPLE", fill="black", font=font)
    d.rectangle([0, 0, w - 1, h - 1], outline="black", width=6)   # border = check print width
    return img


def main():
    ap = argparse.ArgumentParser(description="Print a dithered test picture on the USB receipt printer.")
    ap.add_argument("photo", nargs="?", help="photo to print (default: generated test pattern)")
    ap.add_argument("--dry-run", action="store_true", help="only save preview + bytes, do not print")
    ap.add_argument("--list", action="store_true", help="list USB printers and exit")
    ap.add_argument("--device", help="device path to use (default: first USB printer found)")
    ap.add_argument("--text", default="TEST", help="text printed under the picture (ASCII)")
    args = ap.parse_args()

    printers = find_usb_printers()
    if args.list:
        print("\n".join(printers) or "No USB printer found.")
        return

    photo = args.photo.strip().strip('"') if args.photo else None   # "Copy as path" adds quotes
    colour = Image.open(photo) if photo else test_pattern()
    _, dithered = processing.process(colour.convert("RGB"))
    strip = build_strip([dithered], args.text)
    job = Printer().job_bytes(strip, args.text)
    print(f"Picture {strip.width} x {strip.height} dots, ESC/POS job {len(job)} bytes")

    out = HERE / "windows_print_preview.png"
    strip.save(out)
    (HERE / "windows_print_job.bin").write_bytes(job)
    print(f"Saved preview: {out}")
    if args.dry_run:
        return

    device = args.device or (printers[0] if printers else None)
    if not device:
        sys.exit("No USB printer found. Is it switched on and plugged in? (try --list)")
    print(f"Sending to {device}")
    t0 = time.monotonic()
    send_raw(device, job)
    print(f"Done in {time.monotonic() - t0:.1f} s - the picture should come out now.")


if __name__ == "__main__":
    main()
