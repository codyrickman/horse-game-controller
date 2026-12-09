"""Horse game controller firmware entry point (MicroPython, RPi Pico 2)."""

import time

from controller.calibration import Calibration
from controller.comms import CompanionLink
from controller.hid_report import get_reporter
from controller.sensors import Sensors
import config


def main() -> None:
    calibration = Calibration.load(config.CALIBRATION_FILE)
    sensors = Sensors(calibration)
    reporter = get_reporter()
    link = CompanionLink()

    print("horse-game-controller firmware started")

    while True:
        raw = sensors.read()
        calibrated = calibration.apply(raw)
        reporter.send(calibrated)
        link.poll(raw, calibrated, calibration, sensors)
        time.sleep_ms(config.LOOP_INTERVAL_MS)


if __name__ == "__main__":
    main()
