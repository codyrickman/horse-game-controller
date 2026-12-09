# Companion App

Cross-platform (Windows / Linux) desktop app for the horse game
controller. Lets you calibrate the controller and view live sensor
data over USB serial.

Built with Python + Tkinter and
[pyserial](https://pypi.org/project/pyserial/).

## Run in development

Use Python 3.10 or newer. Run the following commands from the repository root.
The editable install picks up source changes; restart the app after editing.

### Linux

Install Python's Tk support if your distribution packages it separately. On
Debian/Ubuntu:

```sh
sudo apt install python3-venv python3-tk
```

Then create the environment and run:

```sh
cd companion
python3 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/python -m companion_app
```

### Windows (PowerShell)

Install Python from [python.org](https://www.python.org/downloads/windows/),
including the Tcl/Tk component and Python launcher.

```powershell
cd companion
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe -m companion_app
```

These commands use the environment's Python directly, so activation and
PowerShell execution-policy changes are unnecessary. If you do activate the
environment, `horse-companion` is also available.

### Development checks

From `companion/`, using the environment created above:

```sh
# Linux
.venv/bin/python -m tkinter
.venv/bin/python -m unittest discover -s ../tests -v
```

```powershell
# Windows
.\.venv\Scripts\python.exe -m tkinter
.\.venv\Scripts\python.exe -m unittest discover -s ..\tests -v
```

The Tk command opens a test window; close it before continuing. Chart widget
tests require a graphical desktop and are skipped when a display is unavailable.
On Linux, the serial device may require membership in a group such as `dialout`
(distribution-dependent); log out and back in after changing group membership.
Close other serial monitors before connecting. Do not run the app as root.

## Connect and view controller data

1. Start the app and click **Refresh** if the controller was plugged in afterward.
2. Select the controller and click **Connect**. A single matching port is selected
   automatically; multiple controllers require an explicit selection.
3. Streaming starts automatically. **Live Data > Values** shows all reported
   axes and button booleans, including `button_bootsel`; **Charts** shows gauges,
   traces, and pressed/released indicators.
4. Use **Stop Streaming** to pause, or **Disconnect** to stop the stream and
   release the port before flashing firmware.

Discovery matches manufacturer `Creative Mind Studios` and product
`Horse Game Controller V1`, ignoring case and surrounding whitespace. These
strings must match the firmware's `config.py` and the companion constants in
`src/companion_app/serial_link.py` when changing device branding.
On Windows, the product may be supplied in the port's friendly description;
if the manufacturer is a driver label, the known development VID/PID is also
required. The shared MicroPython VID/PID alone never selects a device.
If the OS omits identity metadata, enter the known port manually rather than
automatically selecting an unrelated serial device.

There is one nonblocking, buffered serial reader for the whole app. It retains
partial JSON lines, drains available frames, displays the newest snapshot each
UI tick, and routes calibration replies separately. Calibration reads remain
asynchronous while streaming. Serial/protocol errors appear in the status bar,
and disconnected devices clear stale values.

## Build for distribution

### Standalone applications (no Python installation required)

Use [PyInstaller](https://pyinstaller.org/) in the development environment.
Build Windows releases on Windows and Linux releases on Linux; PyInstaller
does not cross-compile. Build for each target CPU architecture separately.
The following commands assume you are in `companion/` and have completed the
editable install above.

#### Windows (PowerShell)

```powershell
.\.venv\Scripts\python.exe -m pip install pyinstaller
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean --onedir --windowed --name HorseControllerCompanion --paths src src/companion_app/__main__.py
.\dist\HorseControllerCompanion\HorseControllerCompanion.exe
Compress-Archive -Path .\dist\HorseControllerCompanion -DestinationPath .\dist\HorseControllerCompanion-windows.zip -Force
```

Ship the ZIP and extract it before launching the `.exe`. Keep the entire
`HorseControllerCompanion` folder, including its `_internal` contents; the
executable alone is not sufficient. For debugging startup failures, rebuild
with `--console` instead of `--windowed` and launch from PowerShell.

#### Linux

```sh
.venv/bin/python -m pip install pyinstaller
.venv/bin/python -m PyInstaller --noconfirm --clean --onedir --name HorseControllerCompanion --paths src src/companion_app/__main__.py
./dist/HorseControllerCompanion/HorseControllerCompanion
tar -czf dist/HorseControllerCompanion-linux.tar.gz -C dist HorseControllerCompanion
```

Ship the archive and extract it before running the executable. Keep the entire
folder. The terminal remains available for error output. Build on the oldest
Linux distribution you intend to support: PyInstaller does not bundle glibc,
and binaries built on newer systems may not run on older ones. A compatible
graphical desktop and system libraries are still required.

PyInstaller collects Tkinter/Tcl/Tk and the app's Python dependencies; no new
plotting libraries are needed. These are portable application folders, not
installers. Test each archive on a clean target machine without Python installed:
launch the app, check Charts with a connected controller, and verify calibration
read/write and USB serial access. Windows SmartScreen may warn about unsigned
builds; public releases should be signed through an appropriate signing process.
Linux users still need serial-device permissions.

### Python wheel and source archive

For users who already have Python and Tk installed, build the platform-independent
Python package instead of a standalone executable:

```sh
# Linux:
.venv/bin/python -m pip install build
.venv/bin/python -m build
```

```powershell
# Windows:
.\.venv\Scripts\python.exe -m pip install build
.\.venv\Scripts\python.exe -m build
```

The existing Hatch configuration creates a `.whl` and `.tar.gz` in `dist/`.
Recipients install the wheel with `python -m pip install <path-to-wheel.whl>`
and run `horse-companion` or `python -m companion_app` in their environment.
Pip installs `pyserial`; Tk support must be provided by their Python/system
installation. Building a wheel does not create a Windows or Linux executable.

## Layout

- `src/companion_app/app.py` – main window, port selection, tabs.
- `src/companion_app/serial_link.py` – JSON-over-serial link to the firmware.
- `src/companion_app/live_view.py` – live sensor data tab.
- `src/companion_app/charts.py` – dynamically discovered controller charts.
- `src/companion_app/calibration.py` – calibration read/edit/write tab.

## Controller charts

Connect to the controller, open **Live Data**, then select **Charts**. Streaming
starts on connection; use **Start Streaming** if it was paused.
The Values and Charts views share one stream reader.

- Every numeric axis gets raw/calibrated gauges and a bounded trace of the last
  120 displayed samples.
- Boolean fields are button indicators. Fields whose names start with `button`
  also accept numeric `0`/`1` states.
- Select any two different axes for an XY position plot. It uses calibrated
  values when both are available, otherwise raw values.
- New fields appear automatically; fields absent from a complete snapshot are
  removed. Axes present only in `cal` are supported too.
- **Clear History** resets observed ranges and samples, useful before another
  calibration pass or after changing devices.

The firmware's existing `{"raw": {...}, "cal": {...}}` stream is sufficient;
no axis/button list is hardcoded. Use flat field names with numeric axes and
boolean buttons. Unsupported or non-finite values are identified in the view.

Ranges are observed sample minima/maxima, not device-specified calibration
limits. Move axes through their full travel; the XY crosshair marks the
observed-range midpoint, not a measured neutral/dead zone. Raw and calibrated
traces are independently scaled and retain their original numeric units.
The current firmware's calibration mapping is a stub, so raw/calibrated charts
will match until real scaling is implemented.
