# Stable serial device with udev

USB-serial device names (`/dev/ttyUSB0`, `/dev/ttyACM0`, ...) are assigned in
enumeration order and can change between reboots or when other USB devices are
plugged in. A `udev` rule creates a **stable symlink** that always points at your
Arduino, so the Output's *Serial device* option keeps working.

## 1. Identify the adapter

Plug in the Arduino and look at the kernel log or list serial devices:

```bash
dmesg | grep -i tty          # shows e.g. "... ttyUSB0"
ls -l /dev/serial/by-id/     # stable per-device paths, if available
```

Then read the USB identifiers for the port (replace `ttyUSB0` if different):

```bash
udevadm info -a -n /dev/ttyUSB0 | grep -E 'idVendor|idProduct|serial' | head
```

Common Arduino USB-serial chips:

| Chip | VID:PID |
|---|---|
| CH340 / CH341 (many Nano/Uno clones) | `1a86:7523` |
| FTDI FT232 | `0403:6001` |
| Genuine Uno / Mega (ATmega16U2) | `2341:0043` |

## 2. Create the rule

Create `/etc/udev/rules.d/99-stepper-serial.rules`.

**Option A — match by VID:PID** (simplest; use if you have only one such
adapter):

```udev
SUBSYSTEM=="tty", ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="7523", SYMLINK+="stepper"
```

**Option B — match by serial number** (use when you have several identical
adapters; substitute the serial you found in step 1):

```udev
SUBSYSTEM=="tty", ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="7523", ATTRS{serial}=="A50285BI", SYMLINK+="stepper"
```

> The VID:PID and serial above are **examples** — replace them with the values
> reported by `udevadm` for *your* adapter.

## 3. Reload and verify

```bash
sudo udevadm control --reload-rules
sudo udevadm trigger
ls -l /dev/stepper        # -> symlink to the real /dev/ttyUSB* node
```

## 4. Point the Output at the symlink

Set the Output's **Serial device** option to the symlink, e.g. `/dev/stepper`.
It will now survive reboots and re-plugs.

## Permissions

The Mycodo service user must be able to open the port. On most distributions the
serial device belongs to the `dialout` group:

```bash
sudo usermod -aG dialout <mycodo-service-user>
```

Log out / restart the service for the group change to take effect.
