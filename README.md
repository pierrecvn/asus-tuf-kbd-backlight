# asus-tuf-kbd-backlight

Fix keyboard backlight on ASUS TUF Gaming laptops that only works after booting Windows first.

One script, one systemd service, zero kernel module to compile.

## The problem

On a cold boot to Linux the keyboard backlight stays **off**.
Booting Windows first and then rebooting into Linux makes it work — but that's
obviously not a real solution.

The `asus-wmi` kernel driver and `asusd` correctly save RGB settings into the
EC shared memory via WMI/SMI, but **never tell the ITE keyboard micro-controller
to actually turn the LEDs on**.  Windows does this through ATK / Armoury Crate
by sending HID Lighting feature reports; Linux doesn't.

## The fix

This project sends the right **HID Lighting and Illumination** (USB HID Usage
Page 0x59) feature reports to the ITE I2C-HID controller at boot.  Two reports
are enough:

| Report ID | Name                | What it does                        |
|-----------|---------------------|-------------------------------------|
| `0x36`    | Lamp Array Control  | Enables autonomous mode (vendor)    |
| `0x46`    | Lamp Array Control  | Enables autonomous mode (standard)  |

In autonomous mode the ITE chip reads the colour / brightness settings that
`asusd` already wrote to the EC, and the keyboard lights up.

You can also bypass autonomous mode and force a colour directly from the
command line.

## Tested on

| Laptop                        | Distro        | Kernel | Status |
|-------------------------------|---------------|--------|--------|
| ASUS TUF Gaming A16 FA608PM  | Pop!_OS 24.04 | 6.17   | works  |

> Other ASUS TUF / ROG laptops with an ITE I2C-HID controller
> (`0018:0B05:19B6`) will very likely work too.  Open an issue if yours
> doesn't — PRs welcome.

## Prerequisites

- **Linux** (any distro with systemd)
- **Python 3** (no pip packages needed — stdlib only)
- **asusd / asusctl** (recommended, handles WMI colour settings)
  - Install: <https://asus-linux.org>
- Root / sudo access

### How to check if your laptop is compatible

```bash
# You should see an ITE HID device like this:
ls /sys/bus/hid/devices/ | grep 0018:0B05
# Expected output:  0018:0B05:19B6.0002  (or similar)
```

If you see nothing, your laptop uses a different controller and this fix won't
apply.

## Install

```bash
git clone https://github.com/YOUR_USER/asus-tuf-kbd-backlight.git
cd asus-tuf-kbd-backlight
sudo ./install.sh
```

That's it.  The keyboard should light up immediately, and it will keep working
on every future boot.

## Uninstall

```bash
sudo ./uninstall.sh
```

## Manual usage

```bash
# Autonomous mode — uses the colour stored by asusctl / asusd
sudo asus-kbd-backlight-init

# Force a specific colour (hex)
sudo asus-kbd-backlight-init -c ff0000    # red
sudo asus-kbd-backlight-init -c 00ff88    # green-cyan
sudo asus-kbd-backlight-init -c ffffff    # white

# Specify a device manually
sudo asus-kbd-backlight-init -d /dev/hidraw1

# More retries at boot (useful if HID device takes time to appear)
sudo asus-kbd-backlight-init -r 15 --retry-delay 3
```

### Combine with asusctl

`asusctl` controls brightness and saves colour settings to the EC.
This script makes sure the ITE chip actually **uses** those settings.

```bash
# Set brightness via asusctl (off / low / med / high)
asusctl -k high

# Set colour via asusctl, then re-init to apply
asusctl aura static -c 00ffcc
sudo asus-kbd-backlight-init
```

## How it works (technical)

```
                    asus-wmi          WMI / SMI           EC shared memory
  asusctl  ───────►  kernel  ──────────────────────────►  (MMIO 0xFEDD8B00)
                    module                                 KBLL, KBLM, KBS1-3 …
                                                                │
                                                                │  (EC writes
                                                                │   status here)
                                                                ▼
                                                          ITE MCU reads
                                                          settings but needs
                                                          HID init to start
                                                                │
  this script  ──►  /dev/hidraw  ──►  I2C-HID  ──────────────►─┘
                    Feature Reports     bus         Report 0x36/0x46
                    (HID Lighting)                  "autonomous mode ON"
```

1. `asusctl` / `asusd` sets colour + brightness via WMI → BIOS/EC stores them
   in shared MMIO memory
2. The ITE keyboard controller has access to those settings but won't use them
   until it receives a HID Lighting "autonomous mode" command
3. This script sends that command through the hidraw interface
4. The keyboard lights up

### Key files on your system

| Path | Purpose |
|------|---------|
| `/sys/class/leds/asus::kbd_backlight/` | sysfs LED (brightness, kbd_rgb_mode) |
| `/sys/bus/hid/devices/0018:0B05:19B6.*/` | ITE I2C-HID device |
| `/dev/hidrawN` | Raw HID access to ITE controller |
| `/etc/asusd/aura_tuf.ron` | asusd colour / mode config |

## Project structure

```
.
├── asus-kbd-backlight-init.py   # the script (stdlib python3, no deps)
├── asus-kbd-backlight.service   # systemd unit (runs at boot after asusd)
├── install.sh                   # one-command installer
├── uninstall.sh                 # clean removal
├── LICENSE                      # MIT
└── README.md
```

## Troubleshooting

**The service starts but keyboard stays off**

Check the journal:
```bash
journalctl -u asus-kbd-backlight -e
```

If it says "device not found", your hidraw number may differ.  Find it:
```bash
ls /sys/bus/hid/devices/0018:0B05:*/hidraw/
```
Then force it:
```bash
sudo asus-kbd-backlight-init -d /dev/hidrawN
```

**Keyboard lights up but wrong colour**

The autonomous mode reads from EC settings.  Update them:
```bash
asusctl aura static -c ffffff    # set white
sudo asus-kbd-backlight-init     # re-init
```

**Works but turns off on suspend/resume**

Add a resume hook — create `/etc/systemd/system/asus-kbd-backlight-resume.service`:
```ini
[Unit]
Description=ASUS TUF Keyboard Backlight resume
After=suspend.target hibernate.target

[Service]
Type=oneshot
ExecStart=/usr/local/bin/asus-kbd-backlight-init

[Install]
WantedBy=suspend.target hibernate.target
```
Then: `sudo systemctl enable asus-kbd-backlight-resume.service`

## Contributing

Found another ASUS model that this fixes?  Open a PR adding it to the
compatibility table.  If your laptop has a different ITE product ID, the script
can be easily extended — just change `ITE_PRODUCT` at the top of the Python
file.

## License

[MIT](LICENSE)
