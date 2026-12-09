"""Sensor acquisition for the horse game controller."""

try:
    from machine import ADC, Pin, disable_irq, enable_irq  # type: ignore[import-not-found]
except ImportError:  # Allows import on desktop Python for linting/tests.
    ADC = Pin = None

import config
import json
import time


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
        if ADC is not None:
            from rp2 import bootsel_button  # type: ignore[import-not-found]

            self._bootsel_button = bootsel_button
            reins = calibration.rein_calibration() if calibration is not None else None
            self._hx711 = self._make_rein(
                config.PIN_HX711_DT, config.PIN_HX711_SCK,
                config.HX711_FULL_SCALE_COUNTS, config.HX711_DIRECTION,
                reins["right"] if reins else None,
            )
            self._hx711_2 = self._make_rein(
                config.PIN_HX711_2_DT, config.PIN_HX711_2_SCK,
                config.HX711_2_FULL_SCALE_COUNTS, config.HX711_2_DIRECTION,
                reins["left"] if reins else None,
            )
            self._adc_y = ADC(config.PIN_ADC_Y)
        else:
            self._hx711 = self._hx711_2 = self._adc_y = None
            self._bootsel_button = None

    @staticmethod
    def _make_rein(dt, sck, span, direction, calibration):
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

    def read(self) -> dict:
        """Return a snapshot of raw sensor values."""
        if self._hx711 is None:
            return {
                "x": 0, "y": 0, "button_bootsel": False,
                "button_a": False, "button_b": False,
            }
        assert self._bootsel_button is not None
        x = 32768 + self._hx711.read() - self._hx711_2.read()
        return {
            "x": max(0, min(65535, x)),
            "y": self._adc_y.read_u16(),
            "button_bootsel": bool(self._bootsel_button()),
            "button_a": False,
            "button_b": False,
        }
