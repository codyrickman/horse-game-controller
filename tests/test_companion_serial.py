"""Serial framing and controller-specific discovery regressions."""

import json
from pathlib import Path
import runpy
import sys
import unittest
from unittest.mock import Mock, patch

import serial
from serial.tools.list_ports_common import ListPortInfo


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "companion/src"))

from companion_app import serial_link


class CompanionSerialTests(unittest.TestCase):
    def setUp(self):
        self.link = serial_link.SerialLink()
        self.transport = Mock()
        self.link._serial = self.transport

    def chunk(self, data):
        self.transport.in_waiting = len(data)
        self.transport.read.return_value = data
        return self.link.read_messages()

    def test_preserves_partial_frames_and_drains_multiple_messages(self):
        self.assertEqual(self.chunk(b'{"raw":{"button_bootsel":'), [])
        self.assertEqual(
            self.chunk(b'true},"cal":{}}\r\n{"ok":true,"calibration":{}}\n'),
            [
                {"raw": {"button_bootsel": True}, "cal": {}},
                {"ok": True, "calibration": {}},
            ],
        )
        frames = [{"raw": {"x": index}, "cal": {}} for index in range(20)]
        self.assertEqual(
            self.chunk(b"".join((json.dumps(frame) + "\n").encode() for frame in frames)),
            frames,
        )

    def test_handles_startup_text_but_surfaces_invalid_protocol_data(self):
        with self.assertLogs("companion_app.serial_link", level="INFO"):
            self.assertEqual(self.chunk(b"horse-game-controller firmware started\r\n"), [])
        for data in (b'{"bad":\n', b'[]\n'):
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.chunk(data)

    def test_resynchronizes_once_if_connection_starts_mid_stream(self):
        with patch("companion_app.serial_link.serial.Serial", return_value=self.transport):
            self.assertTrue(self.link.connect("COM5"))
        with self.assertLogs("companion_app.serial_link", level="INFO"):
            self.assertEqual(
                self.chunk(b'false},"cal":{}}\n{"raw":{"button_bootsel":true},"cal":{}}\n'),
                [{"raw": {"button_bootsel": True}, "cal": {}}],
            )
        with self.assertRaises(ValueError):
            self.chunk(b"corrupt subsequent frame\n")

    def test_limits_incomplete_frames_and_resets_fragments_on_disconnect(self):
        self.assertEqual(self.chunk(b"x" * serial_link.MAX_MESSAGE_BYTES), [])
        with self.assertRaisesRegex(ValueError, "frame limit"):
            self.chunk(b"x")
        self.link.disconnect()
        self.assertEqual(self.link._buffer, bytearray())

    def test_opens_nonblocking_and_reports_open_or_write_failures(self):
        with patch("companion_app.serial_link.serial.Serial", return_value=self.transport) as factory:
            self.assertTrue(self.link.connect("COM5"))
        self.assertEqual(factory.call_args.kwargs["timeout"], 0)
        self.transport.reset_input_buffer.assert_called_once()
        self.transport.write.side_effect = serial.SerialException("Port disconnected")
        with self.assertLogs("companion_app.serial_link", level="ERROR"):
            self.assertFalse(self.link.send({"cmd": "stream", "enable": True}))
        self.assertEqual(self.link.last_error, "Port disconnected")
        with (
            patch("companion_app.serial_link.serial.Serial", side_effect=serial.SerialException("Busy")),
            self.assertLogs("companion_app.serial_link", level="ERROR"),
        ):
            self.assertFalse(self.link.connect("COM5"))
        self.assertIn("Busy", self.link.last_error)
        self.assertFalse(self.link.connected)

    def port(self, name, manufacturer=None, product=None, description=None, vid=None, pid=None):
        port = ListPortInfo(name)
        port.manufacturer = manufacturer
        port.product = product
        port.description = description
        port.vid, port.pid = vid, pid
        return port

    def test_filters_using_firmware_identity_not_shared_vid_pid_alone(self):
        identity = runpy.run_path(str(ROOT / "firmware/config.py"))
        ports = [
            self.port("COM5", identity["USB_MANUFACTURER"], identity["USB_PRODUCT"]),
            self.port("COM2", "  CREATIVE MIND STUDIOS ", "horse game controller v1"),
            self.port("COM3", "MicroPython", "Pico", vid=0x2E8A, pid=5),
            self.port("COM4", "Other", identity["USB_PRODUCT"]),
            self.port("COM6"),
        ]
        with (
            patch("companion_app.serial_link.sys.platform", "linux"),
            patch("companion_app.serial_link.serial.tools.list_ports.comports", return_value=ports),
        ):
            self.assertEqual(self.link.list_ports(), ["COM2", "COM5"])

    def test_windows_driver_metadata_requires_product_name_and_known_vid_pid(self):
        matching = self.port(
            "COM5", "Microsoft", description="Horse Game Controller V1 (COM5)",
            vid=0x2E8A, pid=5,
        )
        unrelated = self.port(
            "COM6", "Microsoft", description="USB Serial Device (COM6)", vid=0x2E8A, pid=5
        )
        wrong_vendor = self.port(
            "COM7", "Other", description="Horse Game Controller V1 (COM7)", vid=1234, pid=5
        )
        with patch("companion_app.serial_link.sys.platform", "win32"):
            self.assertTrue(serial_link.is_controller(matching))
            self.assertFalse(serial_link.is_controller(unrelated))
            self.assertFalse(serial_link.is_controller(wrong_vendor))


if __name__ == "__main__":
    unittest.main()
