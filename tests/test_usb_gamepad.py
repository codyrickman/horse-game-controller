"""Host checks for composite descriptors, HID requests, and report lifetimes."""

import contextlib
import io
import json
from pathlib import Path
import runpy
import struct
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "firmware"))

from controller import calibration, comms, force_feedback, hid_report, rumble, sensors


def builtin_driver(interface=2, endpoint=3):
    descriptor = struct.pack(
        "<BBHBBBBHHHBBBB", 18, 1, 0x0200, 0xEF, 2, 1, 64,
        0x2E8A, 5, 0x0100, 1, 2, 3, 1,
    )
    cdc = bytes((
        8, 11, 0, 2, 2, 2, 1, 0,
        9, 4, 0, 0, 1, 2, 2, 1, 0,
        5, 0x24, 0, 0x10, 1,
        5, 0x24, 1, 0, 1,
        4, 0x24, 2, 2,
        5, 0x24, 6, 0, 1,
        7, 5, 0x81, 3, 8, 0, 16,
        9, 4, 1, 0, 2, 10, 0, 0, 0,
        7, 5, 2, 2, 64, 0, 0,
        7, 5, 0x82, 2, 64, 0, 0,
    ))
    cfg = struct.pack("<BBHBBBBB", 9, 2, 9 + len(cdc), 2, 1, 0, 0x80, 50) + cdc
    return SimpleNamespace(
        desc_dev=descriptor, desc_cfg=cfg, itf_max=interface, ep_max=endpoint,
    )


def descriptors(data):
    offset = 0
    while offset < len(data):
        length = data[offset]
        if length < 2 or offset + length > len(data):
            raise AssertionError("Invalid USB descriptor length")
        yield bytes(data[offset:offset + length])
        offset += length


def state(x=32768, y=32768, a=False, b=False, x_button=False, y_button=False,
          yaw=32768, rx=32768, ry=32768):
    return {
        "x": x, "y": y, "yaw": yaw, "rx": rx, "ry": ry, "button_a": a, "button_b": b,
        "button_x": x_button, "button_y": y_button,
    }


def idle_load_cell():
    cell = Mock()
    cell.read.return_value = 0
    cell.sample = None
    return cell


def idle_pin():
    pin = Mock()
    pin.value.return_value = 1
    return pin


class UsbGamepadTests(unittest.TestCase):
    def setUp(self):
        self.usb = Mock()
        self.usb.active.return_value = True
        self.usb.submit_xfer.return_value = True
        self.driver = builtin_driver()
        self.reporter = hid_report.HidReporter(self.usb, self.driver)
        self.clock = 0
        self.ticks = patch.object(
            hid_report.time, "ticks_ms", lambda: self.clock, create=True
        )
        self.diff = patch.object(
            hid_report.time, "ticks_diff", lambda now, before: now - before, create=True
        )
        self.ticks.start()
        self.diff.start()
        self.addCleanup(self.ticks.stop)
        self.addCleanup(self.diff.stop)

    def open(self):
        self.reporter.open_interface(bytes((9, 4, self.reporter.interface, 0, 1, 3, 0, 0, 0)))

    def request(self, kind, code, value=0, length=0, index=None, stage=1):
        return self.reporter.control_transfer(stage, struct.pack(
            "<BBHHH", kind, code, value,
            self.reporter.interface if index is None else index, length,
        ))

    def test_composite_preserves_cdc_and_allocates_hid_interface_and_endpoint(self):
        for interface, endpoint in ((2, 3), (4, 5)):
            with self.subTest(interface=interface, endpoint=endpoint):
                driver = builtin_driver(interface, endpoint)
                reporter = hid_report.HidReporter(self.usb, driver)
                cfg = reporter.config_descriptor
                self.assertEqual(struct.unpack_from("<H", cfg, 2)[0], len(cfg))
                self.assertEqual(cfg[4], driver.desc_cfg[4] + 1)
                self.assertEqual(cfg[9:len(driver.desc_cfg)], driver.desc_cfg[9:])
                self.assertEqual(reporter.device_descriptor, driver.desc_dev)
                added = list(descriptors(cfg[len(driver.desc_cfg):]))
                self.assertEqual(added[0], bytes((9, 4, interface, 0, 1, 3, 0, 0, 0)))
                self.assertEqual(added[1][1], 0x21)
                self.assertEqual(struct.unpack_from("<H", added[1], 7)[0],
                                 len(hid_report.REPORT_DESCRIPTOR))
                self.assertEqual(added[2][2], 0x80 | endpoint)
                self.assertEqual(added[2][3], 3)
                self.assertEqual(struct.unpack_from("<H", added[2], 4)[0], 12)
                builtin_endpoints = {
                    desc[2] for desc in descriptors(driver.desc_cfg) if desc[1] == 5
                }
                self.assertNotIn(added[2][2], builtin_endpoints)

    def test_report_descriptor_describes_gamepad_and_matches_wire_reports(self):
        data = hid_report.REPORT_DESCRIPTOR
        page = count = size = logical_min = logical_max = 0
        usages = []
        inputs = []
        collection = None
        offset = 0
        while offset < len(data):
            prefix = data[offset]
            length = (0, 1, 2, 4)[prefix & 3]
            value = int.from_bytes(data[offset + 1:offset + 1 + length], "little")
            tag = prefix & 0xFC
            if tag == 0x04:
                page = value
            elif tag == 0x08:
                usages.append(value)
            elif tag == 0x14:
                logical_min = value
            elif tag == 0x24:
                logical_max = value
            elif tag == 0x74:
                size = value
            elif tag == 0x94:
                count = value
            elif tag == 0xA0:
                if collection is None:
                    collection = (page, usages[-1], value)
                usages = []
            elif tag == 0x80:
                inputs.append((page, size, count, logical_min, logical_max, value, usages))
                usages = []
            offset += length + 1
        self.assertEqual(collection, (1, 5, 1))
        self.assertEqual(inputs[0], (1, 16, 5, 0, 65535, 2, [0x30, 0x31, 0x35, 0x33, 0x34]))
        self.assertEqual(inputs[1][:6], (9, 1, 4, 0, 1, 2))
        self.assertEqual(inputs[2][1:3], (4, 1))
        self.assertEqual(inputs[2][5] & 1, 1)
        self.assertEqual(sum(item[1] * item[2] for item in inputs), 88)
        self.assertEqual(len(hid_report.pack_report(state())), 11)

    def test_packs_extremes_and_independent_buttons_with_zero_padding(self):
        self.assertEqual(hid_report.pack_report(state(0, 65535, True, yaw=123)),
                         b"\0\0\xff\xff{\0\x00\x80\x00\x80\x01")
        self.assertEqual(struct.unpack("<HHHHHB", hid_report.pack_report(state(a=False, b=True))),
                         (32768, 32768, 32768, 32768, 32768, 2))
        self.assertEqual(struct.unpack("<HHHHHB", hid_report.pack_report(state(x_button=True))),
                         (32768, 32768, 32768, 32768, 32768, 4))
        self.assertEqual(struct.unpack("<HHHHHB", hid_report.pack_report(state(y_button=True))),
                         (32768, 32768, 32768, 32768, 32768, 8))
        self.assertEqual(struct.unpack("<HHHHHB", hid_report.pack_report(
            state(-20, 70000, True, True, True, True, yaw=70000)
        )), (0, 65535, 65535, 32768, 32768, 15))

    def test_rejects_invalid_report_values_explicitly(self):
        for value in (False, 0.5, float("nan"), "123"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                hid_report.pack_report(state(x=value))
            with self.subTest(yaw=value), self.assertRaises(ValueError):
                hid_report.pack_report(state(yaw=value))
            with self.subTest(rx=value), self.assertRaises(ValueError):
                hid_report.pack_report(state(rx=value))
            with self.subTest(ry=value), self.assertRaises(ValueError):
                hid_report.pack_report(state(ry=value))
        for name in ("button_a", "button_b", "button_x", "button_y"):
            invalid = state()
            invalid[name] = 1
            with self.subTest(button=name), self.assertRaises(ValueError):
                hid_report.pack_report(invalid)
        with self.assertRaises(KeyError):
            hid_report.pack_report({})

    def test_serves_descriptors_current_report_and_idle_requests(self):
        self.assertEqual(self.request(0x81, 6, 0x2200, 7), hid_report.REPORT_DESCRIPTOR[:7])
        self.assertEqual(self.request(0x81, 6, 0x2100, 9), hid_report.HID_DESCRIPTOR)
        self.reporter.send(state(100, 200, True))
        self.assertEqual(self.request(0xA1, 1, 0x0101, 12),
                         b"\x01" + struct.pack("<HHHHHB", 100, 200, 32768, 32768, 32768, 1))
        self.assertTrue(self.request(0x21, 0x0A, 0x0200))
        self.assertEqual(self.reporter.idle_rate, 0)
        self.assertTrue(self.request(0x21, 0x0A, 0x0200, stage=3))
        self.assertEqual(self.request(0xA1, 2, length=1), b"\x02")
        self.assertTrue(self.request(0xA1, 2, length=1, stage=3))

    def test_stalls_requests_for_other_interfaces_and_unsupported_reports(self):
        for args in (
            (0x81, 6, 0x2201, 32),
            (0xA1, 1, 0x0200, 5),
            (0x21, 9, 0x0200, 5),
            (0x21, 0x0A, 0x0202, 0),
            (0xA1, 3, 0, 1),
        ):
            with self.subTest(args=args):
                self.assertFalse(self.request(*args))
        self.assertFalse(self.request(0x81, 6, 0x2200, 32, index=0))

    def test_feature_allocation_is_applied_only_after_successful_ack(self):
        create = force_feedback.CREATE_EFFECT
        value = 0x0300 | create
        request = bytes((create, 1))
        buffer = self.request(0x21, 9, value, len(request))
        buffer[:] = request
        self.assertEqual(self.reporter.feedback.effects, {})
        self.assertTrue(self.request(0x21, 9, value, len(request), stage=2))
        self.assertEqual(self.reporter.feedback.effects, {})
        self.assertTrue(self.request(0x21, 9, value, len(request), stage=3))
        self.assertEqual(self.request(0xA1, 1, 0x030A, 5), b"\x0a\x01\x01\x0f\x00")
        self.assertEqual(self.request(0xA1, 1, 0x030B, 5), b"\x0b\x10\x00\x10\x01")
        self.reporter.reset()
        self.assertEqual(self.reporter.feedback.effects, {})

    def test_rejects_malformed_force_feedback_transfers(self):
        self.assertFalse(self.request(0x21, 9, 0x0309, 1))
        self.assertFalse(self.request(0x21, 9, 0x0209, 2))
        buffer = self.request(0x21, 9, 0x0309, 2)
        buffer[:] = b"\x08\x01"
        self.assertFalse(self.request(0x21, 9, 0x0309, 2, stage=3))
        self.assertEqual(self.reporter.feedback.effects, {})
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.reporter.send(state())
        self.assertIn("Invalid HID force-feedback report", output.getvalue())

    def test_waits_for_configuration_and_retries_unavailable_endpoint(self):
        self.assertFalse(self.reporter.send(state()))
        self.usb.submit_xfer.assert_not_called()
        self.open()
        self.usb.submit_xfer.return_value = False
        self.assertFalse(self.reporter.send(state()))
        self.usb.submit_xfer.return_value = True
        self.assertTrue(self.reporter.send(state()))
        self.assertEqual(self.usb.submit_xfer.call_count, 2)

    def test_busy_transfer_retains_buffer_and_next_send_uses_latest_state(self):
        self.open()
        self.assertTrue(self.reporter.send(state(100, 200)))
        submitted = self.usb.submit_xfer.call_args.args[1]
        self.assertFalse(self.reporter.send(state(300, 400, True)))
        self.assertEqual(submitted, b"\x01" + struct.pack(
            "<HHHHHB", 100, 200, 32768, 32768, 32768, 0
        ))
        self.usb.submit_xfer.assert_called_once()
        self.assertTrue(self.reporter.transfer_complete(self.reporter.endpoint, 0, 12))
        self.assertTrue(self.reporter.send(state(300, 400, True)))
        self.assertEqual(self.usb.submit_xfer.call_args.args[1],
                         b"\x01" + struct.pack("<HHHHHB", 300, 400, 32768, 32768, 32768, 1))

    def test_honors_idle_rate_and_sends_changed_state_without_waiting(self):
        self.open()
        self.reporter.send(state())
        self.reporter.transfer_complete(self.reporter.endpoint, 0, 12)
        self.assertFalse(self.reporter.send(state()))
        self.request(0x21, 0x0A, 0x0200, stage=3)
        self.clock = 7
        self.assertFalse(self.reporter.send(state()))
        self.clock = 8
        self.assertTrue(self.reporter.send(state()))
        self.reporter.transfer_complete(self.reporter.endpoint, 0, 12)
        self.assertTrue(self.reporter.send(state(a=True)))

    def test_reset_clears_pending_transfer_and_reenumeration_resends_state(self):
        self.open()
        self.reporter.send(state())
        self.reporter.reset()
        self.assertFalse(self.reporter.send(state()))
        self.open()
        self.assertTrue(self.reporter.send(state()))

    def test_failed_or_short_transfer_is_logged_outside_callback_and_retried(self):
        for result, length in ((1, 0), (0, 4)):
            with self.subTest(result=result, length=length):
                self.open()
                self.reporter.send(state())
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    self.reporter.transfer_complete(self.reporter.endpoint, result, length)
                    self.assertEqual(output.getvalue(), "")
                    self.assertTrue(self.reporter.send(state()))
                self.assertIn("USB HID transfer failed", output.getvalue())
                self.reporter.reset()

    def test_configuration_retains_identity_cdc_and_the_boot_reporter(self):
        usb_type = Mock(return_value=self.usb)
        usb_type.BUILTIN_CDC = self.driver
        machine = ModuleType("machine")
        machine.USBDevice = usb_type
        machine.unique_id = lambda: b"\x01\xab\xcd\xef"
        config = ModuleType("config")
        config.__dict__.update(runpy.run_path(str(ROOT / "firmware/config.py")))
        with (
            patch.dict(sys.modules, {"machine": machine, "config": config}),
            patch.object(hid_report, "_reporter", None),
        ):
            reporter = hid_report.configure_usb()
            self.assertIs(hid_report.get_reporter(), reporter)
        self.assertIs(self.usb.builtin_driver, self.driver)
        self.assertEqual(self.usb.active.call_args_list, [call(False), call(True)])
        args, kwargs = self.usb.config.call_args
        self.assertEqual(args[0], self.driver.desc_dev)
        self.assertEqual(kwargs["desc_strs"], {
            1: config.USB_MANUFACTURER, 2: config.USB_PRODUCT, 3: "01ABCDEF",
        })
        self.assertEqual(kwargs["open_itf_cb"], reporter.open_interface)
        self.assertEqual(kwargs["reset_cb"], reporter.reset)
        self.assertEqual(kwargs["control_xfer_cb"], reporter.control_transfer)
        self.assertEqual(kwargs["xfer_cb"], reporter.transfer_complete)
        with patch.object(hid_report, "_reporter", None), self.assertRaises(RuntimeError):
            hid_report.get_reporter()

    def test_main_sends_gamepad_report_and_services_companion_on_same_tick(self):
        self.open()
        snapshot = state(100, 200, True)
        sensors = Mock()
        sensors.read.return_value = snapshot
        sensors.inactive = False
        sensors.stirrup_tap = False
        sensors.stirrup_held = True
        sensors.stirrup_pressed = True
        calibration = Mock()
        calibration.apply.return_value = snapshot
        calibration_type = Mock()
        calibration_type.load.return_value = calibration
        calibration.rumble_limit.return_value = 40
        calibration.rumble_gain.return_value = 200
        calibration.gallop_enabled.return_value = True
        link = Mock()
        motor = Mock()
        gallop = Mock()
        camera = Mock()
        camera.update.return_value = 49152
        gallop.update.return_value = 12000
        namespace = runpy.run_path(str(ROOT / "firmware/main.py"))
        with (
            patch.object(hid_report, "_reporter", self.reporter),
            patch.dict(namespace["main"].__globals__, {
                "Sensors": lambda loaded: sensors,
                "BootselCameraFlick": lambda: camera,
                "Calibration": calibration_type,
                "CompanionLink": lambda rumble: link,
                "RumbleMotor": lambda: motor,
                "GallopEffect": lambda: gallop,
                "time": SimpleNamespace(sleep_ms=Mock(side_effect=StopIteration)),
            }),
            contextlib.redirect_stdout(io.StringIO()),
            self.assertRaises(StopIteration),
        ):
            namespace["main"]()
        self.assertEqual(self.usb.submit_xfer.call_args.args[1],
                         b"\x01" + struct.pack("<HHHHHB", 100, 200, 32768, 49152, 32768, 1))
        camera.update.assert_called_once_with()
        link.poll.assert_called_once_with(snapshot, snapshot, calibration, sensors)
        gallop.update.assert_called_once_with(200, False, True, holding=True, squeezing=True)
        motor.update.assert_called_once_with(0, 40, 200, 12000)
        motor.stop.assert_called_once_with()

    def test_bootsel_flick_is_debounced_once_per_press(self):
        rp2 = ModuleType("rp2")
        button = Mock(return_value=0)
        rp2.bootsel_button = button
        with patch.dict(sys.modules, {"rp2": rp2}):
            camera = sensors.BootselCameraFlick()
            self.assertEqual(camera.update(), 32768)
            button.return_value = 1
            self.clock = 1
            self.assertEqual(camera.update(), 32768)
            self.clock = 20
            self.assertEqual(camera.update(), 32768)
            self.clock = 21
            self.assertEqual(camera.update(), 49152)
            self.clock = 120
            self.assertEqual(camera.update(), 49152)
            self.clock = 121
            self.assertEqual(camera.update(), 32768)
            self.clock = 500
            self.assertEqual(camera.update(), 32768)
            button.return_value = 0
            self.clock = 510
            self.assertEqual(camera.update(), 32768)
            self.clock = 530
            self.assertEqual(camera.update(), 32768)
            button.return_value = 1
            self.clock = 540
            self.assertEqual(camera.update(), 32768)
            self.clock = 560
            rx = camera.update()
            self.assertEqual(rx, 49152)
            report = hid_report.pack_report(calibration.Calibration().apply(
                state(yaw=40960, rx=rx)
            ))
            self.assertEqual(struct.unpack("<HHHHHB", report),
                             (32768, 32768, 40960, 49152, 32768, 0))

    def test_inactivity_neutralizes_sensors_and_wakes_on_one_percent_movement(self):
        stored = calibration.Calibration()
        cells = [idle_load_cell() for _ in range(4)]
        for cell in cells:
            cell.sample = 0
        cells[2].read.return_value = 12000
        with patch.object(sensors, "ADC", Mock()), patch.object(
            sensors, "HX711", Mock(side_effect=cells)
        ):
            device = sensors.Sensors(stored)
            device.read()
            self.clock = 29999
            self.assertLess(device.read()["y"], 32768)
            cells[0].sample = 9999
            self.clock = 30000
            self.assertEqual(device.read(), state())
            self.assertTrue(device.inactive)
            self.clock = 31000
            self.assertEqual(device.read(), state())
            cells[0].sample = 10000
            self.assertEqual(device.read()["y"], 32768)
            self.assertFalse(device.inactive)
            self.clock = 31100
            self.assertLess(device.read()["y"], 32768)

    def test_inactivity_timeout_can_be_disabled(self):
        stored = calibration.Calibration({"inactivity_timeout": 0})
        cells = [idle_load_cell() for _ in range(4)]
        for cell in cells:
            cell.sample = 0
        cells[2].read.return_value = 12000
        with patch.object(sensors, "ADC", Mock()), patch.object(
            sensors, "HX711", Mock(side_effect=cells)
        ):
            device = sensors.Sensors(stored)
            device.read()
            self.clock = 100000
            self.assertLess(device.read()["y"], 32768)
            self.assertFalse(device.inactive)

    def test_inactivity_uses_calibrated_span_and_ignores_disabled_sensors(self):
        stored = calibration.Calibration({
            "inactivity_timeout": 1,
            "reins": {
                "right": {"zero": 0, "medium": 1000, "max": 2000},
                "left": {"zero": 0, "medium": 1000, "max": 2000},
            },
            "enabled_inputs": {"reins": True, "stirrup": False},
        })
        cells = [idle_load_cell() for _ in range(4)]
        for cell in cells:
            cell.sample = 0
        with patch.object(sensors, "ADC", Mock()), patch.object(
            sensors, "HX711", Mock(side_effect=cells)
        ):
            device = sensors.Sensors(stored)
            device.read()
            cells[0].sample = 19
            self.clock = 500
            device.read()
            cells[0].sample = 20
            self.clock = 999
            device.read()
            cells[2].sample = 100000
            self.clock = 1998
            device.read()
            self.assertFalse(device.inactive)
            self.clock = 1999
            device.read()
            self.assertTrue(device.inactive)
            cells[0].sample = 0
            device.read()
            self.assertFalse(device.inactive)

    def test_inactivity_stays_latched_across_tick_wrap_and_sensor_reconnect(self):
        stored = calibration.Calibration({"inactivity_timeout": 1})
        cells = [idle_load_cell() for _ in range(4)]
        for cell in cells:
            cell.sample = 0
        with (
            patch.object(sensors, "ADC", Mock()),
            patch.object(sensors, "HX711", Mock(side_effect=cells)),
            patch.object(sensors.time, "ticks_diff",
                         lambda a, b: ((a - b + (1 << 29)) % (1 << 30)) - (1 << 29)),
        ):
            device = sensors.Sensors(stored)
            device.read()
            self.clock = 1000
            device.read()
            self.assertTrue(device.inactive)
            cells[0].sample = None
            self.clock = (1 << 29) + 1000
            device.read()
            self.assertTrue(device.inactive)
            cells[0].sample = 0
            device.read()
            self.assertTrue(device.inactive)
            cells[0].sample = 10000
            device.read()
            self.assertFalse(device.inactive)
            self.clock += 1000
            device.read()
            self.assertTrue(device.inactive)
            stored.data["inactivity_timeout"] = 0
            device.read()
            self.assertFalse(device.inactive)
            self.clock += 100000
            device.read()
            stored.data["inactivity_timeout"] = 1
            device.read()
            self.assertFalse(device.inactive)
            self.clock += 1000
            device.read()
            self.assertTrue(device.inactive)

    def test_main_stops_motor_and_suppresses_camera_when_inactive(self):
        self.open()
        device = Mock(inactive=True)
        device.read.return_value = state()
        stored = Mock()
        stored.apply.side_effect = lambda value: value
        calibration_type = Mock()
        calibration_type.load.return_value = stored
        motor, gallop, link, camera = Mock(), Mock(), Mock(), Mock()
        camera.update.return_value = 49152
        namespace = runpy.run_path(str(ROOT / "firmware/main.py"))
        with (
            patch.object(hid_report, "_reporter", self.reporter),
            patch.dict(namespace["main"].__globals__, {
                "Sensors": lambda loaded: device,
                "BootselCameraFlick": lambda: camera,
                "Calibration": calibration_type,
                "CompanionLink": lambda rumble: link,
                "RumbleMotor": lambda: motor,
                "GallopEffect": lambda: gallop,
                "time": SimpleNamespace(sleep_ms=Mock(side_effect=StopIteration)),
            }),
            contextlib.redirect_stdout(io.StringIO()),
            self.assertRaises(StopIteration),
        ):
            namespace["main"]()
        self.assertEqual(self.usb.submit_xfer.call_args.args[1], b"\x01" + hid_report.pack_report(state()))
        motor.update.assert_not_called()
        self.assertEqual(motor.stop.call_count, 2)
        gallop.update.assert_called_once_with(32768, False, False)

    def test_sensor_reads_each_load_cell(self):
        positive, negative, stirrup = Mock(), Mock(), Mock()
        positive.read.return_value = 1234
        negative.read.return_value = 1000
        stirrup.read.return_value = 0
        stirrup_right = idle_load_cell()
        hx711_type = Mock(side_effect=(positive, negative, stirrup, stirrup_right))
        with (
            patch.object(sensors, "ADC", Mock()),
            patch.object(sensors, "HX711", hx711_type),
        ):
            sensor = sensors.Sensors()
            snapshots = [sensor.read() for _ in range(3)]
        self.assertEqual(hx711_type.call_args_list, [
            call(2, 3, sensors.config.HX711_FULL_SCALE_COUNTS, sensors.config.HX711_DIRECTION),
            call(4, 5, sensors.config.HX711_2_FULL_SCALE_COUNTS, sensors.config.HX711_2_DIRECTION),
            call(6, 7, sensors.config.HX711_3_FULL_SCALE_COUNTS, sensors.config.HX711_3_DIRECTION),
            call(8, 9, sensors.config.HX711_4_FULL_SCALE_COUNTS, sensors.config.HX711_4_DIRECTION),
        ])
        self.assertEqual((positive.read.call_count, negative.read.call_count, stirrup.read.call_count),
                         (3, 3, 3))
        self.assertEqual(stirrup_right.read.call_count, 3)
        self.assertEqual(
            [struct.unpack("<HHHHHB", hid_report.pack_report(sample)) for sample in snapshots],
            [(33002, 32768, 32768, 32768, 32768, 0)] * 3,
        )

    def test_stirrups_sum_for_y_but_taps_use_individual_forces(self):
        rein_right, rein_left, stirrup_left, stirrup_right = (Mock() for _ in range(4))
        for cell in (rein_right, rein_left, stirrup_left, stirrup_right):
            cell.read.return_value = 0
            cell.sample = 0
        with (
            patch.object(sensors, "ADC", Mock()),
            patch.object(sensors, "HX711", Mock(
                side_effect=(rein_right, rein_left, stirrup_left, stirrup_right)
            )),
        ):
            device = sensors.Sensors()
            device.read()
            stirrup_left.read.return_value = stirrup_right.read.return_value = 2000
            self.clock += 1000
            self.assertEqual(device.read()["y"], 30282)
            stirrup_left.read.return_value = 0
            self.clock += 100
            self.assertFalse(device.read()["button_a"])
            stirrup_right.read.return_value = 0
            self.assertFalse(device.read()["button_a"])
            self.clock += 100
            device.read()
            self.clock += 20
            stirrup_right.read.return_value = 5000
            device.read()
            stirrup_right.read.return_value = 0
            self.assertTrue(device.read()["button_a"])

    def test_stirrup_timeout_cancels_tap_but_other_sensor_still_works(self):
        rein_right, rein_left, stirrup_left, stirrup_right = (Mock() for _ in range(4))
        for cell in (rein_right, rein_left, stirrup_left, stirrup_right):
            cell.read.return_value = 0
            cell.sample = 0
        with (
            patch.object(sensors, "ADC", Mock()),
            patch.object(sensors, "HX711", Mock(
                side_effect=(rein_right, rein_left, stirrup_left, stirrup_right)
            )),
        ):
            device = sensors.Sensors()
            device.read()
            stirrup_right.read.return_value = 5000
            device.read()
            stirrup_right.sample = None
            stirrup_right.read.return_value = 0
            self.assertFalse(device.read()["button_a"])
            device.read()
            stirrup_left.read.return_value = 5000
            device.read()
            stirrup_left.read.return_value = 0
            self.assertTrue(device.read()["button_a"])

    def test_disabling_stirrups_ignores_right_stirrup(self):
        stored = calibration.Calibration()
        stored.data["enabled_inputs"] = {"reins": True, "stirrup": False}
        rein_right, rein_left, stirrup_left, stirrup_right = (Mock() for _ in range(4))
        for cell in (rein_right, rein_left, stirrup_left, stirrup_right):
            cell.read.return_value = 0
            cell.sample = 0
        stirrup_right.read.return_value = 32768
        with (
            patch.object(sensors, "ADC", Mock()),
            patch.object(sensors, "HX711", Mock(
                side_effect=(rein_right, rein_left, stirrup_left, stirrup_right)
            )),
        ):
            device = sensors.Sensors(stored)
            self.clock += 1000
            snapshot = device.read()
            self.assertEqual(snapshot["y"], 32768)
            self.assertFalse(snapshot["button_a"])
            self.assertEqual(stirrup_right.read.call_count, 1)

    def test_calibrated_stirrup_thresholds_control_button_detection(self):
        stored = calibration.Calibration({"stirrup_thresholds": {
            "left": {"press": 10000, "release": 5000},
            "right": {"press": 10000, "release": 5000},
        }})
        rein_right, rein_left, stirrup_left, stirrup_right = (Mock() for _ in range(4))
        for cell in (rein_right, rein_left, stirrup_left, stirrup_right):
            cell.read.return_value = 0
            cell.sample = 0
        with (
            patch.object(sensors, "ADC", Mock()),
            patch.object(sensors, "HX711", Mock(
                side_effect=(rein_right, rein_left, stirrup_left, stirrup_right)
            )),
        ):
            device = sensors.Sensors(stored)
            device.read()
            stirrup_left.read.return_value = 6000
            device.read()
            stirrup_left.read.return_value = 0
            self.assertFalse(device.read()["button_a"])
            stirrup_left.read.return_value = 10000
            device.read()
            stirrup_left.read.return_value = 0
            self.assertTrue(device.read()["button_a"])

    def test_sensitivity_scales_each_stirrup_without_changing_calibration(self):
        baseline = {
            "left": {"press": 10000, "release": 5000},
            "right": {"press": 20000, "release": 10000},
        }
        for level in range(1, 6):
            for index, side in enumerate(("left", "right")):
                with self.subTest(level=level, side=side):
                    stored = calibration.Calibration({
                        "stirrup_thresholds": baseline, "stirrup_sensitivity": level,
                    })
                    cells = [idle_load_cell() for _ in range(4)]
                    for cell in cells:
                        cell.sample = 0
                    with patch.object(sensors, "ADC", Mock()), patch.object(
                        sensors, "HX711", Mock(side_effect=cells)
                    ):
                        device = sensors.Sensors(stored)
                        device.read()
                        press = baseline[side]["press"] * (120 - level * 20) // 100
                        cells[index + 2].read.return_value = press - 1
                        device.read()
                        cells[index + 2].read.return_value = 0
                        self.assertFalse(device.read()["button_a"])
                        cells[index + 2].read.return_value = press
                        device.read()
                        release = baseline[side]["release"] * (120 - level * 20) // 100
                        cells[index + 2].read.return_value = release + 1
                        self.assertFalse(device.read()["button_a"])
                        cells[index + 2].read.return_value = release
                        self.assertTrue(device.read()["button_a"])
                    self.assertEqual(stored.stirrup_thresholds(), baseline)

    def test_sensitivity_rounding_and_uncalibrated_fallback(self):
        cases = (
            ({"press": 3, "release": 2}, 5, 1, 0),
            ({"press": 13, "release": 7}, 2, 10, 5),
            (None, 5, sensors.config.STIRRUP_TAP_PRESS_THRESHOLD,
             sensors.config.STIRRUP_TAP_RELEASE_THRESHOLD),
        )
        for thresholds, level, press, release in cases:
            with self.subTest(thresholds=thresholds, level=level):
                data = {"stirrup_sensitivity": level}
                if thresholds is not None:
                    data["stirrup_thresholds"] = {"left": thresholds, "right": thresholds}
                cells = [idle_load_cell() for _ in range(4)]
                for cell in cells:
                    cell.sample = 0
                with patch.object(sensors, "ADC", Mock()), patch.object(
                    sensors, "HX711", Mock(side_effect=cells)
                ):
                    device = sensors.Sensors(calibration.Calibration(data))
                    device._stirrup_button((0, 0), 0, True)
                    self.assertFalse(device._stirrup_button((press - 1, 0), 1, True))
                    self.assertFalse(device._stirrup_button((press, 0), 2, True))
                    self.assertFalse(device._stirrup_button((release + 1, 0), 3, True))
                    self.assertTrue(device._stirrup_button((release, 0), 4, True))

    def test_either_stirrup_taps_while_other_is_held(self):
        stored = calibration.Calibration({
            "stirrup_thresholds": {
                "left": {"press": 3000, "release": 1500},
                "right": {"press": 7000, "release": 3500},
            },
        })
        cells = [idle_load_cell() for _ in range(4)]
        for cell in cells:
            cell.sample = 0
        left, right = cells[2:]
        with patch.object(sensors, "ADC", Mock()), patch.object(
            sensors, "HX711", Mock(side_effect=cells)
        ):
            device = sensors.Sensors(stored)
            device.read()
            left.read.return_value = 20000
            device.read()
            self.clock += 600
            right.read.return_value = 7000
            before = device.read()["y"]
            self.clock += 100
            right.read.return_value = 0
            result = device.read()
            self.assertTrue(result["button_a"])
            self.assertEqual(result["y"], before)
            self.clock += 100
            left.read.return_value = 0
            self.assertFalse(device.read()["button_a"])
            right.read.return_value = 4000
            device.read()
            right.read.return_value = 0
            self.assertFalse(device.read()["button_a"])

    def test_legacy_combined_thresholds_are_usable_for_individual_taps(self):
        stored = calibration.Calibration({
            "stirrup_thresholds": {"press": 10000, "release": 5000},
        })
        cells = [idle_load_cell() for _ in range(4)]
        for cell in cells:
            cell.sample = 0
        with patch.object(sensors, "ADC", Mock()), patch.object(
            sensors, "HX711", Mock(side_effect=cells)
        ):
            device = sensors.Sensors(stored)
            device.read()
            cells[2].read.return_value = 5000
            device.read()
            cells[2].read.return_value = 0
            self.assertTrue(device.read()["button_a"])

    def test_left_tap_works_while_right_stirrup_is_held(self):
        stored = calibration.Calibration({"stirrup_thresholds": {
            "left": {"press": 3000, "release": 1500},
            "right": {"press": 7000, "release": 3500},
        }})
        cells = [idle_load_cell() for _ in range(4)]
        for cell in cells:
            cell.sample = 0
        with patch.object(sensors, "ADC", Mock()), patch.object(
            sensors, "HX711", Mock(side_effect=cells)
        ):
            device = sensors.Sensors(stored)
            device.read()
            cells[3].read.return_value = 20000
            device.read()
            self.clock += 600
            cells[2].read.return_value = 3000
            device.read()
            self.clock += 100
            cells[2].read.return_value = 0
            self.assertTrue(device.read()["button_a"])

    def test_simultaneous_releases_generate_one_button_tap(self):
        cells = [idle_load_cell() for _ in range(4)]
        for cell in cells:
            cell.sample = 0
        with patch.object(sensors, "ADC", Mock()), patch.object(
            sensors, "HX711", Mock(side_effect=cells)
        ):
            device = sensors.Sensors()
            device.read()
            cells[2].read.return_value = cells[3].read.return_value = 5000
            device.read()
            cells[2].read.return_value = cells[3].read.return_value = 0
            self.assertTrue(device.read()["button_a"])
            self.clock += 40
            self.assertFalse(device.read()["button_a"])
            self.clock += 20
            self.assertFalse(device.read()["button_a"])

    def test_stirrup_recording_samples_both_and_fails_on_disconnect(self):
        rein_right, rein_left, stirrup_left, stirrup_right = (Mock() for _ in range(4))
        for cell in (rein_right, rein_left, stirrup_left, stirrup_right):
            cell.read.return_value = 0
            cell.sample = 0
        with (
            patch.object(sensors, "ADC", Mock()),
            patch.object(sensors, "HX711", Mock(
                side_effect=(rein_right, rein_left, stirrup_left, stirrup_right)
            )),
        ):
            device = sensors.Sensors()
            device.start_stirrup_capture()
            stirrup_left.sample, stirrup_right.sample = 100, -200
            device.read()
            self.clock += 50
            stirrup_left.sample, stirrup_right.sample = 300, -400
            device.read()
            self.assertEqual(device.finish_stirrup_capture(), [[100, -200], [300, -400]])
            device.start_stirrup_capture()
            stirrup_right.sample = None
            device.read()
            with self.assertRaisesRegex(ValueError, "connected"):
                device.finish_stirrup_capture()
            stirrup_right.sample = 0
            device.start_stirrup_capture()
            self.clock += 30001
            with self.assertRaisesRegex(ValueError, "30 seconds"):
                device.finish_stirrup_capture()

    def test_live_stirrup_capture_streams_samples_and_sensor_failure_once(self):
        rein_right, rein_left, stirrup_left, stirrup_right = (Mock() for _ in range(4))
        for cell in (rein_right, rein_left, stirrup_left, stirrup_right):
            cell.read.return_value = 0
            cell.sample = 0
        with (
            patch.object(sensors, "ADC", Mock()),
            patch.object(sensors, "HX711", Mock(
                side_effect=(rein_right, rein_left, stirrup_left, stirrup_right)
            )),
            contextlib.redirect_stdout(io.StringIO()) as output,
        ):
            device = sensors.Sensors()
            device.start_stirrup_capture(42)
            stirrup_left.sample, stirrup_right.sample = 100, -200
            device.read()
            self.clock += 50
            stirrup_right.sample = None
            device.read()
            device.read()
        messages = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual(messages[0], {"event": "stirrup_sample", "id": 42,
                                       "sample": [100, -200]})
        self.assertEqual(len(messages), 2)
        self.assertEqual(messages[1]["id"], 42)
        self.assertIn("connected", messages[1]["error"])

    def test_saved_stirrup_calibration_initializes_each_sensor_independently(self):
        stored = calibration.Calibration({
            "stirrups": {
                "left": {"zero": 500, "medium": -500},
                "right": {"zero": -100, "medium": 400},
            },
        })
        hx711 = Mock(side_effect=(idle_load_cell(), idle_load_cell(),
                                  idle_load_cell(), idle_load_cell()))
        with patch.object(sensors, "ADC", Mock()), patch.object(sensors, "HX711", hx711):
            sensors.Sensors(stored)
        self.assertEqual(hx711.call_args_list[2], call(6, 7, 2000, -1, 500))
        self.assertEqual(hx711.call_args_list[3], call(8, 9, 1000, 1, -100))

    def test_load_cells_sum_around_center_and_only_final_axis_is_clipped(self):
        rp2 = ModuleType("rp2")
        rp2.bootsel_button = Mock(return_value=0)
        positive, negative, stirrup = Mock(), Mock(), Mock()
        positive.read.side_effect = (0, 32768, 0, 16384, 65536, 65536, 8192, 0, 0)
        negative.read.side_effect = (0, 0, 32768, 16384, 32768, 65536, 0, 8192, 0)
        stirrup.read.return_value = 0
        with (
            patch.dict(sys.modules, {"rp2": rp2}),
            patch.object(sensors, "ADC", Mock()),
            patch.object(sensors, "HX711", Mock(side_effect=(positive, negative, stirrup, idle_load_cell()))),
        ):
            sensor = sensors.Sensors()
            snapshots = [sensor.read() for _ in range(9)]
        self.assertEqual(
            [struct.unpack("<HHHHHB", hid_report.pack_report(sample)) for sample in snapshots],
            [(32768, 32768, 32768, 32768, 32768, 0),
             (65535, 32768, 32768, 32768, 32768, 0),
             (0, 32768, 32768, 32768, 32768, 0),
             (32768, 32768, 32768, 32768, 32768, 0),
             (65535, 32768, 32768, 32768, 32768, 0),
             (32768, 32768, 32768, 32768, 32768, 0),
             (40960, 32768, 32768, 32768, 32768, 0),
             (24576, 32768, 32768, 32768, 32768, 0),
             (32768, 32768, 32768, 32768, 32768, 0)],
        )

    def test_rein_axis_switch_applies_immediately_and_keeps_y_braking(self):
        rp2 = ModuleType("rp2")
        rp2.bootsel_button = lambda: 0
        right, left, stirrup = Mock(), Mock(), Mock()
        right.read.return_value = 8192
        left.read.return_value = stirrup.read.return_value = 0
        stored = calibration.Calibration()
        link = comms.CompanionLink.__new__(comms.CompanionLink)
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.dict(sys.modules, {"rp2": rp2}),
            patch.object(sensors, "ADC", Mock()),
            patch.object(sensors, "HX711", Mock(side_effect=(right, left, stirrup, idle_load_cell()))),
            patch.object(comms.config, "CALIBRATION_FILE", str(Path(directory) / "calibration.json")),
        ):
            device = sensors.Sensors(stored)
            raw = device.read()
            self.assertEqual((raw["x"], raw["yaw"]), (40960, 32768))
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                link._handle(json.dumps({"cmd": "save_deadzones", "id": 1,
                                        "data": {"x": 0, "y": 0, "yaw": 10,
                                                 "rein_axis": "yaw"}}), stored, device)
            self.assertEqual(json.loads(output.getvalue())["ok"], True)
            self.assertEqual(calibration.Calibration.load(comms.config.CALIBRATION_FILE).rein_axis(),
                             "yaw")
            raw = device.read()
            self.assertEqual((raw["x"], raw["yaw"]), (32768, 40960))
            calibrated = stored.apply(raw)
            self.assertEqual(struct.unpack("<HHHHHB", hid_report.pack_report(calibrated)),
                             (32768, 32768, 38230, 32768, 32768, 0))
            right.read.return_value, left.read.return_value = 0, 8192
            self.assertEqual(device.read()["yaw"], 24576)
            stirrup.read.return_value = 32768
            self.clock += 500
            before_braking = device.read()["y"]
            stirrup.read.return_value = 0
            right.read.return_value = left.read.return_value = 8192
            self.clock += 1000
            raw = device.read()
            self.assertEqual((raw["x"], raw["yaw"]), (32768, 32768))
            self.assertGreater(raw["y"], before_braking)
            self.assertLessEqual(raw["y"], 32768)
            right.read.return_value = left.read.return_value = 0
            self.assertEqual(device.read()["yaw"], 32768)
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                link._handle(json.dumps({"cmd": "save_deadzones", "id": 2,
                                        "data": {"x": 0, "y": 0, "yaw": 10,
                                                 "rein_axis": "x"}}), stored, device)
            self.assertTrue(json.loads(output.getvalue())["ok"])
            right.read.return_value = 8192
            raw = device.read()
            self.assertEqual((raw["x"], raw["yaw"]), (40960, 32768))
            self.assertEqual(calibration.Calibration.load(comms.config.CALIBRATION_FILE).rein_axis(),
                             "x")

    def test_disabled_inputs_do_not_affect_gameplay_but_remain_readable(self):
        stored = calibration.Calibration()
        right, left, stirrup = Mock(), Mock(), Mock()
        right.sample, left.sample, stirrup.sample = 100, 200, 300
        right.read.return_value, left.read.return_value = 12000, 8000
        stirrup.read.return_value = 32768
        with (
            patch.object(sensors, "ADC", Mock()),
            patch.object(sensors, "HX711", Mock(side_effect=(right, left, stirrup, idle_load_cell()))),
        ):
            device = sensors.Sensors(stored)
            stored.data["enabled_inputs"] = {"reins": False, "stirrup": True}
            self.clock += 1000
            snapshot = device.read()
            self.assertEqual((snapshot["x"], snapshot["yaw"]), (32768, 32768))
            self.assertLess(snapshot["y"], 32768)
            stored.data["enabled_inputs"] = {"reins": True, "stirrup": False}
            self.clock += 1000
            snapshot = device.read()
            self.assertEqual(snapshot["x"], 36768)
            self.assertGreater(snapshot["y"], 0)
            self.assertFalse(any(snapshot["button_" + name] for name in "abxy"))
            stored.data["enabled_inputs"] = {"reins": False, "stirrup": False}
            held_y = device.read()["y"]
            self.clock += 1000
            snapshot = device.read()
            self.assertEqual((snapshot["x"], snapshot["yaw"]), (32768, 32768))
            self.assertGreater(snapshot["y"], held_y)
            self.assertEqual(device.rein_readings(), {"left": 200, "right": 100})
            self.assertEqual(device.stirrup_reading(), 300)
            self.assertEqual((right.read.call_count, left.read.call_count, stirrup.read.call_count),
                             (4, 4, 4))

    def test_disabling_stirrup_cancels_taps_and_requires_release_to_rearm(self):
        stored = calibration.Calibration()
        right, left, stirrup = Mock(), Mock(), Mock()
        right.read.return_value = left.read.return_value = stirrup.read.return_value = 0
        stirrup.sample = 0
        with (
            patch.object(sensors, "ADC", Mock()),
            patch.object(sensors, "HX711", Mock(side_effect=(right, left, stirrup, idle_load_cell()))),
        ):
            device = sensors.Sensors(stored)
            device.read()
            stirrup.read.return_value = 5000
            device.read()
            stored.data["enabled_inputs"] = {"reins": True, "stirrup": False}
            self.assertFalse(device.read()["button_a"])
            stored.data["enabled_inputs"]["stirrup"] = True
            self.assertFalse(device.read()["button_a"])
            stirrup.read.return_value = 0
            self.assertFalse(device.read()["button_a"])
            stirrup.read.return_value = 5000
            device.read()
            stirrup.read.return_value = 0
            self.assertTrue(device.read()["button_a"])
            stirrup.read.return_value = 5000
            device.read()
            stirrup.read.return_value = 0
            self.assertTrue(device.read()["button_a"])
            stored.data["enabled_inputs"]["stirrup"] = False
            self.assertFalse(device.read()["button_a"])
            stored.data["enabled_inputs"]["stirrup"] = True
            self.clock += 100
            self.assertFalse(device.read()["button_a"])

    def test_quick_stirrup_release_emits_button_a_but_held_pressure_does_not(self):
        rp2 = ModuleType("rp2")
        rp2.bootsel_button = lambda: 0
        right, left, stirrup = Mock(), Mock(), Mock()
        right.read.return_value = left.read.return_value = 0
        stirrup.sample = 100
        stirrup.read.return_value = 3277
        with (
            patch.dict(sys.modules, {"rp2": rp2}),
            patch.object(sensors, "ADC", Mock()),
            patch.object(sensors, "HX711", Mock(side_effect=(right, left, stirrup, idle_load_cell()))),
        ):
            device = sensors.Sensors()
            self.assertFalse(device.read()["button_a"])
            stirrup.read.return_value = 1638
            self.assertFalse(device.read()["button_a"])  # Loaded at startup does not tap.
            stirrup.read.return_value = 3276
            self.assertFalse(device.read()["button_a"])
            stirrup.read.return_value = 1638
            self.assertFalse(device.read()["button_a"])
            stirrup.read.return_value = 3277
            self.assertFalse(device.read()["button_a"])
            self.clock += 500
            stirrup.read.return_value = 2000  # Between thresholds is not a release.
            self.assertFalse(device.read()["button_a"])
            stirrup.read.return_value = 1638
            snapshot = device.read()
            self.assertTrue(snapshot["button_a"])
            self.assertEqual(hid_report.pack_report(snapshot)[-1] & 1, 1)
            self.clock += 39
            self.assertTrue(device.read()["button_a"])
            self.clock += 1
            self.assertFalse(device.read()["button_a"])
            stirrup.read.return_value = 3277
            device.read()
            self.clock += 501
            stirrup.read.return_value = 0
            self.assertFalse(device.read()["button_a"])

    def test_fast_successive_stirrup_taps_have_separate_hid_presses(self):
        rp2 = ModuleType("rp2")
        rp2.bootsel_button = lambda: 0
        right, left, stirrup = Mock(), Mock(), Mock()
        right.read.return_value = left.read.return_value = stirrup.read.return_value = 0
        stirrup.sample = 0
        with (
            patch.dict(sys.modules, {"rp2": rp2}),
            patch.object(sensors, "ADC", Mock()),
            patch.object(sensors, "HX711", Mock(side_effect=(right, left, stirrup, idle_load_cell()))),
        ):
            device = sensors.Sensors()
            device.read()
            self.clock = 10
            stirrup.read.return_value = 5000
            device.read()
            self.clock = 20
            stirrup.read.return_value = 0
            first = device.read()
            self.clock = 30
            stirrup.read.return_value = 5000
            device.read()
            self.clock = 40
            stirrup.read.return_value = 0
            self.assertTrue(device.read()["button_a"])
            self.clock = 60
            between = device.read()
            self.clock = 80
            second = device.read()
            self.clock = 120
            final = device.read()
        self.open()
        sent = []
        for sample in (first, between, second, final):
            self.assertTrue(self.reporter.send(calibration.Calibration().apply(sample)))
            sent.append(self.usb.submit_xfer.call_args.args[1][-1] & 1)
            self.reporter.transfer_complete(self.reporter.endpoint, 0, hid_report.REPORT_SIZE)
        self.assertEqual(sent, [1, 0, 1, 0])

    def test_selected_stirrup_button_controls_hid_and_is_latched_for_each_tap(self):
        stored = calibration.Calibration()
        for bit, name in enumerate(("a", "b", "x", "y")):
            with self.subTest(button=name):
                stored.data["stirrup_button"] = name
                right, left, stirrup = Mock(), Mock(), Mock()
                right.read.return_value = left.read.return_value = stirrup.read.return_value = 0
                stirrup.sample = 0
                with (
                    patch.object(sensors, "ADC", Mock()),
                    patch.object(sensors, "HX711", Mock(side_effect=(right, left, stirrup, idle_load_cell()))),
                ):
                    device = sensors.Sensors(stored)
                    device.read()
                    self.clock += 100
                    stirrup.read.return_value = 5000
                    device.read()
                    self.clock += 100
                    stirrup.read.return_value = 0
                    pressed = device.read()
                    self.assertEqual(hid_report.pack_report(stored.apply(pressed))[-1], 1 << bit)
                    stored.data["stirrup_button"] = "b" if name == "a" else "a"
                    self.assertEqual(hid_report.pack_report(device.read())[-1], 1 << bit)
                    self.clock += 40
                    self.assertEqual(hid_report.pack_report(device.read())[-1], 0)

    def test_squeeze_holds_selected_button_and_initial_y_until_release(self):
        for bit, name in enumerate(("a", "b", "x", "y")):
            with self.subTest(button=name):
                stored = calibration.Calibration({
                    "stirrup_button": name, "inactivity_timeout": 0,
                })
                cells = [idle_load_cell() for _ in range(4)]
                for cell in cells:
                    cell.sample = 0
                with patch.object(sensors, "ADC", Mock()), patch.object(
                    sensors, "HX711", Mock(side_effect=cells)
                ):
                    device = sensors.Sensors(stored)
                    device.read()
                    device._y_milli = 50000 * 1000
                    initial_y = device.read()["y"]
                    squeeze, tap = cells[2 + bit % 2], cells[3 - bit % 2]
                    squeeze.read.return_value = 10000
                    device.read()
                    self.clock += 500
                    self.assertFalse(device.read()["button_" + name])
                    self.clock += 1
                    held = device.read()
                    self.assertEqual(held["y"], initial_y)
                    self.assertEqual(hid_report.pack_report(held)[-1], 1 << bit)
                    stored.data["stirrup_button"] = "b" if name == "a" else "a"
                    squeeze.read.return_value = 2000
                    self.clock += 1000
                    self.assertEqual(device.read(), held)
                    tap.read.return_value = 5000
                    device.read()
                    self.clock += 100
                    tap.read.return_value = 0
                    self.assertEqual(device.read(), held)
                    self.assertTrue(device.stirrup_tap)
                    self.clock += 40
                    self.assertEqual(device.read(), held)
                    self.assertFalse(device.stirrup_tap)
                    squeeze.read.return_value = 0
                    self.clock += 1000
                    released = device.read()
                    self.assertEqual(hid_report.pack_report(released)[-1], 0)
                    self.assertGreater(released["y"], initial_y)

    def test_squeeze_allows_braking_and_cancels_on_disable_timeout_or_disconnect(self):
        for cancel in ("disable", "timeout", "disconnect"):
            with self.subTest(cancel=cancel):
                stored = calibration.Calibration({"inactivity_timeout": 1})
                cells = [idle_load_cell() for _ in range(4)]
                for cell in cells:
                    cell.sample = 0
                with patch.object(sensors, "ADC", Mock()), patch.object(
                    sensors, "HX711", Mock(side_effect=cells)
                ):
                    device = sensors.Sensors(stored)
                    device.read()
                    device._y_milli = 50000 * 1000
                    cells[2].read.return_value = 10000
                    device.read()
                    self.clock += 501
                    held = device.read()
                    self.assertTrue(held["button_a"])
                    cells[0].read.return_value = cells[1].read.return_value = 10000
                    self.clock += 100
                    self.assertGreater(device.read()["y"], held["y"])
                    if cancel == "disable":
                        stored.data["enabled_inputs"] = {"reins": True, "stirrup": False}
                    elif cancel == "timeout":
                        self.clock += 1000
                    else:
                        cells[2].sample = None
                        cells[2].read.return_value = 0
                    self.assertFalse(device.read()["button_a"])
                    self.assertFalse(device.stirrup_held)

    def test_overlapping_squeezes_hold_until_both_are_released(self):
        cells = [idle_load_cell() for _ in range(4)]
        for cell in cells:
            cell.sample = 0
        with patch.object(sensors, "ADC", Mock()), patch.object(
            sensors, "HX711", Mock(side_effect=cells)
        ):
            device = sensors.Sensors(calibration.Calibration({"inactivity_timeout": 0}))
            device.read()
            device._y_milli = 50000 * 1000
            cells[2].read.return_value = 5000
            device.read()
            self.clock += 501
            held = device.read()
            cells[3].read.return_value = 5000
            device.read()
            self.clock += 501
            self.assertEqual(device.read(), held)
            cells[2].read.return_value = 0
            self.assertEqual(device.read(), held)
            self.clock += 1000
            self.assertEqual(device.read(), held)
            cells[3].read.return_value = 0
            self.assertFalse(device.read()["button_a"])
            self.clock += 1000
            self.assertGreater(device.read()["y"], held["y"])

    def test_stirrup_disconnect_does_not_generate_tap_or_rearm_while_loaded(self):
        rp2 = ModuleType("rp2")
        rp2.bootsel_button = lambda: 0
        right, left, stirrup = Mock(), Mock(), Mock()
        right.read.return_value = left.read.return_value = stirrup.read.return_value = 0
        stirrup.sample = 0
        with (
            patch.dict(sys.modules, {"rp2": rp2}),
            patch.object(sensors, "ADC", Mock()),
            patch.object(sensors, "HX711", Mock(side_effect=(right, left, stirrup, idle_load_cell()))),
        ):
            device = sensors.Sensors()
            device.read()
            stirrup.read.return_value = 5000
            device.read()
            self.clock += 100
            stirrup.sample = None
            stirrup.read.return_value = 0
            self.assertFalse(device.read()["button_a"])
            stirrup.sample = 100
            stirrup.read.return_value = 5000
            self.assertFalse(device.read()["button_a"])
            stirrup.read.return_value = 0
            self.assertFalse(device.read()["button_a"])

    def test_y_coasts_to_walk_in_twenty_seconds_then_reins_stop_it(self):
        stored = calibration.Calibration({"inactivity_timeout": 0})
        right, left, stirrup = Mock(), Mock(), Mock()
        right.read.return_value = left.read.return_value = 0
        stirrup.read.return_value = 32768
        with (
            patch.object(sensors, "ADC", Mock()),
            patch.object(sensors, "HX711", Mock(
                side_effect=(right, left, stirrup, idle_load_cell())
            )),
        ):
            device = sensors.Sensors(stored)
            self.clock += 1000
            full_y = device.read()["y"]
            self.assertEqual(full_y, 0)
            full_rumble = rumble.GallopEffect().update(full_y, False, True)
            stirrup.read.return_value = 0
            for _ in range(10000):
                self.clock += 1
                halfway = device.read()["y"]
            self.assertEqual(halfway, 9011)
            half_rumble = rumble.GallopEffect().update(halfway, False, True)
            self.assertGreater(full_rumble, half_rumble)
            self.assertGreater(half_rumble, 0)
            for _ in range(10000):
                self.clock += 1
                walking = device.read()["y"]
            self.assertEqual(walking, 18022)
            self.assertGreater(rumble.GallopEffect().update(walking, False, True), 0)
            self.clock += 10000
            self.assertEqual(device.read()["y"], 18022)
            right.read.return_value = left.read.return_value = 18022
            self.clock += 250
            self.assertEqual(device.read()["y"], 22118)
            right.read.return_value = left.read.return_value = 0
            self.clock += 1000
            self.assertEqual(device.read()["y"], 22118)
            right.read.return_value = left.read.return_value = 18022
            self.clock += 1000
            self.assertEqual(device.read()["y"], 32768)
            right.read.return_value = left.read.return_value = 0
            self.clock += 1000
            self.assertEqual(device.read()["y"], 32768)

    def test_coasting_walk_level_accounts_for_y_deadzone(self):
        stored = calibration.Calibration({"deadzones": {"x": 0, "y": 50, "yaw": 0}})
        right, left, stirrup = Mock(), Mock(), Mock()
        right.read.return_value = left.read.return_value = 0
        stirrup.read.return_value = 32768
        with (
            patch.object(sensors, "ADC", Mock()),
            patch.object(sensors, "HX711", Mock(
                side_effect=(right, left, stirrup, idle_load_cell())
            )),
        ):
            device = sensors.Sensors(stored)
            self.clock += 1000
            device.read()
            stirrup.read.return_value = 0
            self.clock += 20000
            walking = stored.apply(device.read())["y"]
            self.assertEqual(walking, 18022)
            self.assertGreater(rumble.GallopEffect().update(walking, False, True), 0)

    def test_coasting_enable_and_duration_apply_immediately(self):
        stored = calibration.Calibration({
            "coasting": {"enabled": False, "duration_seconds": 10},
            "inactivity_timeout": 0,
        })
        right, left, stirrup = Mock(), Mock(), Mock()
        right.read.return_value = left.read.return_value = 0
        stirrup.read.return_value = 32768
        with (
            patch.object(sensors, "ADC", Mock()),
            patch.object(sensors, "HX711", Mock(
                side_effect=(right, left, stirrup, idle_load_cell())
            )),
        ):
            device = sensors.Sensors(stored)
            self.clock += 1000
            self.assertEqual(device.read()["y"], 0)
            stirrup.read.return_value = 0
            self.clock += 20000
            self.assertEqual(device.read()["y"], 0)
            stored.data["coasting"]["enabled"] = True
            self.clock += 5000
            self.assertEqual(device.read()["y"], 9011)
            self.clock += 5000
            self.assertEqual(device.read()["y"], 18022)

    def test_held_stirrup_accelerates_without_coasting(self):
        right, left, stirrup = Mock(), Mock(), Mock()
        right.read.return_value = left.read.return_value = 0
        stirrup.read.return_value = 32768
        with (
            patch.object(sensors, "ADC", Mock()),
            patch.object(sensors, "HX711", Mock(
                side_effect=(right, left, stirrup, idle_load_cell())
            )),
        ):
            device = sensors.Sensors()
            self.clock += 500
            self.assertEqual(device.read()["y"], 16384)
            self.clock += 500
            self.assertEqual(device.read()["y"], 0)
            self.clock += 1000
            self.assertEqual(device.read()["y"], 0)

    def test_stirrup_and_reins_change_y_over_time_and_coast_on_release(self):
        rp2 = ModuleType("rp2")
        rp2.bootsel_button = lambda: 0
        right, left, stirrup = Mock(), Mock(), Mock()
        right.read.return_value = left.read.return_value = stirrup.read.return_value = 0
        with (
            patch.dict(sys.modules, {"rp2": rp2}),
            patch.object(sensors, "ADC", Mock()),
            patch.object(sensors, "HX711", Mock(side_effect=(right, left, stirrup, idle_load_cell()))),
            patch.object(sensors.config, "Y_AXIS_RATE_PER_SECOND", 32768),
        ):
            device = sensors.Sensors()
            self.assertEqual(device.read()["y"], 32768)
            stirrup.read.return_value = 1638
            self.clock += 1000
            self.assertEqual(device.read()["y"], 32768)
            stirrup.read.return_value = 32768
            self.clock += 500
            self.assertEqual(device.read()["y"], 16384)
            self.clock += 500
            self.assertEqual(device.read()["y"], 0)
            stirrup.read.return_value = 0
            self.clock += 1000
            self.assertEqual(device.read()["y"], 902)
            right.read.return_value = left.read.return_value = 18022
            self.clock += 1000
            self.assertEqual(device.read()["y"], 17286)
            left.read.return_value = 0
            self.clock += 1000
            self.assertEqual(device.read()["y"], 18022)
            left.read.return_value = 18022
            self.clock += 5000
            self.assertEqual(device.read()["y"], 32768)
            self.clock += 5000
            self.assertEqual(device.read()["y"], 32768)
        self.assertEqual(right.read.call_count, 9)
        self.assertEqual(left.read.call_count, 9)
        self.assertEqual(stirrup.read.call_count, 9)

    def test_accumulation_uses_elapsed_time_not_number_of_reads(self):
        rp2 = ModuleType("rp2")
        rp2.bootsel_button = lambda: 0

        def make_device():
            right, left, stirrup = Mock(), Mock(), Mock()
            right.read.return_value = left.read.return_value = 0
            stirrup.read.return_value = 32768
            with patch.object(sensors, "HX711", Mock(side_effect=(right, left, stirrup, idle_load_cell()))):
                return sensors.Sensors()

        with (
            patch.dict(sys.modules, {"rp2": rp2}),
            patch.object(sensors, "ADC", Mock()),
            patch.object(sensors.config, "Y_AXIS_RATE_PER_SECOND", 16000),
        ):
            first = make_device()
            self.clock = 1000
            once = first.read()["y"]
            self.clock = 0
            second = make_device()
            for _ in range(10):
                self.clock += 100
                ten_times = second.read()["y"]
        self.assertEqual(once, 16768)
        self.assertEqual(ten_times, once)

    def test_independent_acceleration_and_braking_rates_apply_to_combined_forces(self):
        stored = calibration.Calibration({
            "movement_rates": {"acceleration": 50, "deceleration": 200},
        })
        right, left, stirrup = Mock(), Mock(), Mock()
        right.read.return_value = left.read.return_value = 0
        stirrup.read.return_value = 32768
        with (
            patch.object(sensors, "ADC", Mock()),
            patch.object(sensors, "HX711", Mock(
                side_effect=(right, left, stirrup, idle_load_cell())
            )),
            patch.object(sensors.config, "Y_AXIS_RATE_PER_SECOND", 32768),
        ):
            device = sensors.Sensors(stored)
            self.clock += 1000
            self.assertEqual(device.read()["y"], 16384)
            stirrup.read.return_value = 0
            right.read.return_value = left.read.return_value = 18022
            self.clock += 250
            self.assertEqual(device.read()["y"], 24576)
            stirrup.read.return_value = 32768
            self.clock += 250
            self.assertEqual(device.read()["y"], 28672)
            stored.data["movement_rates"]["deceleration"] = 100
            self.clock += 250
            self.assertEqual(device.read()["y"], 28672)
            stirrup.read.return_value = 0
            self.clock += 1000
            self.assertEqual(device.read()["y"], 32768)
            stored.data["movement_rates"] = {"acceleration": 500, "deceleration": 500}
            right.read.return_value = left.read.return_value = 0
            stirrup.read.return_value = 32768
            self.clock += 250
            self.assertEqual(device.read()["y"], 0)
            stirrup.read.return_value = 0
            right.read.return_value = left.read.return_value = 18022
            self.clock += 1000
            self.assertEqual(device.read()["y"], 32768)

    def test_both_reins_stop_at_neutral_while_stirrups_remain_usable(self):
        right, left, stirrup = Mock(), Mock(), Mock()
        right.read.return_value = left.read.return_value = 18022
        stirrup.read.return_value = 8192
        with (
            patch.object(sensors, "ADC", Mock()),
            patch.object(sensors, "HX711", Mock(
                side_effect=(right, left, stirrup, idle_load_cell())
            )),
        ):
            device = sensors.Sensors()
            self.clock += 10000
            self.assertEqual(device.read()["y"], 32768)
            stirrup.read.return_value = 32768
            self.clock += 1000
            self.assertLess(device.read()["y"], 32768)
            stirrup.read.return_value = 0
            self.clock += 10000
            self.assertEqual(device.read()["y"], 32768)

    def test_inverted_y_reaches_companion_and_hid(self):
        rp2 = ModuleType("rp2")
        rp2.bootsel_button = lambda: 0
        right, left, stirrup = Mock(), Mock(), Mock()
        right.read.return_value = left.read.return_value = 0
        stirrup.read.return_value = 32768
        with (
            patch.dict(sys.modules, {"rp2": rp2}),
            patch.object(sensors, "ADC", Mock()),
            patch.object(sensors, "HX711", Mock(side_effect=(right, left, stirrup, idle_load_cell()))),
            patch.object(sensors.config, "Y_AXIS_RATE_PER_SECOND", 32768),
        ):
            device = sensors.Sensors()
            self.clock = 500
            raw = device.read()
        calibrated = calibration.Calibration().apply(raw)
        self.assertEqual(raw["y"], 16384)
        self.assertEqual(calibrated["y"], 16384)
        self.assertEqual(struct.unpack("<HHHHHB", hid_report.pack_report(calibrated))[1], 16384)

    def test_desktop_sensor_snapshot_includes_unpressed_buttons(self):
        with patch.object(sensors, "ADC", None):
            snapshot = sensors.Sensors().read()
        self.assertTrue(all(not snapshot["button_" + name] for name in ("a", "b", "x", "y")))
        self.assertEqual(hid_report.pack_report(snapshot),
                         struct.pack("<HHHHHB", 0, 0, 0, 32768, 32768, 0))


class RumbleMotorTests(unittest.TestCase):
    def test_squeeze_preserves_initial_boost_allows_taps_and_resumes_decay(self):
        clock = [0]
        with (
            patch.object(rumble.time, "ticks_ms", lambda: clock[0], create=True),
            patch.object(rumble.time, "ticks_diff", lambda a, b: a - b, create=True),
        ):
            effect = rumble.GallopEffect()
            initial = effect.update(10000, True, True)
            effect.update(10000, False, True, squeezing=True)
            clock[0] = 500
            effect.update(10000, False, True, squeezing=True)
            self.assertLess(effect._boost_milli, 4096 * 1000)
            clock[0] = 501
            effect.update(10000, False, True, holding=True, squeezing=True)
            self.assertEqual(effect._boost_milli, 4096 * 1000)
            for _ in range(100):
                clock[0] += 100
                effect.update(10000, False, True, holding=True, squeezing=True)
                self.assertEqual(effect._boost_milli, 4096 * 1000)
            effect._phase = 0
            self.assertEqual(effect.update(10000, False, True, True, True), initial)
            boosted = effect.update(10000, True, True, True, True)
            self.assertGreater(boosted, initial)
            self.assertEqual(effect._boost_milli, 8192 * 1000)
            clock[0] += 1000
            effect.update(10000, False, True)
            self.assertEqual(effect._boost_milli, 4096 * 1000)
            self.assertEqual(effect.update(10000, False, False, True, True), 0)
            self.assertEqual(effect._boost_milli, 0)

    def test_walking_gallop_has_sustainable_pulses_within_limit(self):
        clock = [0]
        pwm, pin = Mock(), Mock()
        pin.OUT = 1
        with (
            patch.object(rumble, "Pin", pin),
            patch.object(rumble, "PWM", Mock(return_value=pwm)),
            patch.object(rumble.time, "ticks_ms", lambda: clock[0], create=True),
            patch.object(rumble.time, "ticks_diff", lambda a, b: a - b, create=True),
        ):
            effect = rumble.GallopEffect()
            motor = rumble.RumbleMotor()
            walking = effect.update(18022, False, True)
            self.assertEqual(walking, 60 * 65535 // 100)
            motor.update(limit=100, gallop_level=walking)
            pwm.duty_u16.assert_called_with(60 * 65535 // 100)
            motor.update(limit=40, gallop_level=walking)
            pwm.duty_u16.assert_called_with(40 * 65535 // 100)
            clock[0] = 300
            self.assertEqual(effect.update(18022, False, True), 0)
            self.assertEqual(effect.update(32768, False, True), 0)

    def test_gallop_follows_deceleration_even_with_recent_taps(self):
        clock = [0]
        with (
            patch.object(rumble.time, "ticks_ms", lambda: clock[0], create=True),
            patch.object(rumble.time, "ticks_diff", lambda a, b: a - b, create=True),
        ):
            effect = rumble.GallopEffect()
            effect.update(0, False, True)
            for _ in range(4):
                effect.update(0, True, True)
                effect.update(0, False, True)
            fast = effect.update(0, False, True)
            slower = effect.update(8192, False, True)
            slowest = effect.update(24576, False, True)
            self.assertGreater(fast, slower)
            self.assertGreater(slower, slowest)
            self.assertGreater(slowest, 0)
            self.assertEqual(effect.update(32768, False, True), 0)

    def test_gallop_tracks_forward_speed_taps_and_disable(self):
        clock = [0]
        with (
            patch.object(rumble.time, "ticks_ms", lambda: clock[0], create=True),
            patch.object(rumble.time, "ticks_diff", lambda a, b: a - b, create=True),
        ):
            slow, reference = rumble.GallopEffect(), rumble.GallopEffect()
            fast = rumble.GallopEffect()
            self.assertEqual(slow.update(32768, False, True), 0)
            slow_level = slow.update(24576, False, True)
            reference.update(24576, False, True)
            fast_level = fast.update(16384, False, True)
            self.assertGreater(fast_level, slow_level)
            boosted = slow.update(24576, True, True)
            self.assertGreater(boosted, slow_level)
            self.assertEqual(slow.update(24576, True, True), boosted)
            slow.update(24576, False, True)
            self.assertGreater(slow.update(24576, True, True), boosted)
            clock[0] = 2464
            self.assertEqual(slow.update(24576, False, True),
                             reference.update(24576, False, True))
            self.assertEqual(slow.update(32768, False, True), 0)
            self.assertEqual(slow.update(50000, False, True), 0)
            self.assertEqual(fast.update(0, False, False), 0)
            self.assertGreater(fast.update(0, False, True), 0)

    def test_faster_gallop_has_shorter_pulse_period(self):
        clock = [0]
        with (
            patch.object(rumble.time, "ticks_ms", lambda: clock[0], create=True),
            patch.object(rumble.time, "ticks_diff", lambda a, b: a - b, create=True),
        ):
            slow, fast = rumble.GallopEffect(), rumble.GallopEffect()
            self.assertGreater(slow.update(24576, False, True), 0)
            self.assertGreater(fast.update(0, False, True), 0)
            clock[0] = 420
            self.assertEqual(slow.update(24576, False, True), 0)
            self.assertGreater(fast.update(0, False, True), 0)

    def test_gallop_mixes_with_game_and_respects_limit_and_game_timeout(self):
        pwm, pin = Mock(), Mock()
        pin.OUT = 1
        clock = [0]
        with (
            patch.object(rumble, "Pin", pin),
            patch.object(rumble, "PWM", Mock(return_value=pwm)),
            patch.object(rumble.time, "ticks_ms", lambda: clock[0], create=True),
            patch.object(rumble.time, "ticks_diff", lambda a, b: a - b, create=True),
        ):
            motor = rumble.RumbleMotor()
            motor.update(20000, 50, 100, 30000)
            pwm.duty_u16.assert_called_with(30000)
            motor.test(10)
            motor.update(20000, 50, 100, 30000)
            pwm.duty_u16.assert_called_with(6553)
            clock[0] = 500
            motor.update(20000, 50, 200, 30000)
            pwm.duty_u16.assert_called_with(32767)
            clock[0] = 10000
            motor.update(20000, 50, 200, 30000)
            pwm.duty_u16.assert_called_with(30000)
            motor.update(0, 0, 100, 65535)
            pwm.duty_u16.assert_called_with(0)

    def test_test_pulse_starts_off_uses_requested_level_and_stops(self):
        pwm = Mock()
        pin = Mock()
        pin.OUT = 1
        clock = [0]
        with (
            patch.object(rumble, "Pin", pin),
            patch.object(rumble, "PWM", Mock(return_value=pwm)),
            patch.object(rumble.time, "ticks_ms", lambda: clock[0], create=True),
            patch.object(rumble.time, "ticks_diff", lambda a, b: a - b, create=True),
        ):
            motor = rumble.RumbleMotor()
            pin.assert_called_once_with(10, pin.OUT, value=0)
            pwm.duty_u16.assert_called_once_with(0)
            motor.test(50)
            pwm.duty_u16.assert_called_with(32767)
            clock[0] = 499
            motor.update()
            pwm.duty_u16.assert_called_with(32767)
            clock[0] = 500
            motor.update()
            pwm.duty_u16.assert_called_with(0)
            motor.test(100)
            pwm.duty_u16.assert_called_with(65535)
            motor.test(0)
            pwm.duty_u16.assert_called_with(0)
            for value in (None, True, -1, 101):
                with self.subTest(value=value), self.assertRaises(ValueError):
                    motor.test(value)

    def test_game_limit_and_continuous_ten_second_safety_timeout(self):
        pwm = Mock()
        pin = Mock()
        pin.OUT = 1
        clock = [0]
        with (
            patch.object(rumble, "Pin", pin),
            patch.object(rumble, "PWM", Mock(return_value=pwm)),
            patch.object(rumble.time, "ticks_ms", lambda: clock[0], create=True),
            patch.object(rumble.time, "ticks_diff", lambda a, b: a - b, create=True),
        ):
            motor = rumble.RumbleMotor()
            motor.update(65535, 40)
            pwm.duty_u16.assert_called_with(26214)
            clock[0] = 9999
            motor.update(65535, 40)
            pwm.duty_u16.assert_called_with(26214)
            clock[0] = 10000
            motor.update(65535, 40)
            pwm.duty_u16.assert_called_with(0)
            clock[0] = 10001
            motor.update(65535, 40)
            pwm.duty_u16.assert_called_with(0)
            motor.update(0, 40)
            motor.update(65535, 40)
            pwm.duty_u16.assert_called_with(26214)
            motor.update(65535, 0)
            pwm.duty_u16.assert_called_with(0)

    def test_gain_boosts_game_feedback_but_never_exceeds_limit(self):
        pwm = Mock()
        pin = Mock()
        pin.OUT = 1
        with (
            patch.object(rumble, "Pin", pin),
            patch.object(rumble, "PWM", Mock(return_value=pwm)),
            patch.object(rumble.time, "ticks_ms", return_value=0, create=True),
            patch.object(rumble.time, "ticks_diff", lambda a, b: a - b, create=True),
        ):
            motor = rumble.RumbleMotor()
            motor.update(13107, 60, 200)
            pwm.duty_u16.assert_called_with(26214)
            motor.update(32768, 60, 500)
            pwm.duty_u16.assert_called_with(39321)
            motor.update(65535, 100, 500)
            pwm.duty_u16.assert_called_with(65535)
            motor.update(65535, 60, 0)
            pwm.duty_u16.assert_called_with(0)
            motor.update(0, 60, 500)
            pwm.duty_u16.assert_called_with(0)
            motor.update(65535, 0, 500)
            pwm.duty_u16.assert_called_with(0)

    def test_test_command_validates_and_reports_driver_errors(self):
        motor = Mock()
        link = comms.CompanionLink.__new__(comms.CompanionLink)
        link.rumble = motor
        stored = calibration.Calibration()

        def command(level):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                link._handle(json.dumps({"cmd": "test_rumble", "id": 1,
                                        "data": {"level": level}}), stored, Mock())
            return json.loads(output.getvalue())

        self.assertTrue(command(75)["ok"])
        motor.test.assert_called_once_with(75)
        self.assertFalse(command(101)["ok"])
        motor.test.side_effect = OSError("PWM failed")
        self.assertIn("PWM failed", command(50)["error"])

    def test_test_command_rejects_inactive_controller(self):
        motor = Mock()
        link = comms.CompanionLink.__new__(comms.CompanionLink)
        link.rumble = motor
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            link._handle(json.dumps({"cmd": "test_rumble", "id": 1, "data": {"level": 50}}),
                         calibration.Calibration(), Mock(inactive=True))
        self.assertIn("Move a sensor", json.loads(output.getvalue())["error"])
        motor.test.assert_not_called()


class ForceFeedbackTests(unittest.TestCase):
    def test_allocation_playback_gain_expiry_stop_and_reset(self):
        clock = [100]
        with (
            patch.object(force_feedback.time, "ticks_ms", lambda: clock[0], create=True),
            patch.object(force_feedback.time, "ticks_diff", lambda a, b: a - b, create=True),
        ):
            feedback = force_feedback.ForceFeedback()
            feedback.receive(b"\x09\x01")
            self.assertEqual(feedback.feature(10), b"\x0a\x01\x01\x0f\x00")
            feedback.receive(struct.pack("<BBBHBBHBHH", 2, 1, 1, 200, 255, 0, 0, 0, 0, 50))
            feedback.receive(struct.pack("<BBhhHH", 3, 1, 32767, 0, 0, 50))
            feedback.receive(b"\x07\x01")
            feedback.receive(b"\x08\x80")
            feedback.receive(b"\x05\x01\x01\x01")
            self.assertEqual(feedback.intensity(), 0)
            clock[0] = 150
            self.assertEqual(feedback.intensity(), 32895)
            clock[0] = 349
            self.assertEqual(feedback.intensity(), 32895)
            clock[0] = 350
            self.assertEqual(feedback.intensity(), 0)
            feedback.receive(b"\x05\x01\x01\x01")
            feedback.receive(b"\x05\x01\x03\x00")
            self.assertEqual(feedback.intensity(), 0)
            feedback.receive(b"\x06\x01")
            self.assertEqual(feedback.effects, {})
            feedback.receive(b"\x07\x04")
            self.assertFalse(feedback.enabled)

    def test_pool_exhaustion_and_effect_free(self):
        feedback = force_feedback.ForceFeedback()
        for index in range(1, 17):
            feedback.receive(b"\x09\x01")
            self.assertEqual(feedback.load_index, index)
            self.assertEqual(feedback.load_status, 1)
        feedback.receive(b"\x09\x01")
        self.assertEqual(feedback.load_status, 2)
        feedback.receive(b"\x06\x03")
        feedback.receive(b"\x09\x01")
        self.assertEqual(feedback.load_index, 3)


class ReinCurveTests(unittest.TestCase):
    def test_curve_matches_captured_points_and_clamps_outside_range(self):
        for medium in (250, 500, 750):
            with self.subTest(medium=medium):
                curve = sensors.ReinCurve(medium, 1000)
                self.assertEqual(curve.apply(-100), 0)
                self.assertEqual(curve.apply(0), 0)
                self.assertEqual(curve.apply(medium), 16384)
                self.assertEqual(curve.apply(1000), 32768)
                self.assertEqual(curve.apply(2000), 32768)
                outputs = [curve.apply(value) for value in range(0, 1001, 10)]
                self.assertEqual(outputs, sorted(outputs))
        self.assertGreater(sensors.ReinCurve(250, 1000).apply(100), 3277)
        self.assertLess(sensors.ReinCurve(750, 1000).apply(250), 8192)
        self.assertEqual(sensors.ReinCurve(500, 1000).apply(250), 8192)

    def test_extreme_calibration_points_remain_finite_and_monotonic(self):
        for medium in (1, 16777214):
            curve = sensors.ReinCurve(medium, 16777215)
            self.assertEqual(curve.apply(medium), 16384)
            outputs = [curve.apply(value) for value in (
                0, 1, 100, 8388607, 16777115, 16777214, 16777215
            )]
            self.assertEqual(outputs, sorted(outputs))


class HX711Tests(unittest.TestCase):
    def setUp(self):
        self.dt = Mock()
        self.sck = Mock()
        pin = Mock(side_effect=(self.dt, self.sck))
        pin.IN = 0
        pin.OUT = 1
        self.clock = 0
        patches = (
            patch.object(sensors, "Pin", pin),
            patch.object(sensors, "disable_irq", Mock(return_value=42), create=True),
            patch.object(sensors, "enable_irq", Mock(), create=True),
            patch.object(sensors.time, "ticks_ms", lambda: self.clock, create=True),
            patch.object(sensors.time, "ticks_diff", lambda a, b: a - b, create=True),
            patch.object(sensors.time, "sleep_us", Mock(), create=True),
        )
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        self.reader = sensors.HX711(2, 3, 1000, 1)
        self.assertEqual(pin.call_args_list, [
            call(2, pin.IN), call(3, pin.OUT, value=0),
        ])

    def sample(self, value):
        bits = value & 0xFFFFFF
        self.dt.value.side_effect = [0] + [
            (bits >> shift) & 1 for shift in range(23, -1, -1)
        ]
        return self.reader.read()

    def test_signed_samples_tare_and_one_sided_scale(self):
        self.assertEqual(self.sample(-100), 0)
        self.assertEqual(self.sample(400), 16384)
        self.assertEqual(self.sample(-200), 0)
        self.assertEqual(self.sample(1400), 49152)
        self.assertEqual(self.sck.value.call_args_list[:51], [
            item for _ in range(25) for item in (call(1), call(0))
        ] + [call(0)])
        self.assertEqual(sensors.disable_irq.call_count, 4)
        self.assertEqual(sensors.enable_irq.call_args_list, [call(42)] * 4)

    def test_three_point_rein_calibration_applies_curve_and_polarity(self):
        sensors.Pin.side_effect = (self.dt, self.sck)
        self.reader = sensors.Sensors._make_load_cell(
            2, 3, 1000, 1, {"zero": 500, "medium": 250, "max": -500}
        )
        self.assertEqual(self.sample(500), 0)
        self.assertEqual(self.sample(250), 16384)
        self.assertEqual(self.sample(-500), 32768)
        self.assertEqual(self.sample(-1000), 32768)

    def test_reverse_direction(self):
        sensors.Pin.side_effect = (self.dt, self.sck)
        self.reader = sensors.HX711(4, 5, 1000, -1)
        self.assertEqual(self.sample(100), 0)
        self.assertEqual(self.sample(-900), 32768)

    def test_signed_extremes(self):
        self.assertEqual(self.sample(-8388608), 0)
        self.assertEqual(self.sample(-8388108), 16384)
        self.assertEqual(self.sample(8388607), 16777215 * 32768 // 1000)

    def test_rejects_invalid_scale_or_direction(self):
        for span, direction in ((0, 1), (-1, 1), (1000, 0)):
            with self.subTest(span=span, direction=direction), self.assertRaises(ValueError):
                sensors.HX711(2, 3, span, direction)

    def test_restores_clock_and_interrupts_if_read_fails(self):
        self.dt.value.side_effect = [0, RuntimeError("read failed")]
        with self.assertRaisesRegex(RuntimeError, "read failed"):
            self.reader.read()
        self.sck.value.assert_called_with(0)
        sensors.enable_irq.assert_called_once_with(42)

    def test_not_ready_does_not_clock_and_timeout_resets_axis_then_recovers(self):
        self.assertEqual(self.sample(0), 0)
        self.assertEqual(self.sample(500), 16384)
        self.sck.value.reset_mock()
        self.dt.value.side_effect = None
        self.dt.value.return_value = 1
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(self.reader.read(), 16384)
            self.clock = sensors.config.HX711_TIMEOUT_MS
            self.assertEqual(self.reader.read(), 0)
            self.assertEqual(self.reader.read(), 0)
            self.sck.value.assert_not_called()
            self.assertEqual(self.sample(500), 16384)
        self.assertEqual([json.loads(line) for line in output.getvalue().splitlines()], [
            {"event": "sensor_error", "pin": 2,
             "error": "HX711 on GP2 not ready; check wiring and power"},
            {"event": "sensor_ready", "pin": 2},
        ])

    def test_two_readers_tare_independently_and_one_can_time_out(self):
        second_dt, second_sck, third_dt, third_sck = Mock(), Mock(), Mock(), Mock()
        third_dt.value.return_value = 1
        sensors.Pin.side_effect = (self.dt, self.sck, second_dt, second_sck,
                                   third_dt, third_sck, idle_pin(), Mock())
        rp2 = ModuleType("rp2")
        rp2.bootsel_button = lambda: 0
        adc = Mock()
        adc.read_u16.return_value = 1234

        def queue(dt, value):
            bits = value & 0xFFFFFF
            dt.value.side_effect = [0] + [
                (bits >> shift) & 1 for shift in range(23, -1, -1)
            ]

        with (
            patch.dict(sys.modules, {"rp2": rp2}),
            patch.object(sensors, "ADC", Mock(return_value=adc)),
            patch.object(sensors.config, "HX711_FULL_SCALE_COUNTS", 1000),
            patch.object(sensors.config, "HX711_2_FULL_SCALE_COUNTS", 1000),
            contextlib.redirect_stdout(io.StringIO()) as output,
        ):
            device = sensors.Sensors()
            queue(self.dt, -200)
            queue(second_dt, 500)
            self.assertEqual(device.read()["x"], 32768)
            queue(self.dt, 800)
            queue(second_dt, 1000)
            self.assertEqual(device.read()["x"], 49152)
            self.clock = sensors.config.HX711_TIMEOUT_MS
            self.dt.value.side_effect = None
            self.dt.value.return_value = 1
            queue(second_dt, 1000)
            self.assertEqual(device.read()["x"], 16384)
        self.assertIn("HX711 on GP2 not ready", output.getvalue())

    def test_persisted_calibration_sets_independent_zero_and_polarity(self):
        stored = calibration.Calibration({
            "reins": {
                "left": {"zero": 500, "medium": 0},
                "right": {"zero": -200, "medium": 800},
            },
        })
        second_dt, second_sck, third_dt, third_sck = Mock(), Mock(), Mock(), Mock()
        third_dt.value.return_value = 1
        sensors.Pin.side_effect = (self.dt, self.sck, second_dt, second_sck,
                                   third_dt, third_sck, idle_pin(), Mock())
        rp2 = ModuleType("rp2")
        rp2.bootsel_button = lambda: 0
        adc = Mock()
        adc.read_u16.return_value = 1234

        def queue(dt, value):
            bits = value & 0xFFFFFF
            dt.value.side_effect = [0] + [
                (bits >> shift) & 1 for shift in range(23, -1, -1)
            ]

        with patch.dict(sys.modules, {"rp2": rp2}), patch.object(
            sensors, "ADC", Mock(return_value=adc)
        ):
            device = sensors.Sensors(stored)
        queue(self.dt, -200)
        queue(second_dt, 500)
        self.assertEqual(device.read()["x"], 32768)
        queue(self.dt, 800)
        queue(second_dt, 500)
        self.assertEqual(device.read()["x"], 49152)
        queue(self.dt, -200)
        queue(second_dt, 0)
        self.assertEqual(device.read()["x"], 16384)
        self.assertEqual(device.rein_readings(), {"left": 0, "right": -200})

    def test_persisted_stirrup_calibration_sets_zero_and_reversed_polarity(self):
        stored = calibration.Calibration({
            "stirrups": {"left": {"zero": 500, "medium": -500}},
        })
        second_dt, second_sck, third_dt, third_sck = Mock(), Mock(), Mock(), Mock()
        self.dt.value.return_value = second_dt.value.return_value = 1
        sensors.Pin.side_effect = (self.dt, self.sck, second_dt, second_sck,
                                   third_dt, third_sck, idle_pin(), Mock())
        rp2 = ModuleType("rp2")
        rp2.bootsel_button = lambda: 0

        def queue(value):
            bits = value & 0xFFFFFF
            third_dt.value.side_effect = [0] + [
                (bits >> shift) & 1 for shift in range(23, -1, -1)
            ]

        with (
            patch.dict(sys.modules, {"rp2": rp2}),
            patch.object(sensors, "ADC", Mock()),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            device = sensors.Sensors(stored)
            self.assertIsNone(device._hx711_4._zero)
            self.assertEqual(device._hx711_4._direction, sensors.config.HX711_4_DIRECTION)
            queue(500)
            self.assertEqual(device.read()["y"], 32768)
            self.assertEqual(device.stirrup_reading(), 500)
            queue(-500)
            self.clock += 1000
            self.assertEqual(device.read()["y"], 17247)
            self.assertEqual(device.stirrup_reading(), -500)

    def test_stirrup_timeout_stops_accumulation_and_capture(self):
        stored = calibration.Calibration({
            "stirrups": {"left": {"zero": 0, "medium": 500}},
        })
        second_dt, second_sck, third_dt, third_sck = Mock(), Mock(), Mock(), Mock()
        self.dt.value.return_value = second_dt.value.return_value = 1
        sensors.Pin.side_effect = (self.dt, self.sck, second_dt, second_sck,
                                   third_dt, third_sck, idle_pin(), Mock())
        rp2 = ModuleType("rp2")
        rp2.bootsel_button = lambda: 0
        bits = 1000
        third_dt.value.side_effect = [0] + [
            (bits >> shift) & 1 for shift in range(23, -1, -1)
        ]
        with (
            patch.dict(sys.modules, {"rp2": rp2}),
            patch.object(sensors, "ADC", Mock()),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            device = sensors.Sensors(stored)
            self.assertEqual(device.read()["y"], 32768)
            third_dt.value.side_effect = None
            third_dt.value.return_value = 1
            self.clock = 500
            self.assertEqual(device.read()["y"], 16384)
            self.clock = sensors.config.HX711_TIMEOUT_MS
            self.assertEqual(device.read()["y"], 16835)
            self.assertIsNone(device.stirrup_reading())


class ReinProtocolTests(unittest.TestCase):
    def setUp(self):
        self.calibration = calibration.Calibration()
        self.link = comms.CompanionLink.__new__(comms.CompanionLink)
        self.sensors = Mock()
        self.data = {
            "left": {"zero": 500, "medium": -500},
            "right": {"zero": -100, "medium": 900},
        }

    def command(self, message):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.link._handle(json.dumps(message), self.calibration, self.sensors)
        return json.loads(output.getvalue())

    def test_firmware_version_response_preserves_request_id(self):
        self.assertEqual(self.command({"cmd": "get_version", "id": 9}),
                         {"cmd": "get_version", "id": 9, "ok": True,
                          "version": "development"})

    def test_advanced_calibration_rejects_invalid_rein_axis(self):
        result = self.command({"cmd": "set_calibration", "data": {"rein_axis": "z"}})
        self.assertFalse(result["ok"])
        self.assertIn("Rein axis", result["error"])
        self.assertEqual(self.calibration.rein_axis(), "x")

    def test_advanced_calibration_rejects_invalid_stirrup_button(self):
        result = self.command({"cmd": "set_calibration", "data": {"stirrup_button": "z"}})
        self.assertFalse(result["ok"])
        self.assertIn("Stirrup button", result["error"])
        self.assertEqual(self.calibration.stirrup_button(), "a")

    def test_advanced_calibration_rejects_invalid_stirrup_thresholds(self):
        for thresholds in (
            {"press": 5, "release": 5},
            {"left": {"press": 5, "release": 1}, "right": {"press": 5, "release": 5}},
            {"left": {"left": {}, "right": {}}, "right": {"press": 5, "release": 1}},
        ):
            with self.subTest(thresholds=thresholds):
                result = self.command({"cmd": "set_calibration", "data": {
                    "stirrup_thresholds": thresholds,
                }})
                self.assertFalse(result["ok"])
                self.assertIsNone(self.calibration.stirrup_thresholds())

    def test_capture_requires_both_sensors_and_returns_tagged_raw_readings(self):
        self.sensors.rein_readings.return_value = None
        result = self.command({"cmd": "capture_reins", "id": 3})
        self.assertEqual((result["cmd"], result["id"], result["ok"]),
                         ("capture_reins", 3, False))
        self.sensors.rein_readings.return_value = {"left": -123, "right": 456}
        self.assertEqual(self.command({"cmd": "capture_reins", "id": 4}), {
            "cmd": "capture_reins", "id": 4, "ok": True,
            "readings": {"left": -123, "right": 456},
        })

    def test_stirrup_capture_and_persistent_calibration_preserve_other_settings(self):
        self.sensors.stirrup_reading.return_value = None
        result = self.command({"cmd": "capture_stirrup", "id": 1})
        self.assertFalse(result["ok"])
        self.sensors.stirrup_reading.return_value = -500
        self.assertEqual(self.command({"cmd": "capture_stirrup", "id": 2}), {
            "cmd": "capture_stirrup", "id": 2, "ok": True, "reading": -500,
        })
        self.calibration.data["reins"] = self.data
        self.calibration.data["deadzones"] = {"x": 4, "y": 8}
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "calibration.json")
            with patch.object(comms.config, "CALIBRATION_FILE", path):
                result = self.command({"cmd": "save_stirrup", "id": 3,
                                       "data": {"zero": 500, "medium": -500}})
                self.assertEqual(result, {"cmd": "save_stirrup", "id": 3, "ok": True})
                loaded = calibration.Calibration.load(path)
                self.assertEqual(loaded.stirrup_calibration(), {"zero": 500, "medium": -500})
                self.assertEqual(loaded.rein_calibration(), self.data)
                self.assertEqual(loaded.deadzones(), {"x": 4, "y": 8, "yaw": 0})
                for bad in (None, True, 1.5, 8388608, -8388609, 500):
                    with self.subTest(value=bad):
                        result = self.command({"cmd": "save_stirrup", "id": 4,
                                               "data": {"zero": 500, "medium": bad}})
                        self.assertFalse(result["ok"])
                self.assertEqual(calibration.Calibration.load(path).stirrup_calibration(),
                                 {"zero": 500, "medium": -500})
                with patch.object(calibration.Calibration, "save", side_effect=OSError("disk full")):
                    result = self.command({"cmd": "save_stirrup", "id": 5,
                                           "data": {"zero": 1, "medium": 2}})
                self.assertFalse(result["ok"])
                self.assertIn("disk full", result["error"])
                self.assertEqual(self.calibration.stirrup_calibration(),
                                 {"zero": 500, "medium": -500})

    def test_both_stirrups_and_thresholds_are_saved_atomically(self):
        data = {
            "left": {"zero": 500, "medium": -500},
            "right": {"zero": -100, "medium": 900},
            "thresholds": {
                "left": {"press": 5000, "release": 2500},
                "right": {"press": 8000, "release": 4000},
            },
        }
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "calibration.json")
            with patch.object(comms.config, "CALIBRATION_FILE", path):
                self.assertTrue(self.command({"cmd": "save_stirrups", "data": data})["ok"])
                loaded = calibration.Calibration.load(path)
                self.assertEqual(loaded.stirrup_calibration(), data["left"])
                self.assertEqual(loaded.stirrup_calibration("right"), data["right"])
                self.assertEqual(loaded.stirrup_thresholds(), data["thresholds"])
                invalid = dict(data, thresholds={"press": 100, "release": 100})
                self.assertFalse(self.command({"cmd": "save_stirrups", "data": invalid})["ok"])
                self.assertEqual(calibration.Calibration.load(path).data, loaded.data)
                self.assertEqual(self.calibration.data, loaded.data)

    def test_sensitivity_protocol_persists_without_recalibration(self):
        self.assertEqual(self.command({"cmd": "get_stirrup_sensitivity", "id": 1}), {
            "cmd": "get_stirrup_sensitivity", "id": 1, "ok": True,
            "sensitivity": 1, "calibrated": False,
        })
        self.assertFalse(self.command({"cmd": "save_stirrup_sensitivity", "data": 5})["ok"])
        baseline = {"press": 10000, "release": 5000}
        self.calibration.data["stirrup_thresholds"] = baseline
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "calibration.json")
            with patch.object(comms.config, "CALIBRATION_FILE", path):
                self.assertEqual(
                    self.command({"cmd": "save_stirrup_sensitivity", "id": 2, "data": 5}),
                    {"cmd": "save_stirrup_sensitivity", "id": 2, "ok": True},
                )
                loaded = calibration.Calibration.load(path)
                self.assertEqual(loaded.stirrup_sensitivity(), 5)
                self.assertEqual(loaded.stirrup_thresholds(), baseline)
                for value in (0, 6, True, 2.5, "5", None):
                    with self.subTest(value=value):
                        self.assertFalse(self.command({
                            "cmd": "save_stirrup_sensitivity", "data": value,
                        })["ok"])
                        self.assertEqual(calibration.Calibration.load(path).data, loaded.data)
                        self.assertFalse(self.command({
                            "cmd": "set_calibration", "data": {"stirrup_sensitivity": value},
                        })["ok"])
                with patch.object(calibration.Calibration, "save", side_effect=OSError("disk full")):
                    self.assertFalse(self.command({
                        "cmd": "save_stirrup_sensitivity", "data": 2,
                    })["ok"])
                self.assertEqual(self.calibration.stirrup_sensitivity(), 5)

    def test_stirrup_recording_protocol_reports_samples_and_errors(self):
        self.sensors.stirrup_readings.return_value = {"left": -10, "right": 20}
        self.assertEqual(self.command({"cmd": "capture_stirrups", "id": 1})["readings"],
                         {"left": -10, "right": 20})
        self.assertTrue(self.command({"cmd": "start_stirrup_capture", "id": 2})["ok"])
        self.assertTrue(self.command(
            {"cmd": "start_stirrup_capture", "id": 20, "live": True}
        )["ok"])
        self.sensors.start_stirrup_capture.assert_called_with(20)
        self.sensors.finish_stirrup_capture.return_value = [[-10, 20], [30, 40]]
        self.assertEqual(self.command({"cmd": "finish_stirrup_capture", "id": 3})["samples"],
                         [[-10, 20], [30, 40]])
        self.sensors.finish_stirrup_capture.side_effect = ValueError("not recording")
        self.assertEqual(self.command({"cmd": "finish_stirrup_capture", "id": 4})["error"],
                         "not recording")

    def test_save_validates_persists_and_preserves_existing_calibration(self):
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "calibration.json")
            with patch.object(comms.config, "CALIBRATION_FILE", path):
                result = self.command({"cmd": "save_reins", "id": 5, "data": self.data})
                self.assertEqual(result, {"cmd": "save_reins", "id": 5, "ok": True})
                loaded = calibration.Calibration.load(path)
                self.assertEqual(loaded.rein_calibration(), self.data)
                self.assertEqual(loaded.data["y"], self.calibration.data["y"])
                invalid = {"left": {"zero": 1, "medium": 1}, "right": self.data["right"]}
                result = self.command({"cmd": "save_reins", "id": 6, "data": invalid})
                self.assertFalse(result["ok"])
                self.assertIn("must differ", result["error"])
                self.assertEqual(calibration.Calibration.load(path).rein_calibration(), self.data)
                self.assertEqual(self.calibration.rein_calibration(), self.data)
                replacement = {
                    "left": {"zero": 10, "medium": 20},
                    "right": {"zero": 30, "medium": 10},
                }
                result = self.command({"cmd": "save_reins", "id": 7, "data": replacement})
                self.assertTrue(result["ok"])
                self.assertEqual(calibration.Calibration.load(path).rein_calibration(), replacement)

    def test_three_point_rein_calibration_persists_and_rejects_bad_maximum(self):
        values = {
            "left": {"zero": 100, "medium": -100, "max": -500},
            "right": {"zero": -100, "medium": 100, "max": 500},
        }
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "calibration.json")
            with patch.object(comms.config, "CALIBRATION_FILE", path):
                self.assertTrue(self.command({"cmd": "save_reins", "data": values})["ok"])
                self.assertEqual(calibration.Calibration.load(path).rein_calibration(), values)
                for maximum in (-100, 100, 300, True, 8388608):
                    with self.subTest(maximum=maximum):
                        invalid = dict(values, left=dict(values["left"], max=maximum))
                        self.assertFalse(self.command({"cmd": "save_reins", "data": invalid})["ok"])
                self.assertEqual(calibration.Calibration.load(path).rein_calibration(), values)

    def test_rejects_missing_noninteger_and_out_of_range_readings(self):
        for value in (None, True, 1.5, 8388608, -8388609):
            with self.subTest(value=value):
                invalid = {
                    "left": {"zero": value, "medium": 1},
                    "right": self.data["right"],
                }
                result = self.command({"cmd": "save_reins", "id": 1, "data": invalid})
                self.assertFalse(result["ok"])

    def test_save_failure_is_reported_without_updating_in_memory_values(self):
        with patch.object(calibration.Calibration, "save", side_effect=OSError("disk full")):
            result = self.command({"cmd": "save_reins", "id": 7, "data": self.data})
        self.assertFalse(result["ok"])
        self.assertIn("disk full", result["error"])
        self.assertIsNone(self.calibration.rein_calibration())

    def test_reset_acknowledged_before_reset(self):
        machine = ModuleType("machine")
        output = SimpleNamespace(text="")

        def write(text):
            output.text += text

        output.write = write
        machine.reset = Mock(side_effect=lambda: self.assertEqual(
            json.loads(output.text), {"cmd": "reset_controller", "id": 8, "ok": True}
        ))
        with (
            patch.dict(sys.modules, {"machine": machine}),
            patch.object(sys, "stdout", output),
            patch.object(comms.time, "sleep_ms", Mock(), create=True) as sleep_ms,
        ):
            self.link._handle(json.dumps({"cmd": "reset_controller", "id": 8}),
                              self.calibration, self.sensors)
        sleep_ms.assert_called_once_with(250)
        machine.reset.assert_called_once_with()


class DeadzoneTests(unittest.TestCase):
    def test_inactivity_timeout_protocol_validation_and_persistence(self):
        stored = calibration.Calibration()
        link = comms.CompanionLink.__new__(comms.CompanionLink)

        def command(message):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                link._handle(json.dumps(message), stored, Mock())
            return json.loads(output.getvalue())

        self.assertEqual(command({"cmd": "get_deadzones"})["inactivity_timeout"], 30)
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "calibration.json")
            with patch.object(comms.config, "CALIBRATION_FILE", path):
                for seconds in (0, 1, 3600):
                    self.assertTrue(command({"cmd": "save_deadzones", "data": {
                        "x": 0, "y": 0, "inactivity_timeout": seconds,
                    }})["ok"])
                    self.assertEqual(calibration.Calibration.load(path).inactivity_timeout(), seconds)
                self.assertTrue(command({"cmd": "save_deadzones", "data": {
                    "x": 0, "y": 0,
                }})["ok"])
                self.assertEqual(calibration.Calibration.load(path).inactivity_timeout(), 3600)
                for bad in (-1, 3601, True, 1.5, None, "30"):
                    self.assertFalse(command({"cmd": "save_deadzones", "data": {
                        "x": 0, "y": 0, "inactivity_timeout": bad,
                    }})["ok"])
                    self.assertFalse(command({"cmd": "set_calibration", "data": {
                        "inactivity_timeout": bad,
                    }})["ok"])
                    self.assertEqual(stored.inactivity_timeout(), 3600)

    def test_coasting_settings_default_persist_and_validate(self):
        stored = calibration.Calibration()
        link = comms.CompanionLink.__new__(comms.CompanionLink)

        def command(message):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                link._handle(json.dumps(message), stored, Mock())
            return json.loads(output.getvalue())

        self.assertEqual(command({"cmd": "get_deadzones"})["coasting"],
                         {"enabled": True, "duration_seconds": 20})
        settings = {"enabled": False, "duration_seconds": 30}
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "calibration.json")
            with patch.object(comms.config, "CALIBRATION_FILE", path):
                self.assertTrue(command({"cmd": "save_deadzones", "data": {
                    "x": 0, "y": 0, "coasting": settings,
                }})["ok"])
                self.assertEqual(calibration.Calibration.load(path).coasting(), settings)
                self.assertTrue(command({"cmd": "save_deadzones", "data": {
                    "x": 0, "y": 0,
                }})["ok"])
                for bad in (None, {}, {"enabled": 1, "duration_seconds": 20},
                            {"enabled": True, "duration_seconds": True},
                            {"enabled": True, "duration_seconds": 0},
                            {"enabled": True, "duration_seconds": 3601}):
                    with self.subTest(value=bad):
                        self.assertFalse(command({"cmd": "save_deadzones", "data": {
                            "x": 0, "y": 0, "coasting": bad,
                        }})["ok"])
                        self.assertFalse(command({"cmd": "set_calibration", "data": {
                            "coasting": bad,
                        }})["ok"])
                        self.assertEqual(calibration.Calibration.load(path).coasting(), settings)
                        self.assertEqual(stored.coasting(), settings)
                for seconds in (1, 3600):
                    with self.subTest(seconds=seconds):
                        boundary = {"enabled": True, "duration_seconds": seconds}
                        self.assertTrue(command({"cmd": "save_deadzones", "data": {
                            "x": 0, "y": 0, "coasting": boundary,
                        }})["ok"])
                        self.assertEqual(command({"cmd": "get_deadzones"})["coasting"], boundary)
                        self.assertEqual(calibration.Calibration.load(path).coasting(), boundary)

    def test_movement_rates_persist_validate_and_default(self):
        stored = calibration.Calibration()
        link = comms.CompanionLink.__new__(comms.CompanionLink)

        def command(message):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                link._handle(json.dumps(message), stored, Mock())
            return json.loads(output.getvalue())

        self.assertEqual(command({"cmd": "get_deadzones"})["movement_rates"],
                         {"acceleration": 100, "deceleration": 100})
        rates = {"acceleration": 50, "deceleration": 200}
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "calibration.json")
            with patch.object(comms.config, "CALIBRATION_FILE", path):
                self.assertTrue(command({"cmd": "save_deadzones", "data": {
                    "x": 0, "y": 0, "movement_rates": rates,
                }})["ok"])
                self.assertEqual(calibration.Calibration.load(path).movement_rates(), rates)
                self.assertTrue(command({"cmd": "save_deadzones", "data": {
                    "x": 0, "y": 0,
                }})["ok"])
                self.assertEqual(calibration.Calibration.load(path).movement_rates(), rates)
                for bad in (None, {}, {"acceleration": True, "deceleration": 100},
                            {"acceleration": 1, "deceleration": 501},
                            {"acceleration": 0, "deceleration": 100}):
                    with self.subTest(value=bad):
                        self.assertFalse(command({"cmd": "save_deadzones", "data": {
                            "x": 0, "y": 0, "movement_rates": bad,
                        }})["ok"])
                        self.assertFalse(command({"cmd": "set_calibration", "data": {
                            "movement_rates": bad,
                        }})["ok"])
                        self.assertEqual(calibration.Calibration.load(path).movement_rates(), rates)
                limits = {"acceleration": 1, "deceleration": 500}
                self.assertTrue(command({"cmd": "save_deadzones", "data": {
                    "x": 0, "y": 0, "movement_rates": limits,
                }})["ok"])
                self.assertEqual(calibration.Calibration.load(path).movement_rates(), limits)

    def test_gallop_setting_defaults_persists_and_rejects_invalid_values(self):
        stored = calibration.Calibration()
        link = comms.CompanionLink.__new__(comms.CompanionLink)

        def command(message):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                link._handle(json.dumps(message), stored, Mock())
            return json.loads(output.getvalue())

        self.assertFalse(command({"cmd": "get_deadzones"})["gallop_enabled"])
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "calibration.json")
            with patch.object(comms.config, "CALIBRATION_FILE", path):
                self.assertTrue(command({"cmd": "save_deadzones", "data": {
                    "x": 0, "y": 0, "gallop_enabled": True,
                }})["ok"])
                self.assertTrue(calibration.Calibration.load(path).gallop_enabled())
                for bad in (0, 1, None, "true"):
                    with self.subTest(value=bad):
                        self.assertFalse(command({"cmd": "save_deadzones", "data": {
                            "x": 0, "y": 0, "gallop_enabled": bad,
                        }})["ok"])
                        self.assertFalse(command({"cmd": "set_calibration", "data": {
                            "gallop_enabled": bad,
                        }})["ok"])
                        self.assertTrue(calibration.Calibration.load(path).gallop_enabled())
                self.assertTrue(command({"cmd": "get_deadzones"})["gallop_enabled"])
                self.assertTrue(command({"cmd": "save_deadzones", "data": {
                    "x": 0, "y": 0, "gallop_enabled": False,
                }})["ok"])
                self.assertFalse(calibration.Calibration.load(path).gallop_enabled())

    def test_rumble_gain_defaults_persists_and_validates_protocol(self):
        stored = calibration.Calibration()
        link = comms.CompanionLink.__new__(comms.CompanionLink)

        def command(message):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                link._handle(json.dumps(message), stored, Mock())
            return json.loads(output.getvalue())

        self.assertEqual(stored.rumble_gain(), 100)
        self.assertEqual(command({"cmd": "get_deadzones", "id": 1})["rumble_gain"], 100)
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "calibration.json")
            with patch.object(comms.config, "CALIBRATION_FILE", path):
                result = command({"cmd": "save_deadzones", "id": 2,
                                  "data": {"x": 0, "y": 0, "rumble_gain": 500}})
                self.assertTrue(result["ok"])
                self.assertEqual(calibration.Calibration.load(path).rumble_gain(), 500)
                self.assertEqual(command({"cmd": "get_deadzones", "id": 3})["rumble_gain"], 500)
                for bad in (True, -1, 501, "200", None):
                    with self.subTest(value=bad):
                        result = command({"cmd": "save_deadzones", "id": 4,
                                          "data": {"x": 0, "y": 0, "rumble_gain": bad}})
                        self.assertFalse(result["ok"])
                        self.assertEqual(calibration.Calibration.load(path).rumble_gain(), 500)
                        result = command({"cmd": "set_calibration", "data": {"rumble_gain": bad}})
                        self.assertFalse(result["ok"])
                self.assertEqual(stored.rumble_gain(), 500)

    def test_rumble_limit_defaults_persists_and_rejects_invalid_values(self):
        stored = calibration.Calibration()
        self.assertEqual(stored.rumble_limit(), 0)
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "calibration.json")
            stored.save_deadzones({"x": 0, "y": 0, "rumble_limit": 60}, path)
            self.assertEqual(calibration.Calibration.load(path).rumble_limit(), 60)
            for value in (True, -1, 101, "50", None):
                with self.subTest(value=value), self.assertRaises(ValueError):
                    stored.save_deadzones({"x": 0, "y": 0, "rumble_limit": value}, path)
            self.assertEqual(calibration.Calibration.load(path).rumble_limit(), 60)

    def test_enabled_inputs_protocol_validation_and_persistence(self):
        stored = calibration.Calibration()
        link = comms.CompanionLink.__new__(comms.CompanionLink)

        def command(message):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                link._handle(json.dumps(message), stored, Mock())
            return json.loads(output.getvalue())

        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "calibration.json")
            with patch.object(comms.config, "CALIBRATION_FILE", path):
                self.assertEqual(command({"cmd": "get_deadzones"})["enabled_inputs"],
                                 {"reins": True, "stirrup": True})
                settings = {"reins": False, "stirrup": True}
                self.assertTrue(command({"cmd": "save_deadzones", "data": {
                    "x": 0, "y": 0, "enabled_inputs": settings,
                }})["ok"])
                self.assertEqual(calibration.Calibration.load(path).enabled_inputs(), settings)
                self.assertTrue(command({"cmd": "save_deadzones", "data": {"x": 1, "y": 2}})["ok"])
                self.assertEqual(command({"cmd": "get_deadzones"})["enabled_inputs"], settings)
                for bad in (None, {}, {"reins": 0, "stirrup": True},
                            {"reins": True, "stirrup": True, "other": True}):
                    with self.subTest(value=bad):
                        self.assertFalse(command({"cmd": "save_deadzones", "data": {
                            "x": 0, "y": 0, "enabled_inputs": bad,
                        }})["ok"])
                        self.assertFalse(command({"cmd": "set_calibration", "data": {
                            "enabled_inputs": bad,
                        }})["ok"])
                with patch.object(calibration.Calibration, "save", side_effect=OSError("disk full")):
                    self.assertFalse(command({"cmd": "save_deadzones", "data": {
                        "x": 0, "y": 0, "enabled_inputs": {"reins": True, "stirrup": False},
                    }})["ok"])
                self.assertEqual(stored.enabled_inputs(), settings)
                self.assertEqual(calibration.Calibration.load(path).enabled_inputs(), settings)

    def test_deadzone_boundaries_scaling_endpoints_and_independent_axes(self):
        stored = calibration.Calibration({"deadzones": {"x": 10, "y": 0}})
        cases = (
            (0, 0), (16384, 18204), (29492, 32768), (32768, 32768),
            (36044, 32768), (49151, 47330), (65535, 65535),
        )
        for raw_x, expected_x in cases:
            with self.subTest(raw_x=raw_x):
                raw = state(x=raw_x, y=1234, a=True)
                result = stored.apply(raw)
                self.assertEqual(result["x"], expected_x)
                self.assertEqual(result["y"], 1234)
                self.assertTrue(result["button_a"])
                self.assertEqual(raw["x"], raw_x)
        stored.data["deadzones"] = {"x": 0, "y": 99}
        self.assertEqual(stored.apply(state(1234, 0))["y"], 0)
        self.assertEqual(stored.apply(state(1234, 65535))["y"], 65535)
        self.assertEqual(stored.apply(state(1234, 32768))["y"], 32768)

    def test_missing_deadzones_preserve_legacy_behavior(self):
        stored = calibration.Calibration()
        raw = state(12345, 54321, True)
        self.assertEqual(stored.deadzones(), {"x": 0, "y": 0, "yaw": 0})
        self.assertEqual(stored.apply(raw), raw)

    def test_yaw_deadzone_is_independent_and_preserved_for_legacy_clients(self):
        reins = {"left": {"zero": 10, "medium": 20},
                 "right": {"zero": 30, "medium": 40}}
        stirrups = {"left": {"zero": 50, "medium": 60}}
        stored = calibration.Calibration({"reins": reins, "stirrups": stirrups,
                                          "deadzones": {"x": 10, "y": 20}})
        self.assertEqual(stored.deadzones(), {"x": 10, "y": 20, "yaw": 0})
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "calibration.json")
            stored.save_deadzones({"x": 0, "y": 20, "yaw": 10}, path)
            raw = state(x=34000, y=1234, yaw=34000)
            result = stored.apply(raw)
            self.assertEqual(result["x"], 34000)
            self.assertEqual(result["yaw"], 32768)
            self.assertEqual(stored.apply(state(yaw=0))["yaw"], 0)
            self.assertEqual(stored.apply(state(yaw=65535))["yaw"], 65535)
            stored.save_deadzones({"x": 5, "y": 15}, path)
            loaded = calibration.Calibration.load(path)
            self.assertEqual(loaded.deadzones(), {"x": 5, "y": 15, "yaw": 10})
            self.assertEqual(loaded.rein_calibration(), reins)
            self.assertEqual(loaded.stirrup_calibration(), stirrups["left"])
            for bad in (-1, 100, True, 2.5, None):
                with self.subTest(yaw=bad), self.assertRaises(ValueError):
                    stored.save_deadzones({"x": 0, "y": 0, "yaw": bad}, path)
            self.assertEqual(calibration.Calibration.load(path).deadzones(),
                             {"x": 5, "y": 15, "yaw": 10})

    def test_rein_axis_validation_persistence_and_legacy_saves(self):
        stored = calibration.Calibration({"deadzones": {"x": 2, "y": 3},
                                          "stirrups": {"left": {"zero": 5, "medium": 10}}})
        self.assertEqual(stored.rein_axis(), "x")
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "calibration.json")
            stored.save_deadzones({"x": 2, "y": 3, "yaw": 4, "rein_axis": "yaw"}, path)
            stored.save_deadzones({"x": 5, "y": 6}, path)
            loaded = calibration.Calibration.load(path)
            self.assertEqual(loaded.rein_axis(), "yaw")
            self.assertEqual(loaded.deadzones(), {"x": 5, "y": 6, "yaw": 4})
            self.assertEqual(loaded.stirrup_calibration(), {"zero": 5, "medium": 10})
            for bad in (None, "z", "", True, [], {}):
                with self.subTest(value=bad), self.assertRaises(ValueError):
                    stored.save_deadzones({"x": 0, "y": 0, "rein_axis": bad}, path)
            with patch.object(calibration.Calibration, "save", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    stored.save_deadzones({"x": 0, "y": 0, "rein_axis": "x"}, path)
            self.assertEqual(stored.rein_axis(), "yaw")
            self.assertEqual(calibration.Calibration.load(path).rein_axis(), "yaw")

    def test_stirrup_button_protocol_persists_and_preserves_legacy_settings(self):
        stored = calibration.Calibration({
            "reins": {"left": {"zero": 10, "medium": 20},
                      "right": {"zero": 30, "medium": 40}},
            "stirrups": {"left": {"zero": 5, "medium": 10}},
            "deadzones": {"x": 2, "y": 3, "yaw": 4}, "rein_axis": "yaw",
        })
        link = comms.CompanionLink.__new__(comms.CompanionLink)

        def command(message):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                link._handle(json.dumps(message), stored, Mock())
            return json.loads(output.getvalue())

        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "calibration.json")
            with patch.object(comms.config, "CALIBRATION_FILE", path):
                self.assertEqual(command({"cmd": "get_deadzones", "id": 1})["stirrup_button"], "a")
                for name in ("a", "b", "x", "y"):
                    response = command({"cmd": "save_deadzones", "id": 2,
                                        "data": {"x": 2, "y": 3, "yaw": 4,
                                                 "rein_axis": "yaw", "stirrup_button": name}})
                    self.assertTrue(response["ok"])
                    self.assertEqual(calibration.Calibration.load(path).stirrup_button(), name)
                    self.assertEqual(command({"cmd": "get_deadzones", "id": 3})["stirrup_button"],
                                     name)
                response = command({"cmd": "save_deadzones", "id": 4, "data": {"x": 5, "y": 6}})
                self.assertTrue(response["ok"])
                loaded = calibration.Calibration.load(path)
                self.assertEqual(loaded.stirrup_button(), "y")
                self.assertEqual(loaded.rein_axis(), "yaw")
                self.assertEqual(loaded.deadzones(), {"x": 5, "y": 6, "yaw": 4})
                self.assertEqual(loaded.rein_calibration(), stored.rein_calibration())
                self.assertEqual(loaded.stirrup_calibration(), stored.stirrup_calibration())
                for bad in (None, "z", "", True, [], {}):
                    with self.subTest(value=bad):
                        result = command({"cmd": "save_deadzones", "id": 5,
                                          "data": {"x": 0, "y": 0, "stirrup_button": bad}})
                        self.assertFalse(result["ok"])
                with patch.object(calibration.Calibration, "save", side_effect=OSError("disk full")):
                    result = command({"cmd": "save_deadzones", "id": 6,
                                      "data": {"x": 0, "y": 0, "stirrup_button": "a"}})
                self.assertFalse(result["ok"])
                self.assertEqual(stored.stirrup_button(), "y")
                self.assertEqual(calibration.Calibration.load(path).stirrup_button(), "y")

    def test_save_deadzones_validates_persists_and_preserves_reins(self):
        reins = {"left": {"zero": 10, "medium": 20},
                 "right": {"zero": 30, "medium": 40}}
        stored = calibration.Calibration({"reins": reins})
        link = comms.CompanionLink.__new__(comms.CompanionLink)
        sensor = Mock()

        def command(message):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                link._handle(json.dumps(message), stored, sensor)
            return json.loads(output.getvalue())

        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "calibration.json")
            with patch.object(comms.config, "CALIBRATION_FILE", path):
                self.assertEqual(command({"cmd": "get_deadzones", "id": 1}), {
                    "cmd": "get_deadzones", "id": 1, "ok": True,
                    "deadzones": {"x": 0, "y": 0, "yaw": 0},
                    "rein_axis": "x",
                    "stirrup_button": "a",
                    "enabled_inputs": {"reins": True, "stirrup": True},
                    "rumble_limit": 0,
                    "rumble_gain": 100,
                    "gallop_enabled": False,
                    "movement_rates": {"acceleration": 100, "deceleration": 100},
                    "coasting": {"enabled": True, "duration_seconds": 20},
                    "inactivity_timeout": 30,
                })
                self.assertEqual(command({
                    "cmd": "save_deadzones", "id": 2, "data": {"x": 10, "y": 25},
                }), {"cmd": "save_deadzones", "id": 2, "ok": True})
                loaded = calibration.Calibration.load(path)
                self.assertEqual(loaded.deadzones(), {"x": 10, "y": 25, "yaw": 0})
                self.assertEqual(loaded.rein_calibration(), reins)
                self.assertEqual(stored.apply(state(32768, 32768 + 8191))["y"], 32768)
                self.assertEqual(
                    struct.unpack("<HHHHHB", hid_report.pack_report(stored.apply(
                        state(29492, 40959, a=True)
                    ))), (32768, 32768, 32768, 32768, 32768, 1),
                )
                for bad in (-1, 100, True, 2.5, None):
                    with self.subTest(value=bad):
                        result = command({"cmd": "save_deadzones", "id": 3,
                                          "data": {"x": bad, "y": 0}})
                        self.assertFalse(result["ok"])
                        self.assertEqual(stored.deadzones(), {"x": 10, "y": 25, "yaw": 0})
                self.assertEqual(calibration.Calibration.load(path).deadzones(),
                                 {"x": 10, "y": 25, "yaw": 0})
                with patch.object(calibration.Calibration, "save", side_effect=OSError("disk full")):
                    result = command({"cmd": "save_deadzones", "id": 4,
                                      "data": {"x": 0, "y": 0}})
                self.assertFalse(result["ok"])
                self.assertIn("disk full", result["error"])
                self.assertEqual(stored.deadzones(), {"x": 10, "y": 25, "yaw": 0})


if __name__ == "__main__":
    unittest.main()
