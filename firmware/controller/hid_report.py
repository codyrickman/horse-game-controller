"""Composite USB CDC + HID gamepad using MicroPython's runtime USB API."""

import struct
import time

from controller import force_feedback


REPORT_DESCRIPTOR = bytes((
    0x05, 0x01,              # Generic Desktop
    0x09, 0x05,              # Game Pad
    0xA1, 0x01,              # Application collection
    0x85, 0x01,              # Input report ID
    0x09, 0x30, 0x09, 0x31, 0x09, 0x35, 0x09, 0x33, 0x09, 0x34,  # X, Y, Rz, Rx, Ry
    0x15, 0x00,              # Logical minimum 0
    0x27, 0xFF, 0xFF, 0x00, 0x00,  # Logical maximum 65535
    0x75, 0x10, 0x95, 0x05,  # Five 16-bit axes
    0x81, 0x02,              # Data, variable, absolute
    0x05, 0x09,              # Button
    0x19, 0x01, 0x29, 0x04,  # Buttons 1..4
    0x15, 0x00, 0x25, 0x01,
    0x75, 0x01, 0x95, 0x04,
    0x81, 0x02,
    0x75, 0x04, 0x95, 0x01,  # Four padding bits
    0x81, 0x03,
)) + force_feedback.REPORT_DESCRIPTOR + b"\xc0"
REPORT_SIZE = 12
HID_DESCRIPTOR = struct.pack("<BBHBBBH", 9, 0x21, 0x0111, 0, 1, 0x22, len(REPORT_DESCRIPTOR))
_reporter = None


def pack_report(state: dict) -> bytes:
    """Encode unsigned 16-bit axes and A/B/X/Y boolean buttons."""
    axes = []
    for name in ("x", "y", "yaw", "rx", "ry"):
        value = state[name]
        if not isinstance(value, int) or isinstance(value, bool):
            raise ValueError("HID axis %s must be an integer in 16-bit axis units" % name)
        axes.append(max(0, min(65535, value)))
    buttons = 0
    for bit, name in enumerate(("button_a", "button_b", "button_x", "button_y")):
        value = state[name]
        if not isinstance(value, bool):
            raise ValueError("HID button %s must be boolean" % name)
        buttons |= int(value) << bit
    return struct.pack("<HHHHHB", *axes, buttons)


class HidReporter:
    """Owns runtime descriptors, HID requests, and interrupt-IN transfers."""

    def __init__(self, usb, driver):
        self.usb = usb
        self.interface = driver.itf_max
        self.endpoint = 0x80 | driver.ep_max
        self.device_descriptor = bytes(driver.desc_dev)
        self.config_descriptor = bytearray(driver.desc_cfg)
        self.config_descriptor.extend(bytes((
            9, 4, self.interface, 0, 1, 3, 0, 0, 0,
        )))
        self.config_descriptor.extend(HID_DESCRIPTOR)
        self.config_descriptor.extend(struct.pack(
            "<BBBBHB", 7, 5, self.endpoint, 3, REPORT_SIZE, 10
        ))
        struct.pack_into("<H", self.config_descriptor, 2, len(self.config_descriptor))
        self.config_descriptor[4] += 1
        self.report = b"\x01" + struct.pack("<HHHHHB", 32768, 32768, 32768, 32768, 32768, 0)
        self.feedback = force_feedback.ForceFeedback()
        self._control_data = None
        self._control_error = None
        self.idle_rate = 0
        self._configured = False
        self._inflight = None
        self._last_sent = None
        self._last_sent_at = 0
        self._transfer_error = None

    def open_interface(self, descriptor) -> None:
        if descriptor[1] == 4 and descriptor[2] == self.interface:
            self._configured = True
            self._last_sent = None

    def reset(self) -> None:
        self._configured = False
        self._inflight = None
        self._last_sent = None
        self.idle_rate = 0
        self._control_data = None
        self.feedback.reset()

    def control_transfer(self, stage: int, request):
        request_type, code, value, index, length = struct.unpack("<BBHHH", request)
        if index != self.interface:
            return False
        if request_type == 0x21 and code == 0x0A and (value & 0xFF) in (0, 1) and length == 0:
            if stage == 3:
                self.idle_rate = value >> 8
            return True
        report_type, report_id = value >> 8, value & 0xFF
        if request_type == 0x21 and code == 9:
            expected_type = 3 if report_id == force_feedback.CREATE_EFFECT else 2
            expected_length = force_feedback.REPORT_LENGTHS.get(report_id)
            if report_type != expected_type or length != expected_length:
                return False
            if stage == 1:
                self._control_data = bytearray(length)
                return self._control_data
            if stage == 3:
                data = self._control_data
                self._control_data = None
                if data is None or data[0] != report_id:
                    self._control_error = "Invalid HID force-feedback report"
                    return False
                self.feedback.receive(data)
            return True
        if stage != 1:
            return True
        if request_type == 0x81 and code == 6:
            if value == 0x2200:
                return REPORT_DESCRIPTOR[:length]
            if value == 0x2100:
                return HID_DESCRIPTOR[:length]
        elif request_type == 0xA1:
            if code == 1 and value == 0x0101:
                return self.report[:length]
            if code == 1 and report_type == 3:
                feature = self.feedback.feature(report_id)
                if feature is not None:
                    return feature[:length]
            if code == 2 and value == 0 and length == 1:
                return bytes((self.idle_rate,))
        return False

    def transfer_complete(self, endpoint: int, result: int, length: int) -> bool:
        if endpoint != self.endpoint:
            return False
        # MicroPython passes TinyUSB's result code: zero means success.
        if result == 0 and length == REPORT_SIZE:
            self._last_sent = self._inflight
            self._last_sent_at = time.ticks_ms()
        else:
            # Printing inside a USB callback can deadlock the built-in CDC port.
            self._transfer_error = (result, length)
            self._last_sent = None
        self._inflight = None
        return True

    def send(self, state: dict) -> bool:
        """Queue the latest state when ready; retry busy/unconfigured hosts later."""
        if self._transfer_error is not None:
            print("USB HID transfer failed (result=%s, bytes=%s)" % self._transfer_error)
            self._transfer_error = None
        if self._control_error is not None:
            print(self._control_error)
            self._control_error = None
        self.report = b"\x01" + pack_report(state)
        if not self._configured or self._inflight is not None or not self.usb.active():
            return False
        idle_due = self.idle_rate and time.ticks_diff(
            time.ticks_ms(), self._last_sent_at
        ) >= self.idle_rate * 4
        if self.report == self._last_sent and not idle_due:
            return False
        # Keep the submitted immutable buffer alive until its completion callback.
        self._inflight = self.report
        if not self.usb.submit_xfer(self.endpoint, self._inflight):
            self._inflight = None
            return False
        return True


def configure_usb() -> HidReporter:
    """Called from boot.py, before USB enumeration and main.py."""
    import binascii
    import machine  # type: ignore[import-not-found]
    import config

    global _reporter
    usb = machine.USBDevice()
    usb.active(False)
    usb.builtin_driver = machine.USBDevice.BUILTIN_CDC
    reporter = HidReporter(usb, usb.builtin_driver)
    descriptor = reporter.device_descriptor
    usb.config(
        descriptor,
        reporter.config_descriptor,
        desc_strs={
            descriptor[14]: config.USB_MANUFACTURER,
            descriptor[15]: config.USB_PRODUCT,
            descriptor[16]: binascii.hexlify(machine.unique_id()).decode().upper(),
        },
        open_itf_cb=reporter.open_interface,
        reset_cb=reporter.reset,
        control_xfer_cb=reporter.control_transfer,
        xfer_cb=reporter.transfer_complete,
    )
    _reporter = reporter
    usb.active(True)
    return reporter


def get_reporter() -> HidReporter:
    if _reporter is None:
        raise RuntimeError("USB gamepad is not configured; run boot.py with a hard reset")
    return _reporter
