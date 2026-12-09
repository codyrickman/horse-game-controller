"""Calibration storage and application."""

import json
import os


class Calibration:
    """Holds controller calibration and applies axis deadzones."""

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
        temporary = path + ".tmp"
        with open(temporary, "w") as f:
            json.dump(self.data, f)
        os.rename(temporary, path)

    @staticmethod
    def validate_reins(data: dict) -> dict:
        if not isinstance(data, dict):
            raise ValueError("Rein calibration must be an object")
        result = {}
        for side in ("left", "right"):
            values = data.get(side)
            if not isinstance(values, dict):
                raise ValueError("Missing %s rein calibration" % side)
            zero, medium = values.get("zero"), values.get("medium")
            for value in (zero, medium):
                if type(value) is not int or not -8388608 <= value <= 8388607:
                    raise ValueError("%s rein readings must be signed 24-bit integers" % side)
            if zero == medium:
                raise ValueError("%s rein medium reading must differ from zero" % side)
            result[side] = {"zero": zero, "medium": medium}
        return result

    def rein_calibration(self):
        if "reins" not in self.data:
            return None
        return self.validate_reins(self.data["reins"])

    def save_reins(self, data: dict, path: str) -> None:
        reins = self.validate_reins(data)
        candidate = dict(self.data)
        candidate["reins"] = reins
        updated = Calibration(candidate)
        updated.save(path)
        self.data = candidate

    @staticmethod
    def validate_deadzones(data: dict) -> dict:
        if not isinstance(data, dict):
            raise ValueError("Deadzones must be an object")
        result = {}
        for axis in ("x", "y"):
            value = data.get(axis)
            if type(value) is not int or not 0 <= value <= 99:
                raise ValueError("%s deadzone must be an integer from 0 to 99" % axis)
            result[axis] = value
        return result

    def deadzones(self) -> dict:
        if "deadzones" not in self.data:
            return {"x": 0, "y": 0}
        return self.validate_deadzones(self.data["deadzones"])

    def save_deadzones(self, data: dict, path: str) -> None:
        zones = self.validate_deadzones(data)
        candidate = dict(self.data)
        candidate["deadzones"] = zones
        Calibration(candidate).save(path)
        self.data = candidate

    def apply(self, raw: dict) -> dict:
        """Apply centered deadzones and rescale each remaining axis range."""
        result = dict(raw)
        for axis, percent in self.deadzones().items():
            if percent == 0 or axis not in result:
                continue
            value = result[axis]
            if type(value) is not int:
                raise ValueError("%s axis must be an integer" % axis)
            value = max(0, min(65535, value))
            distance = value - 32768
            extent = 32767 if distance > 0 else 32768
            threshold = extent * percent // 100
            magnitude = abs(distance)
            if magnitude <= threshold:
                result[axis] = 32768
            else:
                mapped = (magnitude - threshold) * extent // (extent - threshold)
                result[axis] = 32768 + (mapped if distance > 0 else -mapped)
        return result
