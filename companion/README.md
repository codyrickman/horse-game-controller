# Companion App

Cross-platform (Windows / Linux) desktop app for the horse game
controller. Lets you calibrate the controller and view live sensor
data over USB serial.

Built with Python + Tkinter (ships with Python) and
[pyserial](https://pypi.org/project/pyserial/).

## Setup

```sh
cd companion
python -m venv .venv
# Linux:
source .venv/bin/activate
# Windows:
# .venv\Scripts\activate
pip install -e .
```

## Run

```sh
horse-companion
# or
python -m companion_app
```

## Layout

- `src/companion_app/app.py` – main window, port selection, tabs.
- `src/companion_app/serial_link.py` – JSON-over-serial link to the firmware.
- `src/companion_app/live_view.py` – live sensor data tab.
- `src/companion_app/calibration.py` – calibration read/edit/write tab.
