# Horse Game Controller

A custom game controller built on a Raspberry Pi Pico 2 running
MicroPython, with a cross-platform companion app for calibration and
live sensor monitoring.

## Repository Layout

- [`firmware/`](firmware/README.md) – MicroPython firmware for the
  RPi Pico 2: sensor acquisition, calibration, USB HID gamepad
  reporting, and a serial link to the companion app.
- [`companion/`](companion/README.md) – Desktop companion app
  (Windows / Linux, Python + Tkinter) for calibrating the controller
  and viewing live sensor data.

## Quick Start

**Firmware** – copy the contents of `firmware/` to a Pico 2 running
MicroPython (see [firmware/README.md](firmware/README.md)).

**Companion app**:

```sh
cd companion
python -m venv .venv && source .venv/bin/activate
pip install -e .
horse-companion
```

## How They Talk

The firmware exposes a newline-delimited JSON protocol over the USB
CDC serial port (see `firmware/controller/comms.py`), which the
companion app uses for calibration and live data streaming. Gameplay
input is reported separately as a USB HID gamepad.
