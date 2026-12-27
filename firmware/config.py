"""Firmware configuration constants."""

USB_MANUFACTURER = "Creative Mind Studios"
USB_PRODUCT = "Horse Game Controller V1"

# Main loop tick, in milliseconds.
LOOP_INTERVAL_MS = 10
INACTIVITY_TIMEOUT_SECONDS = 30

# Where calibration data is persisted on the Pico's flash filesystem.
CALIBRATION_FILE = "calibration.json"

# HX711 channel A, gain 128. Adjust each span and direction for its load cell.
PIN_HX711_DT = 2
PIN_HX711_SCK = 3
HX711_FULL_SCALE_COUNTS = 1000000
HX711_DIRECTION = 1
PIN_HX711_2_DT = 4
PIN_HX711_2_SCK = 5
HX711_2_FULL_SCALE_COUNTS = 1000000
HX711_2_DIRECTION = 1
PIN_HX711_3_DT = 6
PIN_HX711_3_SCK = 7
HX711_3_FULL_SCALE_COUNTS = 1000000
HX711_3_DIRECTION = 1
PIN_HX711_4_DT = 8
PIN_HX711_4_SCK = 9
HX711_4_FULL_SCALE_COUNTS = 1000000
HX711_4_DIRECTION = 1
HX711_TIMEOUT_MS = 1000

PIN_RUMBLE = 10
RUMBLE_PWM_HZ = 22000
RUMBLE_TEST_MS = 500

# At full force, Y changes by this many 16-bit axis units per second.
Y_AXIS_RATE_PER_SECOND = 32768
# Released stirrups coast from full forward to walking speed.
Y_COAST_TO_WALK_SECONDS = 20
Y_WALK_PERCENT = 45
# Motor PWM during a walking pulse, before the rumble limit is applied.
GALLOP_WALK_PWM_PERCENT = 60

# Quick releases tap the mapped button; longer squeezes hold it and the starting Y.
STIRRUP_TAP_PRESS_THRESHOLD = 3277
STIRRUP_TAP_RELEASE_THRESHOLD = 1638
STIRRUP_TAP_MAX_MS = 500
STIRRUP_BUTTON_PRESS_MS = 40
STIRRUP_BUTTON_RELEASE_MS = 20
