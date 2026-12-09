# Firmware

MicroPython firmware for the horse game controller, targeting the
Raspberry Pi Pico 2 (RP2350).

## Layout

- `boot.py` – runs first on power-up; low-level/USB setup.
- `main.py` – main loop: read sensors → apply calibration → send HID
  reports → service the companion-app serial link.
- `config.py` – pin assignments and tuning constants.
- `controller/` – firmware modules:
  - `sensors.py` – raw sensor acquisition (ADC/GPIO).
  - `calibration.py` – calibration persistence and application.
  - `hid_report.py` – USB HID gamepad reporting (stub).
  - `comms.py` – newline-delimited JSON protocol for the companion app.

## Flashing

1. Install [MicroPython for the Pico 2](https://micropython.org/download/RPI_PICO2/)
   (hold BOOTSEL, copy the `.uf2`).
2. Copy the contents of this directory to the board, e.g. with
   [mpremote](https://docs.micropython.org/en/latest/reference/mpremote.html):

   ```sh
   mpremote cp -r boot.py main.py config.py controller :
   ```

3. Reset the board. The firmware starts automatically.
