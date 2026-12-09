"""Serial communication with the controller firmware.

Speaks the newline-delimited JSON protocol defined in
firmware/controller/comms.py.
"""

import json
import logging
import os
import sys
import threading

import serial
import serial.tools.list_ports
from serial.tools.list_ports_common import ListPortInfo


USB_MANUFACTURER = "Creative Mind Studios"
USB_PRODUCT = "Horse Game Controller V1"
USB_VID = 0x2E8A
USB_PID = 0x0005
MAX_MESSAGE_BYTES = 65536
LOGGER = logging.getLogger(__name__)


def is_controller(port: ListPortInfo) -> bool:
    manufacturer = (port.manufacturer or "").strip().casefold()
    product = (port.product or "").strip().casefold()
    description = (port.description or "").strip().casefold()
    expected = USB_PRODUCT.casefold()
    product_matches = product == expected or description == expected or (
        description.startswith(expected + " (") and description.endswith(")")
    )
    if not product_matches:
        return False
    if manufacturer == USB_MANUFACTURER.casefold():
        return True
    # Windows may report the driver manufacturer instead of the USB string.
    return sys.platform == "win32" and port.vid == USB_VID and port.pid == USB_PID


class SerialLink:
    """Thread-safe serial link to the controller."""

    def __init__(self, baudrate: int = 115200) -> None:
        self.baudrate = baudrate
        self._serial: serial.Serial | None = None
        self._lock = threading.Lock()
        self._buffer = bytearray()
        self._starting = False
        self.last_error: str | None = None

    @staticmethod
    def list_ports() -> list[str]:
        return sorted(
            p.device for p in serial.tools.list_ports.comports() if is_controller(p)
        )

    @property
    def connected(self) -> bool:
        return self._serial is not None and self._serial.is_open

    def connect(self, port: str) -> bool:
        self.disconnect()
        self.last_error = None
        try:
            self._serial = serial.Serial(
                port, self.baudrate, timeout=0, write_timeout=0.5,
                exclusive=True if os.name == "posix" else None,
            )
            self._serial.reset_input_buffer()
            self._starting = True
            return True
        except (serial.SerialException, OSError, ValueError) as error:
            self.disconnect()
            self.last_error = (
                "Could not open %s: %s. Check permissions and close other serial programs."
                % (port, error)
            )
            LOGGER.exception(self.last_error)
            return False

    def disconnect(self) -> None:
        with self._lock:
            if self._serial is not None:
                self._serial.close()
                self._serial = None
            self._buffer.clear()
            self._starting = False

    def send(self, message: dict) -> bool:
        """Send one JSON command to the firmware."""
        with self._lock:
            if self._serial is None:
                self.last_error = "Not connected to a controller."
                LOGGER.warning(self.last_error)
                return False
            try:
                data = (json.dumps(message) + "\n").encode()
                if self._serial.write(data) != len(data):
                    raise serial.SerialTimeoutException("Incomplete controller command write")
            except (serial.SerialException, OSError) as error:
                self.last_error = str(error)
                LOGGER.exception("Controller command failed")
                return False
        return True

    def read_messages(self) -> list[dict]:
        """Read available complete frames without blocking or losing fragments."""
        with self._lock:
            if self._serial is None:
                return []
            available = min(self._serial.in_waiting, MAX_MESSAGE_BYTES)
            if available:
                self._buffer.extend(self._serial.read(available))
            lines = self._buffer.split(b"\n")
            self._buffer = bytearray(lines.pop())
            if len(self._buffer) > MAX_MESSAGE_BYTES:
                raise ValueError("Controller message exceeds the serial frame limit.")
        messages = []
        for raw in lines:
            if len(raw) > MAX_MESSAGE_BYTES:
                raise ValueError("Controller message exceeds the serial frame limit.")
            line = raw.decode().strip()
            if not line:
                continue
            if line == "horse-game-controller firmware started":
                LOGGER.info(line)
                continue
            try:
                message = json.loads(line)
            except json.JSONDecodeError as error:
                if self._starting:
                    # An already-streaming device may be mid-frame when input is flushed.
                    LOGGER.info("Discarding incomplete initial controller frame: %s", line[:160])
                    self._starting = False
                    continue
                raise ValueError(
                    "Invalid controller JSON; close other serial programs. Device output: " + line[:160]
                ) from error
            self._starting = False
            if not isinstance(message, dict):
                raise ValueError("Expected a JSON object from the controller.")
            messages.append(message)
        return messages
