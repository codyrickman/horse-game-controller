"""USB HID Physical Interface Device reports for one vibration motor."""

import struct
import time


def _collection(usage, report_id, body):
    return bytes((0x09, usage, 0xA1, 0x02, 0x85, report_id)) + body + b"\xc0"


def _field(usage, size, maximum, tag, minimum=0, timed=False):
    limits = (b"\x16\x01\x80\x26\xff\x7f" if minimum < 0 else
              bytes((0x15, minimum, 0x27)) + struct.pack("<I", maximum))
    unit = b"\x55\x0d" if timed else b"\x55\x00"
    return bytes((0x09, usage)) + limits + unit + bytes((0x75, size, 0x95, 1, tag, 2))


def _array(usage, options, tag):
    return (bytes((0x09, usage, 0xA1, 2))
            + b"".join(bytes((0x09, option)) for option in options)
            + bytes((0x15, 1, 0x25, len(options), 0x75, 8, 0x95, 1, tag, 0, 0xC0)))


def _direction():
    return (b"\x09\x57\xa1\x02\x05\x01\x09\x30"
            b"\x15\x00\x27\xff\xff\x00\x00\x75\x10\x95\x01\x91\x02"
            b"\xc0\x05\x0f")


OUTPUT = 0x91
FEATURE = 0xB1
SET_EFFECT, SET_PERIODIC, SET_ENVELOPE = 2, 3, 4
EFFECT_OPERATION, BLOCK_FREE, DEVICE_CONTROL, DEVICE_GAIN = 5, 6, 7, 8
CREATE_EFFECT, BLOCK_LOAD, POOL = 9, 10, 11

REPORT_DESCRIPTOR = b"\x05\x0f" + b"".join((
    _collection(0x21, SET_EFFECT,
                _field(0x22, 8, 16, OUTPUT, minimum=1)
                + _array(0x25, (0x31,), OUTPUT)
                + _field(0x50, 16, 65535, OUTPUT, timed=True)
                + _field(0x52, 8, 255, OUTPUT)
                + _field(0x53, 8, 255, OUTPUT)
                + _field(0x54, 16, 65535, OUTPUT, timed=True)
                + _field(0x56, 8, 1, OUTPUT)
                + _direction()
                + _field(0xA7, 16, 65535, OUTPUT, timed=True)),
    _collection(0x6E, SET_PERIODIC,
                _field(0x22, 8, 16, OUTPUT, minimum=1)
                + _field(0x70, 16, 32767, OUTPUT, minimum=-32767)
                + _field(0x6F, 16, 32767, OUTPUT, minimum=-32767)
                + _field(0x71, 16, 65535, OUTPUT)
                + _field(0x72, 16, 65535, OUTPUT, timed=True)),
    _collection(0x5A, SET_ENVELOPE,
                _field(0x22, 8, 16, OUTPUT, minimum=1)
                + _field(0x5B, 16, 32767, OUTPUT)
                + _field(0x5C, 16, 65535, OUTPUT, timed=True)
                + _field(0x5D, 16, 32767, OUTPUT)
                + _field(0x5E, 16, 65535, OUTPUT, timed=True)),
    _collection(0x77, EFFECT_OPERATION,
                _field(0x22, 8, 16, OUTPUT, minimum=1)
                + _array(0x78, (0x79, 0x7A, 0x7B), OUTPUT)
                + _field(0x7C, 8, 255, OUTPUT)),
    _collection(0x90, BLOCK_FREE, _field(0x22, 8, 16, OUTPUT, minimum=1)),
    _collection(0x95, DEVICE_CONTROL,
                _array(0x96, (0x97, 0x98, 0x99, 0x9A, 0x9B, 0x9C), OUTPUT)),
    _collection(0x7D, DEVICE_GAIN, _field(0x7E, 8, 255, OUTPUT)),
    _collection(0xAB, CREATE_EFFECT, _array(0x25, (0x31,), FEATURE)),
    _collection(0x89, BLOCK_LOAD,
                _field(0x22, 8, 16, FEATURE, minimum=1)
                + _array(0x8B, (0x8C, 0x8D, 0x8E), FEATURE)
                + _field(0xAC, 16, 65535, FEATURE)),
    _collection(0x7F, POOL,
                _field(0x80, 16, 65535, FEATURE)
                + _field(0x83, 8, 16, FEATURE)
                + _field(0xA9, 8, 1, FEATURE)),
)) + b"\x55\x00"

REPORT_LENGTHS = {
    SET_EFFECT: 14, SET_PERIODIC: 10, SET_ENVELOPE: 10,
    EFFECT_OPERATION: 4, BLOCK_FREE: 2, DEVICE_CONTROL: 2, DEVICE_GAIN: 2,
    CREATE_EFFECT: 2,
}


class ForceFeedback:
    """Translate PID sine effects to a single motor intensity."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.effects = {}
        self.enabled = False
        self.paused = False
        self.gain = 255
        self.load_index = 0
        self.load_status = 3

    def feature(self, report_id):
        if report_id == BLOCK_LOAD:
            return struct.pack("<BBBH", BLOCK_LOAD, self.load_index,
                               self.load_status, 16 - len(self.effects))
        if report_id == POOL:
            return struct.pack("<BHBB", POOL, 16, 16, 1)
        return None

    def receive(self, data):
        report_id = data[0]
        if len(data) != REPORT_LENGTHS.get(report_id):
            return
        if report_id == CREATE_EFFECT:
            self.load_index = 0
            self.load_status = 3
            if data[1] == 1:
                for index in range(1, 17):
                    if index not in self.effects:
                        self.effects[index] = {
                            "duration": 0, "gain": 255, "delay": 0,
                            "magnitude": 0, "started": None, "loops": 1,
                            "attack_level": 0, "attack_time": 0,
                            "fade_level": 0, "fade_time": 0,
                        }
                        self.load_index = index
                        self.load_status = 1
                        break
                else:
                    self.load_status = 2
            return
        if report_id == DEVICE_CONTROL:
            command = data[1]
            if command == 1:
                self.enabled = True
            elif command == 2:
                self.enabled = False
            elif command == 3:
                for effect in self.effects.values():
                    effect["started"] = None
            elif command == 4:
                self.reset()
            elif command == 5:
                self.paused = True
            elif command == 6:
                self.paused = False
            return
        if report_id == DEVICE_GAIN:
            self.gain = data[1]
            return
        index = data[1]
        effect = self.effects.get(index)
        if effect is None:
            return
        if report_id == BLOCK_FREE:
            del self.effects[index]
        elif report_id == SET_EFFECT:
            _, _, kind, duration, gain, _, _, _, _, delay = struct.unpack(
                "<BBBHBBHBHH", data
            )
            if kind == 1:
                effect["duration"] = duration
                effect["gain"] = gain
                effect["delay"] = delay
        elif report_id == SET_PERIODIC:
            _, _, magnitude, _, _, _ = struct.unpack("<BBhhHH", data)
            effect["magnitude"] = min(32767, abs(magnitude))
        elif report_id == SET_ENVELOPE:
            _, _, attack, attack_time, fade, fade_time = struct.unpack("<BBHHHH", data)
            effect["attack_level"] = min(32767, attack)
            effect["attack_time"] = attack_time
            effect["fade_level"] = min(32767, fade)
            effect["fade_time"] = fade_time
        elif report_id == EFFECT_OPERATION:
            operation = data[2]
            if operation in (1, 2):
                if operation == 2:
                    for other in self.effects.values():
                        other["started"] = None
                effect["started"] = time.ticks_ms()
                effect["loops"] = data[3] or 1
            elif operation == 3:
                effect["started"] = None

    def intensity(self):
        if not self.enabled or self.paused:
            return 0
        now = time.ticks_ms()
        maximum = 0
        for effect in self.effects.values():
            started = effect["started"]
            if started is None:
                continue
            elapsed = time.ticks_diff(now, started) - effect["delay"]
            if elapsed < 0:
                continue
            duration = effect["duration"]
            if duration != 65535:
                if duration == 0 or elapsed >= duration * effect["loops"]:
                    effect["started"] = None
                    continue
                elapsed %= duration
            magnitude = effect["magnitude"]
            attack = effect["attack_time"]
            fade = effect["fade_time"]
            if attack and elapsed < attack:
                magnitude = effect["attack_level"] + (
                    (magnitude - effect["attack_level"]) * elapsed // attack
                )
            elif fade and duration != 65535 and elapsed > duration - fade:
                remaining = duration - elapsed
                magnitude = effect["fade_level"] + (
                    (magnitude - effect["fade_level"]) * remaining // fade
                )
            level = max(0, magnitude) * effect["gain"] // 255
            maximum = max(maximum, level)
        return maximum * self.gain * 2 // 255
