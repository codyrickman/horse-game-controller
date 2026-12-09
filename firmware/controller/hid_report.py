"""USB HID gamepad reporting.

Boilerplate: implement a USB HID gamepad using machine.USBDevice
(MicroPython >= 1.23) or the usb-device-hid package.
"""


class HidReporter:
    """Sends calibrated controller state to the host as HID reports."""

    def __init__(self):
        # TODO: build HID descriptor and register the USB interface.
        pass

    def send(self, state: dict) -> None:
        """Send one HID report for the given controller state."""
        # TODO: pack `state` into the HID report format and transmit.
        pass
