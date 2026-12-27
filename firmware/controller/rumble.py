"""PWM control for the rumble motor."""

import time

import config

try:
    from machine import PWM, Pin  # type: ignore[import-not-found]
except ImportError:
    PWM = Pin = None


class GallopEffect:
    """Generate motor pulses from forward stick position and recent taps."""

    def __init__(self):
        if not 0 < config.Y_WALK_PERCENT < 100:
            raise ValueError("Y_WALK_PERCENT must be between 1 and 99")
        if not 0 <= config.GALLOP_WALK_PWM_PERCENT <= 75:
            raise ValueError("GALLOP_WALK_PWM_PERCENT must be between 0 and 75")
        self._last_at = None
        self._phase = 0
        self._boost_milli = 0
        self._tap_active = False
        self._squeeze_boost = None
        self._holding = False

    def update(self, y, tap, enabled, holding=False, squeezing=False):
        now = time.ticks_ms()
        elapsed = (max(0, time.ticks_diff(now, self._last_at))
                   if self._last_at is not None else 0)
        self._last_at = now
        forward = max(0, min(32768, 32768 - y))
        if not enabled or not forward:
            self._phase = 0
            self._boost_milli = 0
            self._tap_active = tap
            self._squeeze_boost = None
            self._holding = False
            return 0
        if squeezing and self._squeeze_boost is None:
            self._squeeze_boost = self._boost_milli
        elif not squeezing:
            self._squeeze_boost = None
        if holding:
            if not self._holding and self._squeeze_boost is not None:
                self._boost_milli = max(self._boost_milli, self._squeeze_boost)
        else:
            self._boost_milli = max(0, self._boost_milli - elapsed * 4096)
        self._holding = holding
        if tap and not self._tap_active:
            self._boost_milli = min(16384 * 1000, self._boost_milli + 4096 * 1000)
            if self._squeeze_boost is not None:
                self._squeeze_boost = min(16384 * 1000, self._squeeze_boost + 4096 * 1000)
        self._tap_active = tap
        speed = forward * (49152 + self._boost_milli // 1000) // 65536
        period = 700 - speed * 450 // 32768
        self._phase = (self._phase + elapsed) % period
        if self._phase >= period * 30 // 100:
            return 0
        walk_forward = (32768 * config.Y_WALK_PERCENT + 99) // 100
        walk_duty = 65535 * config.GALLOP_WALK_PWM_PERCENT // 100
        if forward <= walk_forward:
            duty = forward * walk_duty // walk_forward
        else:
            duty = walk_duty + (forward - walk_forward) * (49151 - walk_duty) // (
                32768 - walk_forward
            )
        return min(65535, duty * (49152 + self._boost_milli // 1000) // 49152)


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

    def update(self, game_level=0, limit=0, gain=100, gallop_level=0):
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
            game = 0 if self._game_timed_out else requested
            duty = max(game, min(gallop_level, limit * 65535 // 100))
            self._pwm.duty_u16(duty)

    def stop(self):
        self._pwm.duty_u16(0)
        self._test_started = None
        self._game_started = None
        self._game_timed_out = False
