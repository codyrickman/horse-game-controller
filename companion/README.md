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
   axes (including `rx` and `ry`) and button booleans, including `button_a` through `button_y`; **Charts** shows gauges,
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

## Update firmware

The Pico must already have MicroPython installed and be running the controller
firmware. Connect it, then select **Firmware** to check public GitHub releases.
The app compares numeric firmware versions and asks before installing a newer
release. Older and development firmware may report an unknown version: the app
cannot determine whether such a controller is older and warns before offering an
update. No GitHub token is required.

The update replaces the firmware files, including any customized `config.py`.
Saved `calibration.json` is not overwritten; unsaved calibration or controls
changes are lost. Keep the controller powered and connected until the update
finishes. Files are verified after copying, but updates are not atomic.
Reconnect after the controller restarts and check **Firmware** again to verify
the reported version. A failed transfer can leave incomplete firmware; close the
companion and recover with `scripts/flash_dev.py --port <port>` as described in
the [firmware flashing instructions](../firmware/README.md#flashing).

The download is checked against GitHub's published size and SHA-256 digest.
This detects mismatches but is not an independent digital signature. GitHub
rate limits, network errors, or missing releases are reported in the app.
The packaged Windows executable requests administrator permission at startup;
declining the UAC prompt prevents it from running. This does not disable TLS
certificate verification or establish why a certificate error occurred.

Windows SmartScreen may warn that the downloaded app is unrecognized. A
publicly trusted code-signing certificate identifies the publisher, but new
signed releases can still trigger SmartScreen until they gain reputation.
Self-signed certificates do not establish public trust. See Microsoft's
[code-signing options](https://learn.microsoft.com/en-us/windows/apps/package-and-deploy/code-signing-options).

## Calibrate the reins

Flash the current firmware, connect the controller, and open **Calibration**:

1. Release both reins, hold them still for at least one second, and select
   **Capture Neutral**.
2. Apply medium force to the left rein (HX711 on GP4/GP5) only, hold it steady
   for at least one second, and select **Capture Left Medium**.
3. Apply maximum force to the left rein only, hold it steady, and select
   **Capture Left Maximum**.
4. Repeat for the right rein (HX711 on GP2/GP3) with **Capture Right Medium**
   and **Capture Right Maximum**.
5. Select **Save and Restart**. The app saves the readings on the controller
   and reboots it; reconnect after the controller reappears.

An exponential response maps neutral, medium and maximum to 0%, 50% and 100%
of each rein's contribution; readings beyond maximum are capped. The curve
is linear if medium is halfway between neutral and maximum. Equal opposing
contributions cancel. Calibration determines each sensor's polarity and
persists across controller resets and firmware flashes. Existing two-point
calibrations remain linear until recalibrated.
Both sensors must be ready for every capture. If a capture or save fails, the
app reports the error and allows a retry; **Start Over** discards the current
unsaved captures.

## Calibrate the stirrups

Connect the controller and use **Stirrup calibration** in the
**Calibration** tab:

1. Release both stirrups, hold them steady for one second, and select
   **Capture Neutral**.
2. Press the left stirrup all the way, hold it steady, and select **Capture Left Full**.
3. Release the left stirrup, press the right stirrup all the way, hold it steady,
   and select **Capture Right Full**.
4. Release both, select **Start Recording**, and tap both stirrups together five
   times, releasing both between taps. The displayed count advances on each release.
   Complete the taps within 30 seconds.
5. After the fifth tap the app automatically saves and restarts the controller.
   Reconnect after it restarts. If recording or saving fails, follow the error and retry.

Calibration uses each full press to determine the sensor's polarity and force scale and persists
across resets and firmware flashes. The scaled forces of both stirrups are
summed. Quick presses decrease Y over time; pulling both
reins increases it only as far as neutral (32768). By default, with stirrups
released and no both-rein braking, Y coasts from full forward to a 45% walking
level over 20 seconds and stays there; pull both reins to brake to neutral.
The walking level accounts for the Y deadzone, and
the first 5% of calibrated stirrup force is ignored to limit noise drift.
For counting, both stirrups must reach 10% of their full-press force together,
then both return to 5% or less. Each stirrup's button press threshold is 50%
of its average recorded tap peak, and release is 25%. During gameplay, release
either stirrup within 500 ms to generate a button tap, even while the other
is held. A squeeze longer than 500 ms holds the selected button until release
and restores Y to its value when that squeeze began. During the initial
500 ms, pressure still accelerates Y so quick taps retain their behavior.
While either stirrup remains in a long squeeze, stirrup acceleration and
coasting pause; both-rein braking still works. Overlapping long squeezes
hold until both have been released. Choose A, B, X, or Y under
**Stirrup tap/hold (1-4)** in the
**Controls** tab and select **Save Settings**. The labels correspond to HID
buttons 1, 2, 3, and 4 respectively; actual game mappings depend on the host
or controller-mapping software. Map the selected button to gallop/sprint.
After updating firmware and the companion app, recalibrate to set each stirrup's
tap sensitivity separately. Existing combined thresholds are divided by two
until recalibration.

After calibration, use **Tap sensitivity** in the **Calibration** tab: select
**Load**, choose a level from 1 to 5, then select **Save**. Level 1 uses the
recorded thresholds unchanged; levels 2–5 use 80%, 60%, 40%, and 20% of both
press and release thresholds. Higher sensitivity can cause accidental taps
from sensor noise. Changes persist without recalibrating or restarting and do
not change Y acceleration. Update the firmware if loading is unsupported.

The advanced JSON editor is separate from these workflows. Its legacy write
command changes the in-memory calibration data only; use the wizards to
persist and apply load-cell calibration.

## Set inputs, rein steering, and axis deadzones

Flash the current firmware, connect the controller, and open **Controls**.
Uncheck **Reins enabled** or **Stirrup enabled** to ignore that input for
gameplay. Disabling the reins centers steering and stops rein braking;
disabling the stirrup stops its Y acceleration, button taps, and holds; Y can still
coast toward the walking level if enabled. The sensors are still read for calibration and report
connection errors. Release the stirrup after re-enabling it before making a
new tap or squeeze; held pressure can affect Y immediately before rearming.
Live Values and Charts show
the resulting controller inputs, not the disabled sensors' individual forces.
Both inputs are enabled by default.

**Inactivity timeout (s; 0 = off)** defaults to 30 seconds, including for
existing calibrations. Set it from 0 to 3600 and select **Save Settings**.
After no enabled rein or stirrup sensor changes by roughly 1% of its
calibrated range for that long, all gamepad axes center, buttons release,
and rumble stops. A steady held input can therefore time out. Moving an
enabled sensor by that amount resumes control, including any held inputs.
Sensor noise may reset the timer. The motor test is unavailable while timed
out; move a sensor first. BOOTSEL and game rumble do not reset this timer.
This is a software inactivity feature, not a hardware safety watchdog.

Under **Y axis**, set **Accel (%)** for stirrup acceleration and **Brake (%)**
for both-rein deceleration, then select **Save Settings**. Each accepts 1–500%
and defaults to 100% (the previous rate). Try 200% braking for a faster stop.
When both inputs are active, their separately scaled contributions oppose
each other; braking cannot move Y past neutral.

Use **Coast (s)** to enable or disable the timed Y slowdown and set its
duration from 1 to 3600 seconds. The duration is the time from full forward
to the walking level; starting closer takes less time. Coasting is enabled
with a 20-second duration by default. When disabled, released controls hold Y
at its current value, although the separate tap rumble boost still fades.
Save settings to apply the change; the controller retains it across restarts.
Update the firmware if the companion reports that coasting is unsupported.

The **Rumble limit (%)** defaults to 0 and caps motor output; **Gain (%)**
defaults to 100 and amplifies game feedback from 0 to 500%. For example,
200% gain doubles a 20% request to 40%, subject to the limit. Existing settings
without gain use 100%; the limit now caps rather than scales each effect, so
weaker effects may become stronger. Save settings to apply them.
**Test motor** runs GP10 at the displayed limit for 500 ms, including unsaved
changes, without applying gain. Continuous
rumble stops after 10 seconds until the game requests zero intensity. Steam
Input, RDR Online, and Windows forwarding have not been verified. See the
[firmware wiring instructions](../firmware/README.md#rumble-motor) before testing.

Enable **Gallop rumble effect** and save settings to add a pulsing effect while
the connected gamepad's calibrated Y output is forward. Higher forward Y
deflection and recent stirrup taps make it faster and stronger; the tap boost
fades and scales down with forward Y. A long squeeze restores the boost from
the start of that press and stops its decay until release. Taps on the other
stirrup can still increase the boost without releasing the held gamepad button.
The motor continues pulsing rather than holding a constant PWM output;
both-rein braking still reduces the effect, and inactivity still stops it.
At the 45% walking level, unboosted
pulses request 60% motor PWM, capped by the rumble limit. With coasting enabled,
releasing the stirrups lets Y coast toward walking speed, reducing the effect.
Pull both reins to stop it. It estimates speed from
the controller rather than the game. It defaults off, needs a nonzero rumble
limit, and uses the stronger of
the gallop and game feedback, capped by that limit. Game gain does not change
gallop strength. Unlike continuous game feedback, gallop pulses can continue
past 10 seconds; check the motor and driver thermal ratings.

Choose **X** or **Yaw (Rz)** for rein steering. The selected axis follows the
rein difference and returns to center on release; the other stays centered.
X is the default when no setting has been saved. Both reins still affect Y.
The saved steering and X, Y, and yaw deadzone settings load automatically;
use **Reload** to discard
unsaved edits. Adjust each slider from 0 to 99% of that axis's travel from
center. The shaded region shows the proposed deadzone, the blue marker shows
the latest raw input, and the orange marker shows the controller's current
output using its saved setting. Markers update while streaming is enabled;
when paused they retain the last readings.

Select **Save Settings** to write the input switches, steering choice and deadzones to the controller. They apply
immediately without a restart and persist across resets and firmware flashes.
Values inside the region map to center (32768), while each remaining half-axis
is rescaled to retain full travel. All axes use center 32768; Y starts there
and, when coasting is enabled, moves toward a walking level after the stirrups
are released. A saved deadzone
also changes the output produced by a medium-force rein calibration.

For Steam on Windows, connect the controller and select **Copy Steam mapping**
at the bottom of the window, then paste it into Steam's device input setup.
This mapping was tested for the controller identity in the mapping string,
with X steering and stirrup tap A; save those settings first. It maps reins to
left-stick X, stirrup acceleration to negative left-stick Y, and taps to A.
It does not support yaw steering or other tap buttons. Steam's clipboard
import and the mapping may not work with other device identities or SDL
backends; verify the controls in Steam after importing.

## Build for distribution

### GitHub releases

When a pull request is merged into `main`, the release workflow reads the
repository-root `COMPANION_APP_VERSION` file. Set it to a numeric
`MAJOR.MINOR.PATCH` version and include it in the pull request. The workflow
creates a release tagged `companion-v<version>` with:

- A ZIP containing the companion source and version file.
- A standalone Windows x86-64 `.exe`.
- A Linux x86-64 AppImage, built on Ubuntu 22.04.

The workflow runs on pushes to `main` and checks GitHub for a pull request
merged at that exact commit; direct pushes do not publish releases. It retries
the check briefly while GitHub updates pull request metadata. If the merge is
not visible in time, rerun the workflow. Pushes made with `GITHUB_TOKEN` do not
normally trigger another workflow.

The source archive's Python package and app metadata are stamped with the
release version, and both executables are built from that archive. Existing
releases are skipped rather than replaced; an existing tag without a release
must be resolved manually. A failed upload may leave a draft release that
requires manual cleanup before retrying. The workflow needs `contents: write`
permission to publish. The binaries are unsigned and have not been verified
on every target system; Linux still requires compatible system libraries,
serial-device permissions, and FUSE to run AppImages normally.

Firmware uses a separate `firmware-v<version>` release and ZIP; see the
[firmware release instructions](../firmware/README.md#firmware-releases).

### Standalone applications (no Python installation required)

Use [PyInstaller](https://pyinstaller.org/) in the development environment.
Build Windows releases on Windows and Linux releases on Linux; PyInstaller
does not cross-compile. Build for each target CPU architecture separately.
The following commands assume you are in `companion/` and have completed the
editable install above.

#### Windows (PowerShell)

```powershell
.\.venv\Scripts\python.exe -m pip install pyinstaller
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean --onedir --windowed --uac-admin --icon src/companion_app/horse-controller.ico --add-data "src/companion_app/horse-controller.ico;companion_app" --name HorseControllerCompanion --paths src src/companion_app/__main__.py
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

PyInstaller collects Tkinter/Tcl/Tk and the app's Python dependencies, including
mpremote for firmware updates; no separate mpremote executable is needed.
These are portable application folders, not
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
Pip installs `pyserial` and `mpremote`; Tk support must be provided by their Python/system
installation. Building a wheel does not create a Windows or Linux executable.

## Layout

- `src/companion_app/app.py` – main window, port selection, tabs.
- `src/companion_app/serial_link.py` – JSON-over-serial link to the firmware.
- `src/companion_app/live_view.py` – live sensor data tab.
- `src/companion_app/charts.py` – dynamically discovered controller charts.
- `src/companion_app/calibration.py` – calibration read/edit/write tab.
- `src/companion_app/deadzone.py` – rein steering and visual X/Y/yaw deadzone settings.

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
The calibrated values include the controller's saved deadzones; raw values
remain unchanged.
