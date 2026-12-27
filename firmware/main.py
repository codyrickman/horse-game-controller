"""Horse game controller firmware entry point (MicroPython, RPi Pico 2)."""

import time

from controller.calibration import Calibration
from controller.comms import CompanionLink
from controller.hid_report import get_reporter
from controller.rumble import GallopEffect, RumbleMotor
from controller.sensors import BootselCameraFlick, Sensors
import config


def main() -> None:
    calibration = Calibration.load(config.CALIBRATION_FILE)
    sensors = Sensors(calibration)
    camera = BootselCameraFlick()
    reporter = get_reporter()
    rumble = RumbleMotor()
    gallop = GallopEffect()
    link = CompanionLink(rumble)

    print("horse-game-controller firmware started")

    try:
        while True:
            raw = sensors.read()
            camera_x = camera.update()
            raw["rx"] = 32768 if sensors.inactive else camera_x
            if sensors.inactive:
                gallop.update(32768, False, False)
                rumble.stop()
            calibrated = calibration.apply(raw)
            reporter.send(calibrated)
            link.poll(raw, calibrated, calibration, sensors)
            if not sensors.inactive:
                game_level = reporter.feedback.intensity() if reporter._configured else 0
                gallop_level = gallop.update(
                    calibrated["y"], sensors.stirrup_tap,
                    reporter._configured and calibration.gallop_enabled(),
                    holding=sensors.stirrup_held, squeezing=sensors.stirrup_pressed,
                )
                rumble.update(game_level, calibration.rumble_limit(), calibration.rumble_gain(),
                              gallop_level)
            time.sleep_ms(config.LOOP_INTERVAL_MS)
    finally:
        rumble.stop()


if __name__ == "__main__":
    main()
