#!/usr/bin/env python3
"""
ASUS Keyboard Backlight Initializer (universal)

On cold boot the keyboard backlight stays off on many ASUS laptops running
Linux.  The asus-wmi kernel module saves RGB settings into the EC via WMI,
but never tells the keyboard micro-controller to turn the LEDs on.  Windows
does this via ATK / Armoury Crate using HID Lighting feature reports.

This script:
  1. Scans every HID device with ASUS vendor ID (0x0B05) on any bus
  2. Parses the HID report descriptor to find Lighting & Illumination
     collections (Usage Page 0x59 standard, 0xFF59 vendor)
  3. Sends the right feature reports to enable the backlight

No hardcoded report IDs — everything is discovered at runtime.
"""

import argparse
import array
import fcntl
import glob
import os
import struct
import sys
import time

# ---------------------------------------------------------------------------
# HID ioctl helpers (Linux UAPI)
# ---------------------------------------------------------------------------

def _IOC(d, t, nr, sz):
    return (d << 30) | (sz << 16) | (ord(t) << 8) | nr

_IOC_WR = 3  # _IOC_WRITE | _IOC_READ

HIDIOCSFEATURE = lambda n: _IOC(_IOC_WR, 'H', 0x06, n)
HIDIOCGFEATURE = lambda n: _IOC(_IOC_WR, 'H', 0x07, n)

ASUS_VENDOR_ID = "0B05"

# ---------------------------------------------------------------------------
# Minimal HID report-descriptor parser
#
# We only care about finding collections that use Usage Page 0x0059
# (Lighting and Illumination) or 0xFF59 (vendor variant) and extracting
# the Report IDs for the reports we need.
# ---------------------------------------------------------------------------

# HID Lighting & Illumination usage IDs we care about
USAGE_LAMP_ARRAY            = 0x01
USAGE_LAMP_ARRAY_ATTRIBUTES = 0x02
USAGE_LAMP_ATTRIB_REQUEST   = 0x20
USAGE_LAMP_ATTRIB_RESPONSE  = 0x22
USAGE_LAMP_MULTI_UPDATE     = 0x50
USAGE_LAMP_RANGE_UPDATE     = 0x60
USAGE_LAMP_ARRAY_CONTROL    = 0x70
USAGE_AUTONOMOUS_MODE       = 0x71


class LightingReports:
    """Report IDs discovered from a single Lighting collection."""
    def __init__(self, variant):
        self.variant = variant          # "standard" or "vendor"
        self.array_info = None          # lamp count etc.
        self.attrib_request = None
        self.attrib_response = None
        self.multi_update = None
        self.range_update = None
        self.array_control = None       # autonomous mode toggle

    def __repr__(self):
        parts = []
        if self.array_info is not None:
            parts.append(f"info=0x{self.array_info:02X}")
        if self.range_update is not None:
            parts.append(f"range=0x{self.range_update:02X}")
        if self.array_control is not None:
            parts.append(f"ctrl=0x{self.array_control:02X}")
        return f"LightingReports({self.variant}: {', '.join(parts)})"


def parse_lighting_reports(descriptor: bytes) -> list[LightingReports]:
    """
    Walk a raw HID report descriptor and return LightingReports for every
    Lighting & Illumination collection found (standard 0x59 and vendor 0xFF59).

    HID Lighting structure (simplified):
        Usage Page 0x59
        Usage 0x01 (Lamp Array)
        Collection(Application)              ← we enter lighting mode
          Report ID 0x41
          Usage 0x02 (Lamp Array Attributes) ← identifies the report
          Collection(Logical)                ← maps report_id to usage
            ...Feature items...
          End Collection
          Report ID 0x46
          Usage 0x70 (Lamp Array Control)
          Collection(Logical)
            ...Feature items...
          End Collection
        End Collection

    The report type is determined by the Usage active when a Logical
    Collection opens inside a Lighting Application Collection.
    """
    results = []
    i = 0
    n = len(descriptor)

    current_usage_page = 0
    current_usage = 0
    current_report_id = 0
    active_lighting = None
    collection_depth = 0

    while i < n:
        prefix = descriptor[i]

        # long item
        if prefix == 0xFE:
            if i + 2 >= n:
                break
            size = descriptor[i + 1]
            i += 3 + size
            continue

        size = prefix & 0x03
        if size == 3:
            size = 4
        if i + 1 + size > n:
            break
        data = descriptor[i + 1: i + 1 + size]
        i += 1 + size

        item_type = (prefix >> 2) & 0x03   # 0=main, 1=global, 2=local
        item_tag  = (prefix >> 4) & 0x0F

        def val():
            if size == 0: return 0
            if size == 1: return data[0]
            if size == 2: return data[0] | (data[1] << 8)
            return struct.unpack_from("<I", bytes(data))[0]

        # --- Global items ---
        if item_type == 1:
            if item_tag == 0:                   # Usage Page
                current_usage_page = val()
            elif item_tag == 8:                 # Report ID
                current_report_id = val()

        # --- Local items ---
        elif item_type == 2:
            if item_tag == 0:                   # Usage
                current_usage = val()

        # --- Main items (tag in type 0) ---
        # Local items (like Usage) are consumed by each Main item and reset.
        elif item_type == 0:
            if item_tag == 10:                  # Collection
                coll_type = val()
                if active_lighting is None:
                    # entering a new Lighting Application Collection?
                    if current_usage_page in (0x59, 0xFF59) and coll_type == 0x01:
                        variant = "standard" if current_usage_page == 0x59 else "vendor"
                        active_lighting = LightingReports(variant)
                        collection_depth = 1
                else:
                    collection_depth += 1
                    # Logical Collection (0x02) inside Lighting → maps report
                    if coll_type == 0x02 and current_usage_page in (0x59, 0xFF59):
                        u   = current_usage
                        rid = current_report_id
                        if u == USAGE_LAMP_ARRAY_ATTRIBUTES:
                            active_lighting.array_info = rid
                        elif u == USAGE_LAMP_ATTRIB_REQUEST:
                            active_lighting.attrib_request = rid
                        elif u == USAGE_LAMP_ATTRIB_RESPONSE:
                            active_lighting.attrib_response = rid
                        elif u == USAGE_LAMP_MULTI_UPDATE:
                            active_lighting.multi_update = rid
                        elif u == USAGE_LAMP_RANGE_UPDATE:
                            active_lighting.range_update = rid
                        elif u == USAGE_LAMP_ARRAY_CONTROL:
                            active_lighting.array_control = rid

            elif item_tag == 12:                # End Collection
                if active_lighting is not None:
                    collection_depth -= 1
                    if collection_depth <= 0:
                        results.append(active_lighting)
                        active_lighting = None

            # reset local state after every Main item
            current_usage = 0

    if active_lighting is not None:
        results.append(active_lighting)

    return results


# ---------------------------------------------------------------------------
# Device discovery
# ---------------------------------------------------------------------------

class AsusKbdDevice:
    """An ASUS HID device that has lighting capabilities."""
    def __init__(self, hid_id, hidraw_path, lighting: list[LightingReports]):
        self.hid_id = hid_id
        self.hidraw_path = hidraw_path
        self.lighting = lighting

    def __repr__(self):
        return f"AsusKbdDevice({self.hid_id} → {self.hidraw_path}, {self.lighting})"


def discover_devices(retry=1, retry_delay=2.0) -> list[AsusKbdDevice]:
    """
    Scan all HID devices for ASUS vendor (0x0B05) and return those whose
    report descriptor contains HID Lighting collections.
    """
    for attempt in range(retry):
        found = []
        for hid_dir in sorted(glob.glob("/sys/bus/hid/devices/*")):
            name = os.path.basename(hid_dir).upper()
            # match any bus type with ASUS vendor
            parts = name.split(":")
            if len(parts) < 2:
                continue
            if parts[1] != ASUS_VENDOR_ID:
                continue

            # find associated hidraw
            hidraw_dirs = sorted(glob.glob(os.path.join(hid_dir, "hidraw", "hidraw*")))
            if not hidraw_dirs:
                continue
            hidraw_path = f"/dev/{os.path.basename(hidraw_dirs[0])}"

            # read + parse report descriptor
            desc_path = os.path.join(hid_dir, "report_descriptor")
            try:
                with open(desc_path, "rb") as f:
                    desc = f.read()
            except OSError:
                continue

            reports = parse_lighting_reports(desc)
            if reports:
                found.append(AsusKbdDevice(name, hidraw_path, reports))

        if found:
            return found

        if attempt < retry - 1:
            print(f"no lighting device found, retrying ({attempt + 1}/{retry})…")
            time.sleep(retry_delay)

    return []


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
# Backlight control
# ---------------------------------------------------------------------------

def init_device(dev: AsusKbdDevice, color=None, verbose=False):
    """
    Send the HID feature reports to enable the backlight on one device.
    """
    fd = os.open(dev.hidraw_path, os.O_RDWR)
    ok = False
    try:
        for lr in dev.lighting:
            label = f"  [{lr.variant}]"

            # read lamp count
            if lr.array_info is not None and verbose:
                try:
                    info = get_feature(fd, lr.array_info, 20)
                    count = info[1] | (info[2] << 8)
                    print(f"{label} lamp array: {count} lamp(s)")
                except OSError:
                    pass

            if color is not None:
                r, g, b = color
                # disable autonomous, take manual control
                if lr.array_control is not None:
                    try:
                        set_feature(fd, lr.array_control, [0x00])
                    except OSError:
                        pass
                # lamp range update: flags=1, start=0, end=0, RGBI
                if lr.range_update is not None:
                    try:
                        set_feature(fd, lr.range_update,
                                    [0x01, 0x00, 0x00, 0x00, 0x00, r, g, b, 0xFF])
                        print(f"{label} color #{r:02x}{g:02x}{b:02x}")
                        ok = True
                    except OSError as e:
                        if verbose:
                            print(f"{label} range update failed: {e}")
            else:
                # autonomous mode — ITE reads EC stored settings
                if lr.array_control is not None:
                    try:
                        set_feature(fd, lr.array_control, [0x01])
                        print(f"{label} autonomous mode ON")
                        ok = True
                    except OSError as e:
                        if verbose:
                            print(f"{label} autonomous mode failed: {e}")
    finally:
        os.close(fd)
    return ok


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def parse_color(s):
    h = s.lstrip("#")
    if len(h) != 6:
        raise argparse.ArgumentTypeError(f"bad color '{s}', use hex like ff0000")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def main():
    ap = argparse.ArgumentParser(
        description="Initialise ASUS keyboard backlight via HID Lighting reports. "
                    "Works on any ASUS laptop whose keyboard controller exposes "
                    "HID Lighting & Illumination (Usage Page 0x59 / 0xFF59).",
    )
    ap.add_argument(
        "-c", "--color", type=parse_color, metavar="RRGGBB",
        help="Force a colour (hex). Without this flag the controller uses "
             "the colour stored by asusd / asusctl.",
    )
    ap.add_argument(
        "-d", "--device", metavar="PATH",
        help="hidraw device path (auto-detected when omitted).",
    )
    ap.add_argument(
        "-r", "--retry", type=int, default=5,
        help="Retries when the device hasn't appeared yet (default 5).",
    )
    ap.add_argument(
        "--retry-delay", type=float, default=2.0,
        help="Seconds between retries (default 2).",
    )
    ap.add_argument(
        "-v", "--verbose", action="store_true",
        help="Print extra diagnostics.",
    )
    ap.add_argument(
        "--list", action="store_true", dest="list_devices",
        help="List discovered devices and exit.",
    )
    args = ap.parse_args()

    # ----- manual device path -----
    if args.device:
        # still parse its descriptor to find the report IDs
        # find the HID sysfs node that owns this hidraw
        hidraw_name = os.path.basename(args.device)
        hid_dirs = glob.glob(f"/sys/class/hidraw/{hidraw_name}/device")
        if not hid_dirs:
            print(f"error: cannot find sysfs node for {args.device}", file=sys.stderr)
            sys.exit(1)
        real = os.path.realpath(hid_dirs[0])
        desc_path = os.path.join(real, "report_descriptor")
        try:
            with open(desc_path, "rb") as f:
                desc = f.read()
        except OSError:
            print(f"error: cannot read descriptor for {args.device}", file=sys.stderr)
            sys.exit(1)
        reports = parse_lighting_reports(desc)
        if not reports:
            print(f"error: {args.device} has no HID Lighting collections", file=sys.stderr)
            sys.exit(1)
        devices = [AsusKbdDevice(hidraw_name, args.device, reports)]
    else:
        devices = discover_devices(retry=args.retry, retry_delay=args.retry_delay)

    if not devices:
        print("error: no ASUS HID device with Lighting support found", file=sys.stderr)
        print("       (is there an ASUS keyboard HID device in /sys/bus/hid/devices/ ?)",
              file=sys.stderr)
        sys.exit(1)

    # ----- list mode -----
    if args.list_devices:
        for d in devices:
            print(f"{d.hid_id}  →  {d.hidraw_path}")
            for lr in d.lighting:
                print(f"  {lr}")
        sys.exit(0)

    # ----- init -----
    any_ok = False
    for dev in devices:
        print(f"device: {dev.hidraw_path}  ({dev.hid_id})")
        if init_device(dev, color=args.color, verbose=args.verbose):
            any_ok = True

    if any_ok:
        print("keyboard backlight ready")
    else:
        print("warning: commands sent but could not confirm success", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
