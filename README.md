# Horse Game Controller

A custom game controller built on a Raspberry Pi Pico 2 running
MicroPython, with a cross-platform companion app for calibration and
live sensor monitoring.

The companion's **Live Data > Charts** view discovers axes and buttons from
the controller stream, showing gauges, traces, button indicators, and an XY plot
without a hardcoded control layout.

## Repository Layout

- [`firmware/`](firmware/README.md) – MicroPython firmware for the
  RPi Pico 2: sensor acquisition, calibration, USB HID gamepad
  reporting, and a serial link to the companion app.
- [`companion/`](companion/README.md) – Desktop companion app
  (Windows / Linux, Python + Tkinter) for calibrating the controller
  and viewing live sensor data.

## Quick Start

**Firmware** – use [`scripts/flash_dev.py`](scripts/flash_dev.py) to deploy to a
Pico 2 running MicroPython. The script identifies development controllers by
USB manufacturer/product strings and supports selecting a board by serial
number (see [firmware/README.md](firmware/README.md)).

**Companion app**:

```sh
cd companion
python -m venv .venv && source .venv/bin/activate
pip install -e .
horse-companion
```

For Windows/Linux development setup and standalone distribution builds, see
the [companion instructions](companion/README.md).

## How They Talk

The firmware exposes a newline-delimited JSON protocol over the USB
CDC serial port (see `firmware/controller/comms.py`), which the
companion app uses for calibration and live data streaming. Gameplay
input is reported separately as a USB HID gamepad on the same composite USB
device (X, Y, and yaw axes and three button slots, with onboard BOOTSEL as button 1).
X combines HX711 load cells on GP2/GP3 and GP4/GP5; button slots A/B are
currently disabled. A third HX711 on GP6/GP7 reads the left stirrup and
changes Y over time.
Windows uses generic HID/DirectInput, not
Xbox/XInput; Linux uses its standard HID input driver.
