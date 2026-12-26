"""Calibration storage and application."""

import json
import os
import config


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
    def validate_load_cell(values: object, label: str) -> dict:
        if not isinstance(values, dict):
            raise ValueError("Missing %s calibration" % label)
        zero, medium = values.get("zero"), values.get("medium")
        for value in (zero, medium):
            if type(value) is not int or not -8388608 <= value <= 8388607:
                raise ValueError("%s readings must be signed 24-bit integers" % label)
        if zero == medium:
            raise ValueError("%s medium reading must differ from zero" % label)
        return {"zero": zero, "medium": medium}

    @classmethod
    def validate_reins(cls, data: dict) -> dict:
        if not isinstance(data, dict):
            raise ValueError("Rein calibration must be an object")
        result = {}
        for side in ("left", "right"):
            values = data.get(side)
            result[side] = cls.validate_load_cell(values, "%s rein" % side)
            if "max" in values:
                maximum = values["max"]
                if type(maximum) is not int or not -8388608 <= maximum <= 8388607:
                    raise ValueError("%s rein readings must be signed 24-bit integers" % side)
                zero, medium = result[side]["zero"], result[side]["medium"]
                if (medium - zero) * (maximum - medium) <= 0:
                    raise ValueError("%s rein maximum must be beyond medium force" % side)
                result[side]["max"] = maximum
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

    def stirrup_calibration(self, side="left"):
        if "stirrups" not in self.data:
            return None
        stirrups = self.data["stirrups"]
        if not isinstance(stirrups, dict):
            raise ValueError("Stirrup calibration must be an object")
        if side == "right" and side not in stirrups:
            return None
        return self.validate_load_cell(stirrups.get(side), "%s stirrup" % side)

    def save_stirrup(self, data: object, path: str) -> None:
        left = self.validate_load_cell(data, "left stirrup")
        candidate = dict(self.data)
        existing = candidate.get("stirrups", {})
        if not isinstance(existing, dict):
            raise ValueError("Stirrup calibration must be an object")
        stirrups = dict(existing)
        stirrups["left"] = left
        candidate["stirrups"] = stirrups
        candidate.pop("stirrup_thresholds", None)
        Calibration(candidate).save(path)
        self.data = candidate

    @staticmethod
    def validate_stirrup_thresholds(thresholds):
        def validate_pair(values):
            if not isinstance(values, dict):
                raise ValueError("Stirrup thresholds must be an object")
            press, release = values.get("press"), values.get("release")
            if (type(press) is not int or type(release) is not int
                    or not 0 <= release < press <= 65536):
                raise ValueError("Invalid stirrup thresholds")
            return {"press": press, "release": release}

        if isinstance(thresholds, dict) and set(thresholds) == {"left", "right"}:
            return {side: validate_pair(thresholds[side]) for side in ("left", "right")}
        return validate_pair(thresholds)

    def stirrup_thresholds(self):
        if "stirrup_thresholds" not in self.data:
            return None
        return self.validate_stirrup_thresholds(self.data["stirrup_thresholds"])

    @staticmethod
    def validate_stirrup_sensitivity(value):
        if type(value) is not int or not 1 <= value <= 5:
            raise ValueError("Stirrup sensitivity must be an integer from 1 to 5")
        return value

    def stirrup_sensitivity(self):
        return self.validate_stirrup_sensitivity(self.data.get("stirrup_sensitivity", 1))

    def save_stirrup_sensitivity(self, value, path):
        sensitivity = self.validate_stirrup_sensitivity(value)
        if self.stirrup_thresholds() is None:
            raise ValueError("Calibrate both stirrups before setting tap sensitivity")
        candidate = dict(self.data)
        candidate["stirrup_sensitivity"] = sensitivity
        Calibration(candidate).save(path)
        self.data = candidate

    def save_stirrups(self, data, path):
        if not isinstance(data, dict):
            raise ValueError("Stirrup calibration must be an object")
        stirrups = {
            side: self.validate_load_cell(data.get(side), "%s stirrup" % side)
            for side in ("left", "right")
        }
        candidate = dict(self.data)
        candidate["stirrups"] = stirrups
        candidate["stirrup_thresholds"] = data.get("thresholds")
        updated = Calibration(candidate)
        updated.stirrup_thresholds()
        updated.save(path)
        self.data = candidate

    @staticmethod
    def validate_deadzones(data: dict) -> dict:
        if not isinstance(data, dict):
            raise ValueError("Deadzones must be an object")
        result = {}
        for axis in ("x", "y", "yaw"):
            value = data.get(axis, 0) if axis == "yaw" else data.get(axis)
            if type(value) is not int or not 0 <= value <= 99:
                raise ValueError("%s deadzone must be an integer from 0 to 99" % axis)
            result[axis] = value
        return result

    def deadzones(self) -> dict:
        if "deadzones" not in self.data:
            return {"x": 0, "y": 0, "yaw": 0}
        return self.validate_deadzones(self.data["deadzones"])

    @staticmethod
    def validate_rein_axis(axis: object) -> str:
        if not isinstance(axis, str) or axis not in ("x", "yaw"):
            raise ValueError("Rein axis must be x or yaw")
        return axis

    def rein_axis(self) -> str:
        return self.validate_rein_axis(self.data.get("rein_axis", "x"))

    @staticmethod
    def validate_stirrup_button(button: object) -> str:
        if not isinstance(button, str) or button not in ("a", "b", "x", "y"):
            raise ValueError("Stirrup button must be a, b, x, or y")
        return button

    def stirrup_button(self) -> str:
        return self.validate_stirrup_button(self.data.get("stirrup_button", "a"))

    @staticmethod
    def validate_enabled_inputs(values: object) -> dict:
        if not isinstance(values, dict):
            raise ValueError("Enabled inputs must be an object")
        if set(values) != {"reins", "stirrup"}:
            raise ValueError("Enabled inputs must contain reins and stirrup")
        if any(type(values[name]) is not bool for name in ("reins", "stirrup")):
            raise ValueError("Enabled inputs must be booleans")
        return {"reins": values["reins"], "stirrup": values["stirrup"]}

    def enabled_inputs(self) -> dict:
        return self.validate_enabled_inputs(
            self.data.get("enabled_inputs", {"reins": True, "stirrup": True})
        )

    @staticmethod
    def validate_rumble_limit(percent):
        if type(percent) is not int or not 0 <= percent <= 100:
            raise ValueError("Rumble limit must be an integer from 0 to 100")
        return percent

    def rumble_limit(self):
        return self.validate_rumble_limit(self.data.get("rumble_limit", 0))

    @staticmethod
    def validate_rumble_gain(percent):
        if type(percent) is not int or not 0 <= percent <= 500:
            raise ValueError("Rumble gain must be an integer from 0 to 500")
        return percent

    def rumble_gain(self):
        return self.validate_rumble_gain(self.data.get("rumble_gain", 100))

    @staticmethod
    def validate_gallop_enabled(enabled):
        if type(enabled) is not bool:
            raise ValueError("Gallop effect enabled must be a boolean")
        return enabled

    def gallop_enabled(self):
        return self.validate_gallop_enabled(self.data.get("gallop_enabled", False))

    @staticmethod
    def validate_movement_rates(rates):
        if not isinstance(rates, dict) or set(rates) != {"acceleration", "deceleration"}:
            raise ValueError("Movement rates must contain acceleration and deceleration")
        for name in ("acceleration", "deceleration"):
            if type(rates[name]) is not int or not 1 <= rates[name] <= 500:
                raise ValueError("%s rate must be an integer from 1 to 500" % name.capitalize())
        return {"acceleration": rates["acceleration"], "deceleration": rates["deceleration"]}

    def movement_rates(self):
        return self.validate_movement_rates(
            self.data.get("movement_rates", {"acceleration": 100, "deceleration": 100})
        )

    @staticmethod
    def validate_coasting(values):
        if not isinstance(values, dict) or set(values) != {"enabled", "duration_seconds"}:
            raise ValueError("Coasting must contain enabled and duration_seconds")
        if type(values["enabled"]) is not bool:
            raise ValueError("Coasting enabled must be a boolean")
        seconds = values["duration_seconds"]
        if type(seconds) is not int or not 1 <= seconds <= 3600:
            raise ValueError("Coasting duration must be an integer from 1 to 3600 seconds")
        return {"enabled": values["enabled"], "duration_seconds": seconds}

    def coasting(self):
        return self.validate_coasting(self.data.get("coasting", {
            "enabled": True, "duration_seconds": config.Y_COAST_TO_WALK_SECONDS,
        }))

    @staticmethod
    def validate_inactivity_timeout(seconds):
        if type(seconds) is not int or not 0 <= seconds <= 3600:
            raise ValueError("Inactivity timeout must be an integer from 0 to 3600 seconds")
        return seconds

    def inactivity_timeout(self):
        return self.validate_inactivity_timeout(
            self.data.get("inactivity_timeout", config.INACTIVITY_TIMEOUT_SECONDS)
        )

    def save_deadzones(self, data: dict, path: str) -> None:
        zones = self.validate_deadzones(data)
        if "yaw" not in data:
            zones["yaw"] = self.deadzones()["yaw"]
        candidate = dict(self.data)
        candidate["deadzones"] = zones
        if "rein_axis" in data:
            candidate["rein_axis"] = self.validate_rein_axis(data["rein_axis"])
        if "stirrup_button" in data:
            candidate["stirrup_button"] = self.validate_stirrup_button(data["stirrup_button"])
        if "enabled_inputs" in data:
            candidate["enabled_inputs"] = self.validate_enabled_inputs(data["enabled_inputs"])
        if "rumble_limit" in data:
            candidate["rumble_limit"] = self.validate_rumble_limit(data["rumble_limit"])
        if "rumble_gain" in data:
            candidate["rumble_gain"] = self.validate_rumble_gain(data["rumble_gain"])
        if "gallop_enabled" in data:
            candidate["gallop_enabled"] = self.validate_gallop_enabled(data["gallop_enabled"])
        if "movement_rates" in data:
            candidate["movement_rates"] = self.validate_movement_rates(data["movement_rates"])
        if "coasting" in data:
            candidate["coasting"] = self.validate_coasting(data["coasting"])
        if "inactivity_timeout" in data:
            candidate["inactivity_timeout"] = self.validate_inactivity_timeout(
                data["inactivity_timeout"]
            )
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
