"""Serial communication with the controller firmware.

Speaks the newline-delimited JSON protocol defined in
firmware/controller/comms.py.
"""

import json
import threading

import serial
import serial.tools.list_ports


class SerialLink:
    """Thread-safe serial link to the controller."""

    def __init__(self, baudrate: int = 115200) -> None:
        self.baudrate = baudrate
        self._serial: serial.Serial | None = None
        self._lock = threading.Lock()

    @staticmethod
    def list_ports() -> list[str]:
        return [p.device for p in serial.tools.list_ports.comports()]

    @property
    def connected(self) -> bool:
        return self._serial is not None and self._serial.is_open

    def connect(self, port: str) -> bool:
        self.disconnect()
        try:
            self._serial = serial.Serial(port, self.baudrate, timeout=0.1)
            return True
        except (serial.SerialException, ValueError):
            self._serial = None
            return False

    def disconnect(self) -> None:
        with self._lock:
            if self._serial is not None:
                self._serial.close()
                self._serial = None

    def send(self, message: dict) -> None:
        """Send one JSON command to the firmware."""
        with self._lock:
            if self._serial is not None:
                self._serial.write((json.dumps(message) + "\n").encode())

    def read_message(self) -> dict | None:
        """Read one JSON message, or None if nothing complete is pending."""
        with self._lock:
            if self._serial is None:
                return None
            line = self._serial.readline().decode(errors="replace").strip()
        if not line:
            return None
        try:
            return json.loads(line)
        except json.JSONDecodeError:
            return None
