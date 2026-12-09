"""Calibration storage and application.

Boilerplate: maps raw sensor readings to calibrated axis values
using offsets/scales persisted on the device.
"""

import json


class Calibration:
    """Holds per-axis calibration (min/center/max) and applies it."""

    def __init__(self, data: dict | None = None):
        self.data = data or {
            "x": {"min": 0, "center": 32768, "max": 65535},
            "y": {"min": 0, "center": 32768, "max": 65535},
        }

    @classmethod
    def load(cls, path: str) -> "Calibration":
        try:
            with open(path) as f:
                return cls(json.load(f))
        except (OSError, ValueError):
            return cls()

    def save(self, path: str) -> None:
        with open(path, "w") as f:
            json.dump(self.data, f)

    def apply(self, raw: dict) -> dict:
        """Map raw readings to calibrated values. TODO: real scaling."""
        return dict(raw)
