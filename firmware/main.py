"""Horse game controller firmware entry point (MicroPython, RPi Pico 2)."""

import time

from controller.calibration import Calibration
from controller.comms import CompanionLink
from controller.hid_report import get_reporter
from controller.rumble import RumbleMotor
from controller.sensors import Sensors
import config


def main() -> None:
    calibration = Calibration.load(config.CALIBRATION_FILE)
    sensors = Sensors(calibration)
    reporter = get_reporter()
    rumble = RumbleMotor()
    link = CompanionLink(rumble)

    print("horse-game-controller firmware started")

    try:
        while True:
            raw = sensors.read()
            calibrated = calibration.apply(raw)
            reporter.send(calibrated)
            link.poll(raw, calibrated, calibration, sensors)
            game_level = reporter.feedback.intensity() if reporter._configured else 0
            rumble.update(game_level, calibration.rumble_limit(), calibration.rumble_gain())
            time.sleep_ms(config.LOOP_INTERVAL_MS)
    finally:
        rumble.stop()


if __name__ == "__main__":
    main()
