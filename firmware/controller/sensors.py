"""Sensor acquisition for the horse game controller.

Boilerplate: wire up real ADC/GPIO reads here.
"""

try:
    from machine import ADC, Pin  # type: ignore[import-not-found]
except ImportError:  # Allows import on desktop Python for linting/tests.
    ADC = Pin = None

import config


class Sensors:
    """Reads raw sensor values from the controller hardware."""

    def __init__(self):
        if ADC is not None:
            from rp2 import bootsel_button  # type: ignore[import-not-found]

            self._bootsel_button = bootsel_button
            self._adc_x = ADC(config.PIN_ADC_X)
            self._adc_y = ADC(config.PIN_ADC_Y)
            self._button_a = Pin(config.PIN_BUTTON_A, Pin.IN, Pin.PULL_UP)
            self._button_b = Pin(config.PIN_BUTTON_B, Pin.IN, Pin.PULL_UP)
        else:
            self._adc_x = self._adc_y = None
            self._button_a = self._button_b = None
            self._bootsel_button = None

    def read(self) -> dict:
        """Return a snapshot of raw sensor values."""
        if self._adc_x is None:
            return {
                "x": 0, "y": 0, "button_bootsel": False,
                "button_a": False, "button_b": False,
            }
        assert self._bootsel_button is not None
        return {
            "x": self._adc_x.read_u16(),
            "y": self._adc_y.read_u16(),
            "button_bootsel": bool(self._bootsel_button()),
            "button_a": not self._button_a.value(),
            "button_b": not self._button_b.value(),
        }
