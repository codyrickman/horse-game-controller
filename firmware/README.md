# Firmware

MicroPython firmware for the horse game controller, targeting the
Raspberry Pi Pico 2 (RP2350).

## Layout

- `boot.py` – runs first on power-up; low-level/USB setup.
- `main.py` – main loop: read sensors → apply calibration → send HID
  reports → service the companion-app serial link.
- `config.py` – USB identity, pin assignments and tuning constants.
- `controller/` – firmware modules:
  - `sensors.py` – HX711 load-cell acquisition.
  - `rumble.py` – GP10 PWM motor and safety timeout.
  - `force_feedback.py` – HID PID effect reports and playback.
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

## Firmware releases

On a pull request merged into `main`, the firmware release workflow reads the
root `FIRWMARE_VERSION` file (the spelling is intentional). Set it to a numeric
`MAJOR.MINOR.PATCH`, with at most nine digits per component, and increment it
when releasing firmware changes. The workflow publishes a
`firmware-v<version>` release with a `HorseControllerFirmware-<version>.zip`
containing the MicroPython application files. The archive is not a MicroPython
UF2; install MicroPython separately. Existing releases are skipped; a tag
without a release must be resolved manually. A failed upload may leave a draft
that needs manual cleanup.

The workflow runs on pushes to `main` and checks that the pushed commit is
the merge commit of a pull request; direct pushes do not publish releases.
It retries briefly while GitHub updates pull request metadata. If the merge is
not visible in time, rerun the workflow. Pushes made with `GITHUB_TOKEN` do not
normally trigger another workflow.

The archive stamps its version into `controller/version.py`, which the
companion reads over serial. Development flashes report `development` rather
than a release version. The companion can download and install newer releases;
it preserves `calibration.json` but replaces `config.py` and other firmware
files. Updates are not atomic. After an interrupted update, reconnect the
board and use the explicit-port development flashing procedure above to
recover, including reinstalling MicroPython first if necessary.

## Sensor wiring and axis setup

Connect the first HX711's DT/DOUT to GP2 and SCK/PD_SCK to GP3; connect the
second HX711's DT/DOUT to GP4 and SCK/PD_SCK to GP5. Connect the left
stirrup HX711's DT/DOUT to GP6 and SCK/PD_SCK to GP7, and the right
stirrup HX711's DT/DOUT to GP8 and SCK/PD_SCK to GP9. Power all four boards
from the Pico's 3.3 V supply and connect their grounds to the Pico's ground;
connect each load cell to its HX711 according to the board and load-cell
documentation. Do not feed 5 V logic into the Pico GPIO pins.

### Rumble motor

GP10 outputs an active-high 22 kHz PWM signal for the KS0448 motor driver's
speed input; the direction input must be fixed separately. Connect the driver
and Pico grounds, and verify the driver's input accepts 3.3 V logic. Never
connect the motor directly to GP10 or feed the driver's 5 V logic into the Pico.
The motor supply must meet both the driver's and motor's ratings. The KS0448
specifies 7–12 V; for a 3–9 V motor, do not exceed the motor's rating. PWM duty
cycle does not reduce the peak supply voltage. Confirm the power supply and
driver are rated for the motor's current, including startup/stall current.

The higher PWM frequency can reduce audible whine but may increase driver
heating; test briefly at low settings and stop if the driver or motor heats
excessively. The L298 datasheet lists 25 kHz as a typical commutation frequency,
not a guaranteed limit; verify operation with your actual shield and load.
Connecting multiple speed inputs to GP10 does not by itself make paralleling
motor outputs safe. Do not parallel outputs unless the shield's circuit and
driver documentation explicitly support the exact wiring and current.

The companion's **Controls** tab saves a 0–100% maximum rumble limit and a
0–500% game rumble gain. Game feedback is multiplied by gain, then capped at
the limit: for example, 200% gain converts a 20% request to 40%, subject to the
cap. The limit defaults to 0% and gain to 100%. Existing settings without a
gain use 100%; limits now cap output rather than scaling every effect, so
weaker effects may become stronger. The 500 ms **Test motor** uses the displayed
limit directly, even before saving it, and does not apply gain. The firmware maps HID PID
sine-effect magnitude to motor intensity; it does not reproduce the waveform
or provide Xbox/XInput emulation. Linux force-feedback playback has been tested;
Steam Input, RDR Online, and Windows forwarding remain unverified.

Continuous game rumble stops after 10 seconds and stays off until the requested
intensity returns to zero. The test and timeout require the firmware loop to
run; they are not hardware protection against a firmware stall. Use a hardware
pull-down on the driver input to keep the motor off during reset or loss of
Pico power.

The optional **Gallop rumble effect** in **Controls** is off by default. When
enabled, it produces pulses while the USB gamepad is configured and the
calibrated Y output is forward of neutral (below 32768). Greater forward
deflection makes the pulses faster and stronger. Each stirrup tap temporarily
boosts the effect; the boost decays over time and scales with forward Y.
A stirrup squeeze longer than 500 ms restores the press-start boost and
pauses its decay until release. Other-stirrup taps can increase it while
the mapped button stays held. Pulses continue normally; braking and the
inactivity timeout still reduce or stop the effect.
At the 45% walking level, an unboosted pulse requests 60% motor PWM; this can
be adjusted with `GALLOP_WALK_PWM_PERCENT` (0–75) in `config.py`. The
rumble limit still caps the output. Pulse strength falls below this level when
braking below walking speed, and the motor may not run at very low strengths.
Braking reduces the effect, and returning Y to neutral stops it.
When Y coasting is enabled, releasing the stirrups lets Y coast toward a
walking level, reducing the effect. Pull both reins to brake to neutral and
stop gallop rumble.
This effect estimates movement from the controller, not the game's actual
horse speed. It is mixed with game feedback by taking the stronger signal,
subject to the same rumble limit; game gain applies only to game feedback.
Set a nonzero rumble limit and save settings to hear it. The game-feedback
10-second timeout still applies to game feedback, but the pulsed gallop can
continue while Y remains forward. Check motor and driver thermal ratings.

Use the companion app's **Calibration** tab to capture neutral, then medium and
maximum force for each rein separately. Save and restart the controller.
Each rein's exponential response maps neutral to zero contribution, medium
force to half travel, and maximum force to full travel. Force beyond the
captured maximum is capped. The medium point determines the curve: if it lies
halfway between neutral and maximum, the response is linear. The curved forces
also affect both-rein Y braking.

The readings are stored in `calibration.json`, preserved across resets and
firmware flashes, and used even if a rein is loaded at startup. They also
determine each sensor's polarity. Older two-point calibrations remain linear
until recalibrated with a maximum reading.

Without saved rein calibration, each HX711's first available channel A,
gain 128 sample after startup establishes its own zero, so leave both load
cells unloaded while powering up or resetting. Steering is centered at 32768 with no
load. The first cell contributes positively and the second negatively; their
contributions are summed and the result is clipped to the HID range of
0..65535. Equal contributions cancel.
The companion's **Controls** tab selects either X (default) or yaw for rein
steering. The selected axis returns to center when released; the other stays
centered. X and yaw have independently configurable deadzones.

For the uncalibrated fallback, set `HX711_FULL_SCALE_COUNTS` and
`HX711_2_FULL_SCALE_COUNTS` in `config.py`
to each cell's count change at the desired full deflection (default 1,000,000).
Reduce a span for greater sensitivity or increase it to avoid early saturation.
If loading a cell does not move steering in its intended direction, set its
`HX711_DIRECTION` or `HX711_2_DIRECTION` to `-1` to reverse its electrical
polarity. Reflash after changing these settings. Saved rein calibration
overrides these span and direction settings. This is a steering input, not a
weight measurement.

Calibrate both stirrups in the companion's **Calibration** tab. Capture neutral
with both released, capture a full press of the left and then the right stirrup,
then record five simultaneous taps, releasing both between taps. The app counts
the taps and automatically saves and restarts after the fifth. Each sensor's
zero and polarity are saved alongside the reins; each full press maps to full
force. Each sensor's tap peaks determine its own button thresholds.
Without saved calibration for a sensor, its first available sample sets zero;
leave it unloaded at startup and tune `HX711_3_FULL_SCALE_COUNTS` and
`HX711_3_DIRECTION` for the left, or `HX711_4_FULL_SCALE_COUNTS` and
`HX711_4_DIRECTION` for the right, as needed. Existing left-only calibration
remains usable; the right sensor uses the fallback until calibrated.

Y starts at 32768 on boot. The scaled stirrup forces are summed, and quick
presses decrease Y over time;
pulling both reins increases it toward neutral (32768), using the weaker rein's
force. Holding both reins cannot move Y past neutral.
With coasting enabled and no stirrup pressure or both-rein braking, Y coasts
at a constant rate from full forward to a 45% walking level over the configured
duration, then stays there. The companion's **Coast (s)** checkbox and duration
set this behavior; defaults are enabled and 20 seconds, with a 1–3600 second
range. Starting below full forward reaches the walking level sooner. When
disabled, Y holds its current value after the controls are released.
If braking has already taken Y below the walking level, coasting does not
raise it. A long squeeze pauses acceleration and coasting; pulling both reins brakes
to neutral. The walking level is adjustable with `Y_WALK_PERCENT` (1–99) in
`config.py` and accounts for the saved Y deadzone.
This is an estimate, not the game's actual horse speed. The opposing forces combine and
Y is limited to 0..65535. The first 5% of calibrated stirrup force is ignored
to suppress drift; both-rein braking uses the same threshold. At full stirrup
force, Y changes at `Y_AXIS_RATE_PER_SECOND` axis units per second (32768 by
default). The companion's **Controls** tab independently scales acceleration
and braking from 1% to 500%; both default to 100% for existing configurations.
For example, 200% braking doubles the rein contribution before it is combined
with stirrup force. Rein force and stirrup force vary the rate, not the absolute
Y position. There is no longer a Y ADC input on GP27.

After calibration, each stirrup's button press threshold is 50% of its average
recorded tap peak, and its release threshold is 25% at sensitivity level 1.
The companion's **Calibration** tab can save sensitivity levels 2–5, scaling
both recorded thresholds to 80%, 60%, 40%, or 20% without recalibrating.
The press threshold stays at least 1, with release below press. Higher
sensitivity can increase noise-triggered taps; Y acceleration is unchanged.
Without calibrated thresholds, these default to 10% and 5% of full-scale
force regardless of sensitivity. Older combined
thresholds are divided by two for each stirrup; recalibrate for individual
sensitivity. Either stirrup crossing its press threshold and returning to its
release threshold within 500 ms generates a selected button tap on release,
even while the other stirrup is held. Releases in the same loop generate one tap.
Holding longer holds the same selected button until release and restores
Y to its value at the start of the press, without undoing braking toward
neutral. The first 500 ms still accelerate normally to preserve quick taps.
While either stirrup is in a long squeeze, all stirrup acceleration and
coasting pause; both-rein braking remains active. Overlapping long squeezes
hold until both are released. The button mapping is latched at press start;
changing it applies to the next squeeze. Pressure already present at startup
must be released before it can trigger a tap or hold.
The different press/release thresholds reduce noise-triggered taps. Default
thresholds, maximum impulse duration, and button timing can be adjusted in
`config.py` and require reflashing; saved thresholds override the defaults.
A sensor timeout cancels an unfinished
impulse or hold; each stirrup must return to its released range before another tap or hold.
An available stirrup continues to operate if the other times out.

Reads do not wait for conversions, so each latest value is reused between
samples. If an HX711 is not ready for one second, its contribution returns
to zero and a diagnostic identifies its DT pin. The last Y position is held
unless the remaining inputs change it. Readings resume with the original zero
on recovery.

## USB gamepad

The composite device provides both interfaces at once:

- **CDC serial** for the companion app, calibration, and the MicroPython REPL.
- **HID gamepad** for native Windows and Linux input drivers. No custom host
  driver or running companion app is required for gameplay.

The gamepad reports `x`, `y`, `yaw`, `rx`, and `ry` as unsigned 16-bit values
(`0..65535`).
The selected X or yaw axis follows the centered, proportional rein difference;
the other remains centered. Y accumulates from stirrup and both-rein input.
Yaw is exposed as the HID Rz axis (an absolute axis that returns to center).
Stirrup impulses generate the button selected in the companion's **Controls**
tab: A, B, X, or Y correspond to HID buttons 1, 2, 3, or 4 respectively.
A is the default for older saved settings. During gameplay, each debounced
BOOTSEL press sends a 100 ms rightward flick on Rx at 50% travel; Ry stays
centered. Holding the button does not repeat the flick.
These generic HID labels do not guarantee Xbox button mappings; check or map
the selected button to gallop/sprint in the game or controller-mapping software.
Each twelve-byte input report contains report ID 1, little-endian X/Y/yaw/Rx/Ry,
then the four button bits and four zero padding bits. Missing or incorrectly typed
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

The companion's **Controls** tab saves the selected rein axis, stirrup tap
button, input enable switches, and independent X/Y/yaw neutral regions to
`calibration.json`. Each deadzone is 0..99% of the travel from center 32768; values
inside it report center, and values outside it are rescaled to the full 16-bit
range. The saved settings apply immediately and persist across resets. Existing
calibration files without a rein-axis setting default to X.
The companion stream retains pre-deadzone values in `raw`; `cal` and HID
reports contain the deadzone-adjusted values. Without saved settings, all
deadzones are 0 and axis behavior is unchanged. The Y deadzone is centered
at 32768; released stirrups allow Y to coast toward the walking level when
coasting is enabled.

The reins and combined stirrups can be disabled independently in **Controls**.
Disabled reins contribute neither steering nor Y braking; a disabled stirrup
contributes neither Y acceleration nor button taps; Y can still coast toward
the walking level if enabled. Disabling the stirrup cancels active and
pending taps; after re-enabling, release it before the next tap. The sensors
continue to be read for calibration and diagnostics, including timeout errors.
Both inputs default to enabled for existing calibration files.

The **Controls** inactivity timeout defaults to 30 seconds even for existing
calibration files; set 0 to disable it or 1–3600 seconds to change it. After
no enabled load cell changes by approximately 1% of its calibrated span for
that duration, the firmware centers all gamepad axes, releases buttons, clears
the accumulated Y and tap state, and stops all motor effects. A steady held
input also times out. The next qualifying sensor movement resumes normal
outputs, including any inputs still held. Disabled inputs, BOOTSEL, and host
rumble do not reset the timer; sensor noise can. Motor tests are rejected while
timed out. The setting persists and applies without restarting. This is not a
hardware watchdog and cannot guarantee shutdown if the firmware or hardware
stops running correctly.

General min/center/max axis calibration is not implemented. The HID sender
expects integer 16-bit axis values and boolean buttons. The companion's raw
X value is already centered and scaled from the HX711 readings.

Holding BOOTSEL while resetting or powering up still enters the board's UF2
bootloader instead of running the controller firmware. BOOTSEL flicks are
intended to restore camera follow, but the game must recognize the generic
HID right-stick axes; direct Red Dead Online support is not verified. The
changed HID descriptor may require reconnecting or remapping the controller.

### Verify on hardware

Flash with `scripts/flash_dev.py`, then unplug/replug or hard-reset the Pico.
Do not use a raw-REPL soft reset to test enumeration: it clears runtime USB and
may skip `boot.py`. The build must include `machine.USBDevice.BUILTIN_CDC`.

- **Windows:** run `joy.cpl`, open the controller's Properties/Test page, and
  load each rein separately and together, then briefly press and release the
  stirrup to check the selected button. Press BOOTSEL to check the Rx flick.
  Device Manager should show a serial
  COM port as well as an HID game controller. Generic HID supports
  DirectInput-compatible games; this is not Xbox/XInput emulation. Games may
  require manual control mapping.
- **Linux:** inspect `lsusb -v` for CDC and HID interfaces, then find the
  controller in `/proc/bus/input/devices`. Use `evtest` on its `/dev/input/event*`
  device, or `jstest` if a `/dev/input/js*` node is available (these tools may
  need installation). Confirm the axes change and quick stirrup taps press the
  selected button and BOOTSEL's Rx flick.
- **Both:** connect the companion app to the serial port and stream Charts
  while checking gamepad input to verify both interfaces work simultaneously.

The VID/PID remains MicroPython's development identity, not an allocated ID
for a distributed product. The descriptors and transfer behavior can be tested
on the host, but Windows/Linux enumeration must also be checked with a real
Pico before claiming platform certification.
