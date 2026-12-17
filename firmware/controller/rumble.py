"""PWM control for the rumble motor."""

import time

import config

try:
    from machine import PWM, Pin  # type: ignore[import-not-found]
except ImportError:
    PWM = Pin = None


class RumbleMotor:
    def __init__(self):
        if PWM is None or Pin is None:
            raise RuntimeError("PWM is not available on this device")
        self._pwm = PWM(Pin(config.PIN_RUMBLE, Pin.OUT, value=0))
        self._pwm.duty_u16(0)
        self._pwm.freq(config.RUMBLE_PWM_HZ)
        self._test_started = None
        self._game_started = None
        self._game_timed_out = False

    def test(self, percent):
        if type(percent) is not int or not 0 <= percent <= 100:
            raise ValueError("Rumble limit must be an integer from 0 to 100")
        self._pwm.duty_u16(percent * 65535 // 100)
        self._test_started = time.ticks_ms()

    def update(self, game_level=0, limit=0, gain=100):
        if (self._test_started is not None
                and time.ticks_diff(time.ticks_ms(), self._test_started) >= config.RUMBLE_TEST_MS):
            self._test_started = None
        requested = min(game_level * gain // 100, limit * 65535 // 100)
        if not requested:
            self._game_started = None
            self._game_timed_out = False
        elif self._game_started is None and not self._game_timed_out:
            self._game_started = time.ticks_ms()
        elif (self._game_started is not None and
              time.ticks_diff(time.ticks_ms(), self._game_started) >= 10000):
            self._game_timed_out = True
        if self._test_started is None:
            duty = 0 if self._game_timed_out else requested
            self._pwm.duty_u16(duty)

    def stop(self):
        self._pwm.duty_u16(0)
        self._test_started = None
        self._game_started = None
        self._game_timed_out = False
