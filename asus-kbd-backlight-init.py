#!/usr/bin/env python3
"""
ASUS TUF Gaming Keyboard Backlight Initializer

On cold boot, the ITE keyboard controller's HID Lighting interface is not
initialized by the Linux kernel or asusd. This script sends the proper HID
feature reports to enable the keyboard backlight.

Root cause:
  The asus-wmi kernel module controls keyboard settings via WMI/SMI, which
  correctly updates EC shared memory registers (MMIO at 0xFEDD8B00). However,
  the ITE keyboard MCU — exposed as an I2C HID device (0018:0B05:19B6) —
  requires HID Lighting and Illumination feature reports (USB HID Usage Page
  0x59) to actually drive the LEDs. Windows does this via ATK / Armoury Crate;
  Linux does not.

Fix:
  Send HID feature reports to enable autonomous lighting mode (Report ID
  0x36 / 0x46). In this mode the ITE controller reads the RGB settings already
  stored in the EC by asusd / asusctl, and the keyboard lights up.

Tested on:
  ASUS TUF Gaming A16 FA608PM — AMD — Pop!_OS / Ubuntu — kernel 6.x
"""

import argparse
import array
import fcntl
import glob
import os
import sys
import time


# ---------------------------------------------------------------------------
# HID ioctl helpers
# ---------------------------------------------------------------------------

def _IOC(direction, ioc_type, nr, size):
    return (direction << 30) | (size << 16) | (ord(ioc_type) << 8) | nr

_IOC_WRITE = 1
_IOC_READ = 2


def HIDIOCSFEATURE(size):
    """SET Feature Report."""
    return _IOC(_IOC_WRITE | _IOC_READ, 'H', 0x06, size)


def HIDIOCGFEATURE(size):
    """GET Feature Report."""
    return _IOC(_IOC_WRITE | _IOC_READ, 'H', 0x07, size)


# ---------------------------------------------------------------------------
# ITE keyboard controller identifiers
# ---------------------------------------------------------------------------

ITE_VENDOR = "0B05"
ITE_PRODUCT = "19B6"
ITE_BUS = "0018"  # I2C-HID


def find_hidraw_device():
    """Auto-detect the hidraw node for the ASUS ITE keyboard controller."""
    target = f"{ITE_BUS}:{ITE_VENDOR}:{ITE_PRODUCT}".upper()
    for hid_dir in sorted(glob.glob("/sys/bus/hid/devices/*")):
        if os.path.basename(hid_dir).upper().startswith(target):
            for hidraw in sorted(glob.glob(os.path.join(hid_dir, "hidraw", "hidraw*"))):
                return f"/dev/{os.path.basename(hidraw)}"
    return None


# ---------------------------------------------------------------------------
# Low-level HID helpers
# ---------------------------------------------------------------------------

def set_feature(fd, report_id, data):
    buf = array.array("B", [report_id] + list(data))
    fcntl.ioctl(fd, HIDIOCSFEATURE(len(buf)), buf)


def get_feature(fd, report_id, size):
    buf = array.array("B", [report_id] + [0] * size)
    fcntl.ioctl(fd, HIDIOCGFEATURE(len(buf)), buf)
    return buf


# ---------------------------------------------------------------------------
# High-level backlight control
# ---------------------------------------------------------------------------

def init_backlight(hidraw_path, color=None):
    """
    Initialise the keyboard backlight.

    Parameters
    ----------
    hidraw_path : str
        /dev/hidrawN path for the ITE controller.
    color : tuple[int,int,int] | None
        (R, G, B) each 0-255.  When *None* the controller is put into
        autonomous mode so it uses whatever the EC already stores (set by
        asusd / asusctl via WMI).
    """
    fd = os.open(hidraw_path, os.O_RDWR)
    try:
        # --- read lamp count (informational) ---
        try:
            info = get_feature(fd, 0x31, 20)          # vendor report
            lamp_count = info[1] | (info[2] << 8)
            print(f"  lamp array: {lamp_count} lamp(s)")
        except OSError:
            pass

        if color is not None:
            r, g, b = color
            # take manual control
            set_feature(fd, 0x36, [0x00])              # vendor: autonomous OFF
            set_feature(fd, 0x46, [0x00])              # std:    autonomous OFF
            # set range [0, 0] → all lamps
            payload = [0x01, 0x00, 0x00, 0x00, 0x00, r, g, b, 0xFF]
            set_feature(fd, 0x35, payload)             # vendor range update
            set_feature(fd, 0x45, payload)             # std    range update
            print(f"  color: #{r:02x}{g:02x}{b:02x}")
        else:
            # autonomous mode → ITE reads EC stored settings
            set_feature(fd, 0x36, [0x01])              # vendor
            set_feature(fd, 0x46, [0x01])              # std
            print("  mode: autonomous (EC settings via asusd)")
    finally:
        os.close(fd)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def parse_color(s):
    h = s.lstrip("#")
    if len(h) != 6:
        raise argparse.ArgumentTypeError(f"bad color '{s}', expected hex like ff0000")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def main():
    ap = argparse.ArgumentParser(
        description="Initialise the ASUS TUF keyboard backlight via HID Lighting reports.",
    )
    ap.add_argument(
        "-c", "--color",
        type=parse_color,
        metavar="RRGGBB",
        help="Force a specific colour (hex). Without this flag the controller "
             "uses the colour stored by asusd / asusctl.",
    )
    ap.add_argument(
        "-d", "--device",
        metavar="PATH",
        help="hidraw device path (auto-detected when omitted).",
    )
    ap.add_argument(
        "-r", "--retry",
        type=int,
        default=5,
        help="Retries when the device has not appeared yet (default 5).",
    )
    ap.add_argument(
        "--retry-delay",
        type=float,
        default=2.0,
        help="Seconds between retries (default 2).",
    )
    args = ap.parse_args()

    # --- locate device ---
    path = args.device
    if not path:
        for attempt in range(args.retry):
            path = find_hidraw_device()
            if path:
                break
            if attempt < args.retry - 1:
                print(f"device not ready, retrying ({attempt + 1}/{args.retry})…")
                time.sleep(args.retry_delay)

    if not path:
        print(
            f"error: ITE keyboard HID device not found "
            f"({ITE_BUS}:{ITE_VENDOR}:{ITE_PRODUCT})",
            file=sys.stderr,
        )
        sys.exit(1)

    print(f"device: {path}")
    init_backlight(path, color=args.color)
    print("keyboard backlight ready")


if __name__ == "__main__":
    main()
