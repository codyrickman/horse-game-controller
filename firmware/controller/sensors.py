"""Sensor acquisition for the horse game controller."""

try:
    from machine import ADC, Pin, disable_irq, enable_irq  # type: ignore[import-not-found]
except ImportError:  # Allows import on desktop Python for linting/tests.
    ADC = Pin = None

import config
import json
import time

FORCE_THRESHOLD = 1638  # Approximately 5% of a calibrated half-axis.


class HX711:
    """Nonblocking channel A, gain 128 load-cell reader."""

    def __init__(self, dt_pin, sck_pin, full_scale_counts, direction, zero=None):
        if full_scale_counts <= 0 or direction not in (-1, 1):
            raise ValueError("HX711 span must be positive and direction must be 1 or -1")
        self._dt_pin = dt_pin
        self._dt = Pin(dt_pin, Pin.IN)
        self._sck = Pin(sck_pin, Pin.OUT, value=0)
        self._full_scale_counts = full_scale_counts
        self._direction = direction
        self._zero = zero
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
        self._value = max(0, delta) * 32768 // self._full_scale_counts
        self._last_ready = time.ticks_ms()
        if self._timed_out:
            print(json.dumps({"event": "sensor_ready", "pin": self._dt_pin}))
            self._timed_out = False
        return self._value


class Sensors:
    """Reads raw sensor values from the controller hardware."""

    def __init__(self, calibration=None):
        self._calibration = calibration
        if ADC is not None:
            reins = calibration.rein_calibration() if calibration is not None else None
            stirrup = calibration.stirrup_calibration() if calibration is not None else None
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
                stirrup,
            )
            self._y_milli = 32767 * 1000  # Inverted output starts at 32768.
            self._last_y_at = time.ticks_ms()
            self._stirrup_armed = False
            self._stirrup_pressed_at = None
            self._tap_active = False
            self._tap_changed_at = None
            self._tap_button = "a"
            self._pending_stirrup_taps = 0
        else:
            self._hx711 = self._hx711_2 = self._hx711_3 = None

    @staticmethod
    def _make_load_cell(dt, sck, span, direction, calibration):
        if calibration is None:
            return HX711(dt, sck, span, direction)
        difference = calibration["medium"] - calibration["zero"]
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

    def _stirrup_button(self, force, now):
        if self._hx711_3.sample is None:
            self._stirrup_armed = False
            self._stirrup_pressed_at = None
            self._tap_active = False
            self._tap_changed_at = None
            self._pending_stirrup_taps = 0
            return False

        if force <= config.STIRRUP_TAP_RELEASE_THRESHOLD:
            if self._stirrup_pressed_at is not None:
                duration = time.ticks_diff(now, self._stirrup_pressed_at)
                if 0 <= duration <= config.STIRRUP_TAP_MAX_MS:
                    self._pending_stirrup_taps += 1
                self._stirrup_pressed_at = None
            self._stirrup_armed = True
        elif force >= config.STIRRUP_TAP_PRESS_THRESHOLD and self._stirrup_armed:
            self._stirrup_pressed_at = now
            self._stirrup_armed = False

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

    def read(self) -> dict:
        """Return a snapshot of raw sensor values."""
        if self._hx711 is None:
            return {
                "x": 0, "y": 0, "yaw": 0,
                "button_a": False, "button_b": False, "button_x": False, "button_y": False,
            }
        right = self._hx711.read()
        left = self._hx711_2.read()
        stirrup = self._hx711_3.read()
        rein_value = max(0, min(65535, 32768 + right - left))
        rein_axis = self._calibration.rein_axis() if self._calibration is not None else "x"
        both_pulled = max(0, min(left, right) - FORCE_THRESHOLD)
        stirrup_force = max(0, min(stirrup, 32768) - FORCE_THRESHOLD)
        stirrup_force = stirrup_force * 32768 // (32768 - FORCE_THRESHOLD)
        force = stirrup_force - min(both_pulled, 32768)
        now = time.ticks_ms()
        elapsed = max(0, time.ticks_diff(now, self._last_y_at))
        self._last_y_at = now
        movement = abs(force) * config.Y_AXIS_RATE_PER_SECOND * elapsed // 32768
        self._y_milli = max(
            0, min(65535 * 1000, self._y_milli + (movement if force >= 0 else -movement))
        )
        tap = self._stirrup_button(stirrup, now)

        return {
            "x": rein_value if rein_axis == "x" else 32768,
            "y": 65535 - self._y_milli // 1000,
            "yaw": rein_value if rein_axis == "yaw" else 32768,
            "button_a": tap and self._tap_button == "a",
            "button_b": tap and self._tap_button == "b",
            "button_x": tap and self._tap_button == "x",
            "button_y": tap and self._tap_button == "y",
        }
