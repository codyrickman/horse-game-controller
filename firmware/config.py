"""Firmware configuration constants."""

USB_MANUFACTURER = "Creative Mind Studios"
USB_PRODUCT = "Horse Game Controller V1"

# Main loop tick, in milliseconds.
LOOP_INTERVAL_MS = 10

# Where calibration data is persisted on the Pico's flash filesystem.
CALIBRATION_FILE = "calibration.json"

# Placeholder pin assignments -- update to match the real wiring.
PIN_ADC_X = 26
PIN_ADC_Y = 27
PIN_BUTTON_A = 2
PIN_BUTTON_B = 3
