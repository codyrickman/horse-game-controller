"""Host-side checks for USB identity and safe development deployment."""

import contextlib
import importlib.util
import io
from pathlib import Path
import runpy
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("flash_dev", ROOT / "scripts/flash_dev.py")
assert spec is not None and spec.loader is not None
flash_dev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(flash_dev)


class DevelopmentFirmwareTests(unittest.TestCase):
    def setUp(self):
        self.identity = runpy.run_path(str(ROOT / "firmware/config.py"))
        self.ports = ModuleType("serial.tools.list_ports")
        self.ports.comports = lambda: []
        self.modules = {
            "serial": ModuleType("serial"),
            "serial.tools": ModuleType("serial.tools"),
            "serial.tools.list_ports": self.ports,
        }

    def port(self, name, serial, controller=True):
        return SimpleNamespace(
            device=name,
            serial_number=serial,
            manufacturer=self.identity["USB_MANUFACTURER"] if controller else "Other",
            product=self.identity["USB_PRODUCT"] if controller else "Other",
            vid=0x2E8A,
            pid=0x0005,
        )

    def invoke(self, args, ports, returncode=0):
        self.ports.comports = lambda: ports
        with (
            patch.dict(sys.modules, self.modules),
            patch.object(sys, "argv", ["flash_dev.py", *args]),
            patch.object(flash_dev.importlib.util, "find_spec", return_value=object()),
            patch.object(
                flash_dev.subprocess,
                "run",
                return_value=SimpleNamespace(returncode=returncode),
            ) as deploy,
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            try:
                result = flash_dev.main()
            except SystemExit as error:
                result = error.code
        return result, deploy

    def test_selects_controller_among_unrelated_devices_without_soft_reset(self):
        result, deploy = self.invoke(
            [], [self.port("/dev/ttyACM0", "OTHER", False), self.port("/dev/ttyACM1", "A")]
        )
        self.assertEqual(result, 0)
        self.assertEqual(
            deploy.call_args.args[0],
            [
                sys.executable, "-m", "mpremote", "connect", "/dev/ttyACM1",
                "resume", "cp", "-r", "boot.py", "main.py", "config.py",
                "controller", ":", "+", "reset",
            ],
        )
        self.assertEqual(deploy.call_args.kwargs["cwd"], ROOT / "firmware")

    def test_refuses_missing_or_ambiguous_controller(self):
        for ports in (
            [],
            [self.port("/dev/ttyACM0", "OTHER", False)],
            [self.port("/dev/ttyACM0", "A"), self.port("/dev/ttyACM1", "B")],
        ):
            with self.subTest(ports=ports):
                result, deploy = self.invoke([], ports)
                self.assertEqual(result, 2)
                deploy.assert_not_called()

    def test_serial_selects_one_board_and_rejects_unknown_serial(self):
        ports = [self.port("/dev/ttyACM0", "A"), self.port("/dev/ttyACM1", "B")]
        result, deploy = self.invoke(["--serial", "B"], ports)
        self.assertEqual(result, 0)
        self.assertEqual(deploy.call_args.args[0][4], "/dev/ttyACM1")
        result, deploy = self.invoke(["--serial", "UNKNOWN"], ports)
        self.assertEqual(result, 2)
        deploy.assert_not_called()

    def test_explicit_port_supports_first_deploy_and_propagates_failure(self):
        result, deploy = self.invoke(["--port", "COM3"], [], returncode=1)
        self.assertEqual(result, 1)
        self.assertEqual(deploy.call_args.args[0][4], "COM3")

    def test_list_does_not_deploy(self):
        result, deploy = self.invoke(["--list"], [self.port("/dev/ttyACM0", "A")])
        self.assertEqual(result, 0)
        deploy.assert_not_called()

    def test_missing_mpremote_reports_install_command(self):
        errors = io.StringIO()
        with (
            patch.object(sys, "argv", ["flash_dev.py"]),
            patch.object(flash_dev.importlib.util, "find_spec", return_value=None),
            contextlib.redirect_stderr(errors),
            self.assertRaises(SystemExit) as raised,
        ):
            flash_dev.main()
        self.assertEqual(raised.exception.code, 2)
        self.assertIn("python -m pip install mpremote", errors.getvalue())

    def test_boot_configures_composite_usb_before_main(self):
        hid = ModuleType("controller.hid_report")
        hid.configure_usb = Mock()
        with patch.dict(sys.modules, {
            "controller": ModuleType("controller"),
            "controller.hid_report": hid,
        }):
            runpy.run_path(str(ROOT / "firmware/boot.py"))
        hid.configure_usb.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
