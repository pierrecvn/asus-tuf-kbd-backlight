# asus-tuf-kbd-backlight

Fix keyboard backlight on ASUS laptops that only works after booting Windows first.

One script, one systemd service, zero kernel module to compile.
Works on **any ASUS laptop** whose keyboard controller exposes HID Lighting — no hardcoded device IDs or report IDs.

## The problem

On a cold boot to Linux the keyboard backlight stays **off**.
Booting Windows first and then rebooting into Linux makes it work — but that's not a real solution.

The `asus-wmi` kernel driver and `asusd` correctly save RGB settings into the EC via WMI/SMI, but **never tell the keyboard micro-controller to actually turn the LEDs on**. Windows does this through ATK / Armoury Crate by sending HID Lighting feature reports; Linux doesn't.

## The fix

This script:

1. **Scans** every HID device with ASUS vendor ID (`0x0B05`) on any bus (USB, I2C, …)
2. **Parses** each HID report descriptor to find Lighting & Illumination collections (Usage Page `0x59` standard and `0xFF59` vendor)
3. **Extracts** the correct Report IDs at runtime (nothing hardcoded)
4. **Sends** the right feature reports to enable the backlight

Two HID reports are enough:

| Usage | Name               | What it does                     |
|-------|--------------------|----------------------------------|
| 0x70  | Lamp Array Control | Enables autonomous lighting mode |

In autonomous mode the keyboard controller reads the colour / brightness settings that `asusd` already wrote to the EC, and the keyboard lights up.

You can also bypass autonomous mode and force a colour directly.

## Tested on

| Laptop                       | Distro        | Kernel | Status |
|------------------------------|---------------|--------|--------|
| ASUS TUF Gaming A16 FA608PM | Pop!_OS 24.04 | 6.17   | works  |

> Any ASUS laptop with a keyboard controller that exposes HID Lighting
> (Usage Page 0x59 / 0xFF59) should work. The script discovers everything
> at runtime. Open an issue or PR to add your model to the table.

## Prerequisites

- **Linux** (any distro with systemd)
- **Python 3.9+** (stdlib only — no pip packages)
- **asusd / asusctl** (recommended — handles WMI colour/brightness settings)
  - Install: <https://asus-linux.org>
- Root / sudo access

### How to check if your laptop is compatible

```bash
# Run the script in list mode — it will show discovered devices
sudo python3 asus-kbd-backlight-init.py --list

# Example output:
# 0018:0B05:19B6.0002  →  /dev/hidraw1
#   LightingReports(standard: info=0x41, range=0x45, ctrl=0x46)
#   LightingReports(vendor: info=0x31, range=0x35, ctrl=0x36)
```

If you see `LightingReports` with a `ctrl` value, your laptop is compatible.
If the script prints "no ASUS HID device with Lighting support found", your laptop uses a different backlight mechanism and this fix won't apply.

## Install

```bash
git clone https://github.com/YOUR_USER/asus-tuf-kbd-backlight.git
cd asus-tuf-kbd-backlight
sudo ./install.sh
```

That's it. The keyboard should light up immediately, and it will keep working on every future boot.

## Uninstall

```bash
sudo ./uninstall.sh
```

## Usage

```bash
# Autonomous mode — uses the colour stored by asusctl / asusd
sudo asus-kbd-backlight-init

# Force a specific colour (hex)
sudo asus-kbd-backlight-init -c ff0000    # red
sudo asus-kbd-backlight-init -c 00ff88    # cyan
sudo asus-kbd-backlight-init -c ffffff    # white

# List discovered devices
sudo asus-kbd-backlight-init --list

# Verbose output
sudo asus-kbd-backlight-init -v

# Target a specific hidraw device
sudo asus-kbd-backlight-init -d /dev/hidraw1

# More retries at boot (useful if HID device takes time to appear)
sudo asus-kbd-backlight-init -r 15 --retry-delay 3
```

### Combine with asusctl

`asusctl` controls brightness and saves colour settings to the EC.
This script makes sure the keyboard controller actually **uses** those settings.

```bash
asusctl -k high                      # brightness
asusctl aura static -c 00ffcc        # save colour to EC
sudo asus-kbd-backlight-init         # tell controller to use it
```

## How it works

```
                    asus-wmi          WMI / SMI           EC shared memory
  asusctl  ───────►  kernel  ──────────────────────────►  (MMIO 0xFEDD8B00)
                    module                                 KBLL, KBLM, KBS1-3…
                                                                │
                                                                │  EC writes
                                                                │  status here
                                                                ▼
                                                          keyboard MCU reads
                                                          settings but needs
                                                          HID init to start
                                                                │
  this script  ──►  /dev/hidraw  ──►  I2C / USB  ──────────►──┘
                    Feature Reports     HID bus
                    (Usage Page 0x59)   "autonomous mode ON"
```

1. `asusctl` / `asusd` sets colour + brightness via WMI → EC stores them
2. The keyboard controller has access to those settings but won't use them until it receives a HID Lighting "autonomous mode" command
3. This script **parses the HID report descriptor** to find the right report IDs, then sends the command through the hidraw interface
4. The keyboard lights up

### Why it's universal

The script doesn't hardcode any device ID, product ID, or report ID. Instead:

- It scans **all** HID devices matching ASUS vendor `0x0B05`
- For each, it reads and parses the **HID report descriptor**
- It looks for **Usage Page 0x59** (standard) and **0xFF59** (vendor) Lighting collections
- It maps collection usages to their report IDs at runtime
- Different ASUS models may assign different report IDs — the script handles that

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

```bash
journalctl -u asus-kbd-backlight -e
```

If "no ASUS HID device with Lighting support found": your laptop may not expose the HID Lighting interface.  Check `sudo asus-kbd-backlight-init --list`.

**Keyboard lights up but wrong colour**

The autonomous mode reads from EC settings. Update them:
```bash
asusctl aura static -c ffffff
sudo asus-kbd-backlight-init
```

**Works but turns off on suspend/resume**

Create `/etc/systemd/system/asus-kbd-backlight-resume.service`:
```ini
[Unit]
Description=ASUS keyboard backlight resume
After=suspend.target hibernate.target

[Service]
Type=oneshot
ExecStart=/usr/local/bin/asus-kbd-backlight-init

[Install]
WantedBy=suspend.target hibernate.target
```
Then: `sudo systemctl enable asus-kbd-backlight-resume.service`

## Contributing

Found another ASUS model that works? Open a PR and add it to the compatibility table.
The script should work as-is on any model with HID Lighting support — no code changes needed.

## License

[MIT](LICENSE)
