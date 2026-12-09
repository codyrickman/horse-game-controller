# Firmware

MicroPython firmware for the horse game controller, targeting the
Raspberry Pi Pico 2 (RP2350).

## Layout

- `boot.py` – runs first on power-up; low-level/USB setup.
- `main.py` – main loop: read sensors → apply calibration → send HID
  reports → service the companion-app serial link.
- `config.py` – USB identity, pin assignments and tuning constants.
- `controller/` – firmware modules:
  - `sensors.py` – raw sensor acquisition (ADC/GPIO).
  - `calibration.py` – calibration persistence and application.
  - `hid_report.py` – composite USB descriptors, HID requests, and gamepad reports.
  - `comms.py` – newline-delimited JSON protocol for the companion app.

## Flashing

1. Install [MicroPython 1.26 or newer for the Pico 2](https://micropython.org/download/RPI_PICO2/)
   (hold BOOTSEL, copy the `.uf2`).
2. Install [mpremote](https://docs.micropython.org/en/latest/reference/mpremote.html)
   in a host Python virtual environment. From the repository root:

   ```sh
   python3 -m venv .venv
   .venv/bin/python -m pip install -r requirements.txt
   .venv/bin/python scripts/flash_dev.py --list
   .venv/bin/python scripts/flash_dev.py --port /dev/ttyACM0
   ```

   On Windows, use `.venv\Scripts\python.exe` and a port such as `COM3`.
   Close the companion app or any serial monitor before deploying.
   The script copies only firmware files, preserves `calibration.json`,
   and hard-resets the board so the firmware starts automatically.
   It deploys this repository's Python firmware, not the initial MicroPython UF2.

3. After the first deployment, the script can identify the controller:

   ```sh
   .venv/bin/python scripts/flash_dev.py
   .venv/bin/python scripts/flash_dev.py --serial YOUR_BOARD_SERIAL
   ```

   Automatic selection requires exactly one matching controller. With multiple
   controllers attached, select a serial number from `--list` or an explicit port.
   The script works regardless of the current working directory (use its full
   path when invoking it from elsewhere). Errors exit nonzero.

## USB identity

`boot.py` configures a composite USB CDC + HID gamepad before `main.py` starts,
preserving MicroPython's built-in CDC serial interface and VID/PID.
The OS reports these strings from `config.py`:

- Manufacturer: `Creative Mind Studios`
- Product: `Horse Game Controller V1`
- Serial number: the Pico's unique hardware ID as uppercase hexadecimal.

Match the manufacturer/product strings to distinguish this firmware from other
USB devices; use the serial number to distinguish individual controllers.
These strings are not allocated numeric USB vendor/product IDs. A distributed
product needs an authorized VID/PID assignment rather than an invented pair.
The companion app filters ports using this manufacturer/product identity.
If identity metadata is unavailable on the host, enter the controller's port
shown by the script's `--list` output manually.

The flashing script uses `mpremote resume` to avoid an automatic soft reset,
which would disconnect runtime USB. Use a hard reset or unplug/replug to
re-enumerate with the configured identity. USB configuration requires a
MicroPython build with `machine.USBDevice` support.

## USB gamepad

The composite device provides both interfaces at once:

- **CDC serial** for the companion app, calibration, and the MicroPython REPL.
- **HID gamepad** for native Windows and Linux input drivers. No custom host
  driver or running companion app is required for gameplay.

The gamepad reports the current hardware's `x` and `y` axes as unsigned 16-bit
values (`0..65535`, nominal center `32768`). The onboard BOOTSEL button
(`button_bootsel`) is button 1; `button_a` and `button_b` are buttons 2 and 3.
Each five-byte report contains little-endian X/Y followed by
the three button bits and five zero padding bits. Missing or incorrectly typed
controls are errors; integer axis values outside the HID range are clipped.
The HID report descriptor and packing live together in `controller/hid_report.py`;
adding hardware controls requires extending both there, while the companion
charts still discover reported fields automatically.

The interrupt endpoint has a 10 ms polling interval. Reports are sent when
state changes, or when requested by HID `SET_IDLE`, at the main-loop cadence.
Busy or not-yet-configured hosts are retried on subsequent ticks; a pending
report's buffer is never mutated. Failed/short transfers are reported over
serial outside the USB callback and retried. USB resets clear pending transfers.
The runtime HID interface and endpoint are allocated after the built-in CDC
resources so their descriptors do not conflict.

The existing calibration mapping still passes raw readings through. Real
min/center/max scaling is not implemented by this USB change. The HID sender
expects integer ADC-range axis values and boolean buttons.

BOOTSEL is sampled with MicroPython's `rp2.bootsel_button()` API, which safely
handles its shared flash chip-select pin; it is not an ordinary GPIO input.
Its boolean state also appears in the companion's raw/calibrated stream and
is automatically displayed by Charts. Press it during normal operation to use
button 1. Holding BOOTSEL while resetting or powering up still enters the
board's UF2 bootloader instead of running the controller firmware.
Existing game bindings for buttons A/B must be updated from 1/2 to 2/3.

### Verify on hardware

Flash with `scripts/flash_dev.py`, then unplug/replug or hard-reset the Pico.
Do not use a raw-REPL soft reset to test enumeration: it clears runtime USB and
may skip `boot.py`. The build must include `machine.USBDevice.BUILTIN_CDC`.

- **Windows:** run `joy.cpl`, open the controller's Properties/Test page, and
  move both axes and press all three buttons. Device Manager should show a serial
  COM port as well as an HID game controller. Generic HID supports
  DirectInput-compatible games; this is not Xbox/XInput emulation. Games may
  require manual control mapping.
- **Linux:** inspect `lsusb -v` for CDC and HID interfaces, then find the
  controller in `/proc/bus/input/devices`. Use `evtest` on its `/dev/input/event*`
  device, or `jstest` if a `/dev/input/js*` node is available (these tools may
  need installation). Confirm both axes and all three buttons change.
- **Both:** connect the companion app to the serial port and stream Charts
  while checking gamepad input to verify both interfaces work simultaneously.

The VID/PID remains MicroPython's development identity, not an allocated ID
for a distributed product. The descriptors and transfer behavior can be tested
on the host, but Windows/Linux enumeration must also be checked with a real
Pico before claiming platform certification.
