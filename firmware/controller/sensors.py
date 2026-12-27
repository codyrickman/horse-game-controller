"""Sensor acquisition for the horse game controller."""

try:
    from machine import ADC, Pin, disable_irq, enable_irq  # type: ignore[import-not-found]
except ImportError:  # Allows import on desktop Python for linting/tests.
    ADC = Pin = None

import config
import json
import math
import time

FORCE_THRESHOLD = 1638  # Approximately 5% of a calibrated half-axis.
Y_NEUTRAL_MILLI = 32767 * 1000


class BootselCameraFlick:
    """Send one brief right-stick flick per debounced BOOTSEL press."""

    def __init__(self):
        import rp2  # type: ignore[import-not-found]

        self._read_button = rp2.bootsel_button
        self._sample = False
        self._pressed = False
        self._changed_at = time.ticks_ms()
        self._flick_at = None

    def update(self):
        now = time.ticks_ms()
        sample = bool(self._read_button())
        if sample != self._sample:
            self._sample = sample
            self._changed_at = now
        if sample != self._pressed and time.ticks_diff(now, self._changed_at) >= 20:
            self._pressed = sample
            if sample:
                self._flick_at = now
        if self._flick_at is not None:
            if time.ticks_diff(now, self._flick_at) < 100:
                return 49152
            self._flick_at = None
        return 32768


class ReinCurve:
    """Normalized exponential through zero, medium and maximum force."""

    def __init__(self, medium, maximum):
        if not 0 < medium < maximum:
            raise ValueError("Rein medium force must be between zero and maximum")
        self.medium = medium
        self.maximum = maximum
        midpoint = medium / maximum
        if medium * 2 == maximum:
            self.shape = 0.0
        else:
            low, high = -1.0, 1.0
            while self._response(midpoint, low) < 0.5:
                low *= 2
            while self._response(midpoint, high) > 0.5:
                high *= 2
            for _ in range(48):
                shape = (low + high) / 2
                if self._response(midpoint, shape) > 0.5:
                    low = shape
                else:
                    high = shape
            self.shape = (low + high) / 2

    @staticmethod
    def _response(value, shape):
        if shape == 0:
            return value
        if shape < 0:
            return math.expm1(shape * value) / math.expm1(shape)
        return (math.exp(shape * (value - 1)) * math.expm1(-shape * value)
                / math.expm1(-shape))

    def apply(self, delta):
        if delta <= 0:
            return 0
        if delta >= self.maximum:
            return 32768
        return max(0, min(32768, int(
            self._response(delta / self.maximum, self.shape) * 32768 + 0.5
        )))


class HX711:
    """Nonblocking channel A, gain 128 load-cell reader."""

    def __init__(self, dt_pin, sck_pin, full_scale_counts, direction, zero=None,
                 rein_medium=None):
        if full_scale_counts <= 0 or direction not in (-1, 1):
            raise ValueError("HX711 span must be positive and direction must be 1 or -1")
        self._dt_pin = dt_pin
        self._dt = Pin(dt_pin, Pin.IN)
        self._sck = Pin(sck_pin, Pin.OUT, value=0)
        self._full_scale_counts = full_scale_counts
        self._direction = direction
        self._zero = zero
        self._rein_curve = (ReinCurve(rein_medium, full_scale_counts)
                            if rein_medium is not None else None)
        self.sample = None
        self._value = 0
        self._last_ready = time.ticks_ms()
        self._timed_out = False

    def read(self):
        if self._dt.value():
            if not self._timed_out and time.ticks_diff(
                time.ticks_ms(), self._last_ready
            ) >= config.HX711_TIMEOUT_MS:
                print(json.dumps({
                    "event": "sensor_error", "pin": self._dt_pin,
                    "error": "HX711 on GP%s not ready; check wiring and power" % self._dt_pin,
                }))
                self._timed_out = True
                self._value = 0
                self.sample = None
            return self._value

        # A long SCK high pulse powers down the HX711, so protect the transfer.
        irq_state = disable_irq()
        try:
            sample = 0
            for _ in range(24):
                self._sck.value(1)
                time.sleep_us(1)
                sample = (sample << 1) | self._dt.value()
                self._sck.value(0)
                time.sleep_us(1)
            self._sck.value(1)
            time.sleep_us(1)
            self._sck.value(0)
        finally:
            self._sck.value(0)
            enable_irq(irq_state)

        if sample & 0x800000:
            sample -= 0x1000000
        self.sample = sample
        if self._zero is None:
            self._zero = sample
        delta = (sample - self._zero) * self._direction
        self._value = (self._rein_curve.apply(delta) if self._rein_curve is not None
                       else max(0, delta) * 32768 // self._full_scale_counts)
        self._last_ready = time.ticks_ms()
        if self._timed_out:
            print(json.dumps({"event": "sensor_ready", "pin": self._dt_pin}))
            self._timed_out = False
        return self._value


class Sensors:
    """Reads raw sensor values from the controller hardware."""

    def __init__(self, calibration=None):
        self._calibration = calibration
        self.inactive = False
        self.stirrup_held = False
        self._tap_active = False
        self._stirrup_pressed_at = [None, None]
        self._stirrup_pressed_y = [0, 0]
        self._stirrup_buttons = ["a", "a"]
        self._hold_button = "a"
        self._activity_at = time.ticks_ms()
        self._activity_values = [None, None, None, None]
        if ADC is not None:
            reins = calibration.rein_calibration() if calibration is not None else None
            left_stirrup = (calibration.stirrup_calibration("left")
                            if calibration is not None else None)
            right_stirrup = (calibration.stirrup_calibration("right")
                             if calibration is not None else None)
            def activity_span(values, fallback):
                if values is None:
                    return fallback
                if "max" in values:
                    return abs(values["max"] - values["zero"])
                return abs(values["medium"] - values["zero"]) * 2

            self._activity_spans = (
                activity_span(reins["right"] if reins else None, config.HX711_FULL_SCALE_COUNTS),
                activity_span(reins["left"] if reins else None, config.HX711_2_FULL_SCALE_COUNTS),
                activity_span(left_stirrup, config.HX711_3_FULL_SCALE_COUNTS),
                activity_span(right_stirrup, config.HX711_4_FULL_SCALE_COUNTS),
            )
            self._hx711 = self._make_load_cell(
                config.PIN_HX711_DT, config.PIN_HX711_SCK,
                config.HX711_FULL_SCALE_COUNTS, config.HX711_DIRECTION,
                reins["right"] if reins else None,
            )
            self._hx711_2 = self._make_load_cell(
                config.PIN_HX711_2_DT, config.PIN_HX711_2_SCK,
                config.HX711_2_FULL_SCALE_COUNTS, config.HX711_2_DIRECTION,
                reins["left"] if reins else None,
            )
            self._hx711_3 = self._make_load_cell(
                config.PIN_HX711_3_DT, config.PIN_HX711_3_SCK,
                config.HX711_3_FULL_SCALE_COUNTS, config.HX711_3_DIRECTION,
                left_stirrup,
            )
            self._hx711_4 = self._make_load_cell(
                config.PIN_HX711_4_DT, config.PIN_HX711_4_SCK,
                config.HX711_4_FULL_SCALE_COUNTS, config.HX711_4_DIRECTION,
                right_stirrup,
            )
            self._y_milli = Y_NEUTRAL_MILLI
            self._last_y_at = time.ticks_ms()
            self._coast_remainder = 0
            self._coast_duration_ms = None
            self._stirrup_armed = [False, False]
            self._tap_changed_at = None
            self._tap_button = "a"
            self._pending_stirrup_taps = 0
            self._stirrup_ready = (False, False)
            self._stirrup_capture = None
        else:
            self._hx711 = self._hx711_2 = self._hx711_3 = self._hx711_4 = None

    @staticmethod
    def _make_load_cell(dt, sck, span, direction, calibration):
        if calibration is None:
            return HX711(dt, sck, span, direction)
        difference = calibration["medium"] - calibration["zero"]
        if "max" in calibration:
            return HX711(dt, sck, abs(calibration["max"] - calibration["zero"]),
                         1 if difference > 0 else -1, calibration["zero"], abs(difference))
        return HX711(dt, sck, abs(difference) * 2, 1 if difference > 0 else -1,
                     calibration["zero"])

    def rein_readings(self):
        if self._hx711 is None or self._hx711_2 is None:
            return None
        left, right = self._hx711_2.sample, self._hx711.sample
        if left is None or right is None:
            return None
        return {"left": left, "right": right}

    def stirrup_reading(self):
        if self._hx711_3 is None:
            return None
        return self._hx711_3.sample

    def stirrup_readings(self):
        if self._hx711_3 is None or self._hx711_4 is None:
            return None
        left, right = self._hx711_3.sample, self._hx711_4.sample
        if left is None or right is None:
            return None
        return {"left": left, "right": right}

    def start_stirrup_capture(self, stream_id=None):
        if self.stirrup_readings() is None:
            raise ValueError("Both stirrup sensors must be connected and ready.")
        self._stirrup_capture = {
            "samples": [], "started_at": time.ticks_ms(), "last_at": None, "error": None,
            "stream_id": stream_id,
        }

    def finish_stirrup_capture(self):
        capture = self._stirrup_capture
        self._stirrup_capture = None
        if capture is None:
            raise ValueError("Stirrup recording has not started.")
        if time.ticks_diff(time.ticks_ms(), capture["started_at"]) > 30000:
            raise ValueError("Stirrup recording exceeded 30 seconds; try again.")
        if capture["error"]:
            raise ValueError(capture["error"])
        if not capture["samples"]:
            raise ValueError("No stirrup samples recorded.")
        return capture["samples"]

    def _record_stirrups(self, now):
        capture = self._stirrup_capture
        if capture is None or capture["error"]:
            return
        if time.ticks_diff(now, capture["started_at"]) > 30000:
            capture["error"] = "Stirrup recording exceeded 30 seconds; try again."
        else:
            readings = self.stirrup_readings()
            if readings is None:
                capture["error"] = "Both stirrup sensors must remain connected and ready."
            elif capture["last_at"] is None or time.ticks_diff(now, capture["last_at"]) >= 50:
                if len(capture["samples"]) >= 600:
                    capture["error"] = "Stirrup recording exceeded 30 seconds; try again."
                else:
                    sample = [readings["left"], readings["right"]]
                    capture["samples"].append(sample)
                    capture["last_at"] = now
                    if capture["stream_id"] is not None:
                        print(json.dumps({"event": "stirrup_sample", "id": capture["stream_id"],
                                          "sample": sample}))
        if capture["error"] and capture["stream_id"] is not None:
            print(json.dumps({"event": "stirrup_sample", "id": capture["stream_id"],
                              "error": capture["error"]}))

    def _update_activity(self, enabled, now):
        changed = False
        for index, cell in enumerate((self._hx711, self._hx711_2, self._hx711_3, self._hx711_4)):
            sample = cell.sample
            if not enabled["reins" if index < 2 else "stirrup"]:
                self._activity_values[index] = None
                continue
            if type(sample) is not int:
                continue
            previous = self._activity_values[index]
            threshold = max(1, (self._activity_spans[index] + 99) // 100)
            if previous is None:
                self._activity_values[index] = sample
            elif abs(sample - previous) >= threshold:
                self._activity_values[index] = sample
                changed = True
        timeout = (self._calibration.inactivity_timeout() if self._calibration is not None
                   else config.INACTIVITY_TIMEOUT_SECONDS)
        if changed or not timeout:
            self._activity_at = now
            self.inactive = False
        elif not self.inactive:
            self.inactive = time.ticks_diff(now, self._activity_at) >= timeout * 1000

    def _stirrup_button(self, forces, now, enabled):
        ready = (self._hx711_3.sample is not None, self._hx711_4.sample is not None)
        lost_sensor = any(was and not is_ready
                          for was, is_ready in zip(self._stirrup_ready, ready))
        self._stirrup_ready = ready
        if not enabled or not any(ready) or lost_sensor:
            self._stirrup_armed = [False, False]
            self._stirrup_pressed_at = [None, None]
            self._tap_active = False
            self._tap_changed_at = None
            self._pending_stirrup_taps = 0
            self.stirrup_held = False
            return False

        thresholds = (self._calibration.stirrup_thresholds()
                      if self._calibration is not None else None)
        sensitivity = (self._calibration.stirrup_sensitivity()
                       if self._calibration is not None else 1)
        completed = False
        held = []
        for index, side in enumerate(("left", "right")):
            if not ready[index]:
                self._stirrup_armed[index] = False
                self._stirrup_pressed_at[index] = None
                continue
            if thresholds and "left" in thresholds:
                press = thresholds[side]["press"]
                release = thresholds[side]["release"]
            elif thresholds:
                # Legacy calibration measured the sum of two simultaneous taps.
                press = max(1, thresholds["press"] // 2)
                release = min(press - 1, thresholds["release"] // 2)
            else:
                press = config.STIRRUP_TAP_PRESS_THRESHOLD
                release = config.STIRRUP_TAP_RELEASE_THRESHOLD
            scale = 120 - sensitivity * 20 if thresholds is not None else 100
            press = max(1, press * scale // 100)
            release = min(press - 1, release * scale // 100)
            if forces[index] <= release:
                if self._stirrup_pressed_at[index] is not None:
                    duration = time.ticks_diff(now, self._stirrup_pressed_at[index])
                    if 0 <= duration <= config.STIRRUP_TAP_MAX_MS:
                        completed = True
                    self._stirrup_pressed_at[index] = None
                self._stirrup_armed[index] = True
            elif forces[index] >= press and self._stirrup_armed[index]:
                self._stirrup_pressed_at[index] = now
                self._stirrup_pressed_y[index] = self._y_milli
                self._stirrup_buttons[index] = (
                    self._calibration.stirrup_button() if self._calibration is not None else "a"
                )
                self._stirrup_armed[index] = False
            if (self._stirrup_pressed_at[index] is not None
                    and time.ticks_diff(now, self._stirrup_pressed_at[index])
                    > config.STIRRUP_TAP_MAX_MS):
                held.append(index)
        if held and not self.stirrup_held:
            index = max(held, key=lambda i: time.ticks_diff(now, self._stirrup_pressed_at[i]))
            # Restore the press-start speed without undoing braking toward neutral.
            self._y_milli = min(self._y_milli, self._stirrup_pressed_y[index])
            self._hold_button = self._stirrup_buttons[index]
        self.stirrup_held = bool(held)
        if completed:
            self._pending_stirrup_taps += 1

        if self._tap_active:
            if time.ticks_diff(now, self._tap_changed_at) >= config.STIRRUP_BUTTON_PRESS_MS:
                self._tap_active = False
                self._tap_changed_at = now
        elif self._pending_stirrup_taps and (
            self._tap_changed_at is None or
            time.ticks_diff(now, self._tap_changed_at) >= config.STIRRUP_BUTTON_RELEASE_MS
        ):
            self._pending_stirrup_taps -= 1
            self._tap_button = (self._calibration.stirrup_button()
                                if self._calibration is not None else "a")
            self._tap_active = True
            self._tap_changed_at = now
        return self._tap_active

    @property
    def stirrup_pressed(self):
        return any(value is not None for value in self._stirrup_pressed_at)

    @property
    def stirrup_tap(self):
        return self._tap_active

    def read(self) -> dict:
        """Return a snapshot of raw sensor values."""
        if self._hx711 is None:
            return {
                "x": 0, "y": 0, "yaw": 0, "rx": 32768, "ry": 32768,
                "button_a": False, "button_b": False, "button_x": False, "button_y": False,
            }
        right = self._hx711.read()
        left = self._hx711_2.read()
        stirrup_forces = (self._hx711_3.read(), self._hx711_4.read())
        stirrup = sum(stirrup_forces)
        enabled = (self._calibration.enabled_inputs() if self._calibration is not None
                   else {"reins": True, "stirrup": True})
        now = time.ticks_ms()
        self._record_stirrups(now)
        self._update_activity(enabled, now)
        if self.inactive:
            self._y_milli = Y_NEUTRAL_MILLI
            self._last_y_at = now
            self._coast_remainder = 0
            self._coast_duration_ms = None
            self._stirrup_button(stirrup_forces, now, False)
            return {
                "x": 32768, "y": 32768, "yaw": 32768, "rx": 32768, "ry": 32768,
                "button_a": False, "button_b": False, "button_x": False, "button_y": False,
            }
        if not enabled["reins"]:
            right = left = 0
        if not enabled["stirrup"]:
            stirrup = 0
        tap = self._stirrup_button(stirrup_forces, now, enabled["stirrup"])
        rein_value = max(0, min(65535, 32768 + right - left))
        rein_axis = self._calibration.rein_axis() if self._calibration is not None else "x"
        both_pulled = max(0, min(left, right) - FORCE_THRESHOLD)
        stirrup_force = max(0, min(stirrup, 32768) - FORCE_THRESHOLD)
        stirrup_force = stirrup_force * 32768 // (32768 - FORCE_THRESHOLD)
        if self.stirrup_held:
            stirrup_force = 0
        rates = (self._calibration.movement_rates() if self._calibration is not None
                 else {"acceleration": 100, "deceleration": 100})
        force = (stirrup_force * rates["acceleration"]
                 - min(both_pulled, 32768) * rates["deceleration"])
        elapsed = max(0, time.ticks_diff(now, self._last_y_at))
        self._last_y_at = now
        movement = abs(force) * config.Y_AXIS_RATE_PER_SECOND * elapsed // (32768 * 100)
        minimum = min(self._y_milli, Y_NEUTRAL_MILLI) if force < 0 else 0
        self._y_milli = max(
            minimum, min(65535 * 1000, self._y_milli + (movement if force >= 0 else -movement))
        )
        coasting = (self._calibration.coasting() if self._calibration is not None
                    else {"enabled": True, "duration_seconds": config.Y_COAST_TO_WALK_SECONDS})
        if (coasting["enabled"] and not self.stirrup_held and not stirrup_force
                and force == 0 and self._y_milli > Y_NEUTRAL_MILLI):
            deadzone = (self._calibration.deadzones()["y"]
                        if self._calibration is not None else 0)
            threshold = 32768 * deadzone // 100
            # Convert the desired post-deadzone walking level to raw Y travel.
            walk = threshold + ((32768 - threshold) * config.Y_WALK_PERCENT + 99) // 100
            walk_milli = Y_NEUTRAL_MILLI + walk * 1000
            if self._y_milli > walk_milli:
                duration_ms = coasting["duration_seconds"] * 1000
                if self._coast_duration_ms != duration_ms:
                    self._coast_remainder = 0
                    self._coast_duration_ms = duration_ms
                coast, self._coast_remainder = divmod(
                    (32768 - walk) * 1000 * elapsed + self._coast_remainder,
                    duration_ms,
                )
                self._y_milli = max(walk_milli, self._y_milli - coast)
            else:
                self._coast_remainder = 0
        else:
            self._coast_remainder = 0
        button = self._hold_button if self.stirrup_held else self._tap_button
        pressed = self.stirrup_held or tap

        return {
            "x": rein_value if rein_axis == "x" else 32768,
            "y": 65535 - self._y_milli // 1000,
            "yaw": rein_value if rein_axis == "yaw" else 32768,
            "rx": 32768,
            "ry": 32768,
            "button_a": pressed and button == "a",
            "button_b": pressed and button == "b",
            "button_x": pressed and button == "x",
            "button_y": pressed and button == "y",
        }
