"""Checks for dynamic controller charts using the firmware stream shape."""

import json
from pathlib import Path
import sys
import tkinter as tk
import unittest
from unittest.mock import Mock, patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "companion/src"))

from companion_app.charts import ControllerChartsPanel, ControllerState, HISTORY_LENGTH
from companion_app.app import App
from companion_app.calibration import CalibrationPanel, calibrate_stirrup_taps
from companion_app.deadzone import DeadzonePanel
from companion_app.live_view import LiveViewPanel


class StirrupTapCalibrationTests(unittest.TestCase):
    def test_five_taps_calibrate_both_polarities_and_thresholds(self):
        samples = [[1000, -1000]]
        for _ in range(5):
            samples.extend([[1100, -1200], [1000, -1000]])
        self.assertEqual(calibrate_stirrup_taps({"left": 1000, "right": -1000}, samples), {
            "left": {"zero": 1000, "medium": 1100},
            "right": {"zero": -1000, "medium": -1200},
            "thresholds": {"press": 16384, "release": 8192},
        })

    def test_threshold_uses_combined_peak_not_sum_of_separate_peaks(self):
        samples = [[0, 0]]
        for _ in range(5):
            samples.extend([[100, 0], [0, -100], [0, 0]])
        result = calibrate_stirrup_taps({"left": 0, "right": 0}, samples)
        self.assertEqual(result["thresholds"], {"press": 8192, "release": 4096})

    def test_rejects_bad_recordings(self):
        neutral = {"left": 0, "right": 0}
        cases = (
            [[0, 0], [100, 100], [0, 0]] * 4,
            [[0, 0], [100, 0], [0, 0]] * 5,
            [[0, 0], [100, 100], [0, 0]] * 4 + [[-100, 100], [0, 0]],
            [[0, 0], [100, True], [0, 0]],
            [[0, 0], [100, 100]],
        )
        for samples in cases:
            with self.subTest(samples=samples), self.assertRaises(ValueError):
                calibrate_stirrup_taps(neutral, samples)


class ControllerStateTests(unittest.TestCase):
    def test_discovers_arbitrary_axes_and_boolean_or_numeric_buttons(self):
        state = ControllerState()
        state.update(
            {"steering": 32768, "brake": 0.5, "button_extra": 1, "hat_pressed": False},
            {"steering": 0.0, "new_axis": -0.25},
        )
        self.assertEqual(set(state.axes), {"steering", "brake", "new_axis"})
        self.assertEqual(state.buttons, {"button_extra": True, "hat_pressed": False})
        self.assertEqual(state.axes["new_axis"].samples[-1], (None, -0.25))
        self.assertEqual(state.axes["steering"].samples[-1], (32768.0, 0.0))

    def test_adds_removes_and_changes_control_types_without_stale_history(self):
        state = ControllerState()
        state.update({"axis": 10, "removed": 2}, {})
        state.update({"axis": True, "added": 3}, {})
        self.assertEqual(set(state.axes), {"added"})
        self.assertEqual(state.buttons, {"axis": True})
        state.update({"axis": 20}, {})
        self.assertEqual(list(state.axes["axis"].samples), [(20.0, None)])
        self.assertEqual(state.buttons, {})

    def test_history_is_bounded_and_channels_have_independent_observed_ranges(self):
        state = ControllerState()
        for index in range(HISTORY_LENGTH + 10):
            state.update({"axis": index * 1000}, {"axis": index / 100})
        axis = state.axes["axis"]
        self.assertEqual(len(axis.samples), HISTORY_LENGTH)
        self.assertEqual(axis.samples[0], (10000.0, 0.1))
        self.assertEqual(axis.bounds(0), (10000.0, 129000.0))
        self.assertEqual(axis.bounds(1), (0.1, 1.29))
        self.assertAlmostEqual(axis.position(10000, 0), 0)
        self.assertAlmostEqual(axis.position(1.29, 1), 1)

    def test_constant_and_extreme_finite_ranges_can_be_plotted(self):
        state = ControllerState()
        state.update({"axis": 7}, {})
        self.assertEqual(state.axes["axis"].position(7, 0), 0.5)
        for low, high in ((-1e308, 1e308), (0.0, 5e-324)):
            with self.subTest(low=low, high=high):
                state = ControllerState()
                state.update({"axis": low}, {})
                state.update({"axis": high}, {})
                self.assertEqual(state.axes["axis"].position(low, 0), 0)
                self.assertEqual(state.axes["axis"].position(high, 0), 1)

    def test_reports_unsupported_fields_without_losing_valid_channel(self):
        state = ControllerState()
        state.update(
            {"nested": {}, "nan": float("nan"), "axis": float("inf"), "huge": 10**400},
            {"axis": 0.25},
        )
        self.assertEqual(set(state.axes), {"axis"})
        self.assertEqual(state.axes["axis"].samples[-1], (None, 0.25))
        self.assertEqual(set(state.unsupported), {"nested", "nan", "axis", "huge"})


class ControllerChartWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.root = tk.Tk()
        except tk.TclError as error:
            raise unittest.SkipTest(f"Tk display unavailable: {error}") from error
        cls.root.withdraw()

    @classmethod
    def tearDownClass(cls):
        cls.root.destroy()

    def test_renders_dynamic_controls_and_xy_selection_and_clears(self):
        panel = ControllerChartsPanel(self.root)
        try:
            panel.update_snapshot({"new_x": 0, "new_y": 100, "button_c": False}, {})
            panel.update_snapshot({"new_x": 100, "new_y": 0, "button_c": True}, {})
            self.assertEqual(tuple(panel.selectors[0]["values"]), ("new_x", "new_y"))
            self.assertEqual((panel.x_axis.get(), panel.y_axis.get()), ("new_x", "new_y"))
            self.assertTrue(panel.canvas.find_all())
            text = " ".join(
                panel.canvas.itemcget(item, "text")
                for item in panel.canvas.find_all()
                if panel.canvas.type(item) == "text"
            )
            self.assertIn("button_c: Pressed", text)
            self.assertIn("XY: new_x / new_y", text)
            panel.update_snapshot({"third_axis": 0.5}, {})
            self.assertEqual(tuple(panel.selectors[0]["values"]), ("third_axis",))
            panel.clear()
            self.assertEqual(panel.state.axes, {})
            self.assertEqual(panel.state.buttons, {})
            self.assertEqual(tuple(panel.selectors[0]["values"]), ())
        finally:
            panel.destroy()

    def test_live_view_updates_table_and_charts_without_reading_serial(self):
        link = Mock()
        link.connected = True
        panel = LiveViewPanel(self.root, link)
        try:
            panel.update_snapshot({"new_axis": 42, "button_z": True}, {"new_axis": 0.5})
            link.read_messages.assert_not_called()
            self.assertEqual(len(panel.tree.get_children()), 2)
            self.assertEqual(panel.charts.state.axes["new_axis"].samples[-1], (42.0, 0.5))
            self.assertEqual(panel.charts.state.buttons, {"button_z": True})
        finally:
            panel.destroy()

    def test_app_starts_streaming_and_routes_calibration_without_losing_latest_buttons(self):
        link = Mock()
        link.connected = False
        link.list_ports.return_value = ["/dev/ttyACM0"]
        link.connect.return_value = True
        link.send.return_value = True
        calibration = {"x": {"min": 0, "center": 32768, "max": 65535}}
        link.read_messages.return_value = [
            {"ok": True},
            {"cmd": "get_deadzones", "id": 1, "ok": True,
             "deadzones": {"x": 10, "y": 5, "yaw": 3}, "rein_axis": "x",
             "stirrup_button": "a", "enabled_inputs": {"reins": True, "stirrup": True},
             "rumble_limit": 0, "rumble_gain": 100},
            {"raw": {"x": 12, "button_a": False}, "cal": {"x": 12}},
            {"ok": True, "calibration": calibration},
            {"raw": {"x": 34, "button_a": True}, "cal": {"x": 34}},
        ]
        with patch("companion_app.app.SerialLink", return_value=link):
            app = App()
        app.root.withdraw()
        try:
            link.connected = True
            app._connect()
            self.assertTrue(app.live.streaming)
            link.send.assert_any_call({"cmd": "stream", "enable": True})
            link.send.assert_called_with({"cmd": "get_deadzones", "id": 1})
            app.calibration._read()
            app.root.after_cancel(app._poll_timer)
            app._poll()
            link.read_messages.assert_called_once()
            self.assertEqual(app.live.charts.state.buttons, {"button_a": True})
            self.assertEqual(app.live.charts.state.axes["x"].samples[-1], (34.0, 34.0))
            self.assertEqual(app.deadzone.values["x"].get(), 10)
            self.assertEqual(app.deadzone.readings["x"].cget("text"),
                             "Raw: 34   Controller: 34")
            self.assertEqual(
                json.loads(app.calibration.editor.get("1.0", tk.END)), calibration
            )
            self.assertIsNone(app.calibration._read_timeout)
        finally:
            app._close()

    def test_app_surfaces_disconnect_and_clears_stale_button_values(self):
        import serial

        link = Mock()
        link.connected = False
        link.list_ports.return_value = ["/dev/ttyACM0"]
        link.connect.return_value = True
        link.send.return_value = True
        with patch("companion_app.app.SerialLink", return_value=link):
            app = App()
        app.root.withdraw()
        try:
            link.connected = True
            app._connect()
            app.live.update_snapshot({"button_a": True}, {})
            link.read_messages.side_effect = serial.SerialException("Device unplugged")
            app.root.after_cancel(app._poll_timer)
            with self.assertLogs("companion_app.app", level="ERROR"):
                app._poll()
            self.assertIn("Device unplugged", app.status.get())
            self.assertFalse(app.live.streaming)
            self.assertEqual(app.live.charts.state.buttons, {})
            self.assertEqual(app.live.tree.get_children(), ())
        finally:
            app._close()

    def test_rein_calibration_captures_saves_and_restarts(self):
        link = Mock()
        link.connected = True
        link.send.return_value = True
        on_restart = Mock()
        panel = CalibrationPanel(self.root, link, on_restart)
        try:
            panel._rein_action()
            self.assertEqual(link.send.call_args.args[0], {"cmd": "capture_reins", "id": 1})
            panel.handle_message({"cmd": "capture_reins", "id": 99, "ok": True,
                                  "readings": {"left": 1, "right": 2}})
            self.assertEqual(panel._rein_stage, 0)
            panel.handle_message({"cmd": "capture_reins", "id": 1, "ok": True,
                                  "readings": {"left": 100, "right": -100}})
            panel._rein_action()
            panel.handle_message({"cmd": "capture_reins", "id": 2, "ok": True,
                                  "readings": {"left": -400, "right": -100}})
            panel._rein_action()
            panel.handle_message({"cmd": "capture_reins", "id": 3, "ok": True,
                                  "readings": {"left": -900, "right": -100}})
            panel._rein_action()
            panel.handle_message({"cmd": "capture_reins", "id": 4, "ok": True,
                                  "readings": {"left": 100, "right": 900}})
            panel._rein_action()
            panel.handle_message({"cmd": "capture_reins", "id": 5, "ok": True,
                                  "readings": {"left": 100, "right": 1900}})
            self.assertEqual(panel._rein_stage, 5)
            panel._rein_action()
            self.assertEqual(link.send.call_args.args[0], {
                "cmd": "save_reins", "id": 6,
                "data": {"left": {"zero": 100, "medium": -400, "max": -900},
                         "right": {"zero": -100, "medium": 900, "max": 1900}},
            })
            panel.handle_message({"cmd": "save_reins", "id": 6, "ok": True})
            self.assertEqual(link.send.call_args.args[0], {"cmd": "reset_controller", "id": 7})
            panel.handle_message({"cmd": "reset_controller", "id": 7, "ok": True})
            on_restart.assert_called_once_with()
            self.assertEqual(panel._rein_stage, 0)
            self.assertIn("Reconnect", panel.status.cget("text"))
        finally:
            panel.reset()
            panel.destroy()

    def test_rein_calibration_rejects_bad_readings_and_save_failure(self):
        link = Mock()
        link.connected = True
        link.send.return_value = True
        panel = CalibrationPanel(self.root, link)
        try:
            with patch("companion_app.calibration.messagebox.showerror") as error:
                panel._rein_action()
                panel.handle_message({"cmd": "capture_reins", "id": 1, "ok": False,
                                      "error": "Sensor not ready"})
                self.assertEqual(panel._rein_stage, 0)
                self.assertIn("Sensor not ready", error.call_args.args[1])
                panel._rein_action()
                panel.handle_message({"cmd": "capture_reins", "id": 2, "ok": True,
                                      "readings": {"left": 1, "right": 2}})
                panel._rein_action()
                panel.handle_message({"cmd": "capture_reins", "id": 3, "ok": True,
                                      "readings": {"left": 1, "right": 2}})
                self.assertEqual(panel._rein_stage, 1)
                self.assertIn("No change", error.call_args.args[1])
                panel._rein_action()
                panel.handle_message({"cmd": "capture_reins", "id": 4, "ok": True,
                                      "readings": {"left": 5, "right": 2}})
                panel._rein_action()
                panel.handle_message({"cmd": "capture_reins", "id": 5, "ok": True,
                                      "readings": {"left": 5, "right": 2}})
                self.assertEqual(panel._rein_stage, 2)
                self.assertIn("beyond medium", error.call_args.args[1])
                panel._rein_action()
                panel.handle_message({"cmd": "capture_reins", "id": 6, "ok": True,
                                      "readings": {"left": 9, "right": 2}})
                panel._rein_action()
                panel.handle_message({"cmd": "capture_reins", "id": 7, "ok": True,
                                      "readings": {"left": 1, "right": 7}})
                panel._rein_action()
                panel.handle_message({"cmd": "capture_reins", "id": 8, "ok": True,
                                      "readings": {"left": 1, "right": 12}})
                panel._rein_action()
                panel.handle_message({"cmd": "save_reins", "id": 9, "ok": False,
                                      "error": "disk full"})
                self.assertEqual(panel._rein_stage, 5)
                self.assertIn("disk full", error.call_args.args[1])
                self.assertEqual(link.send.call_args.args[0]["cmd"], "save_reins")
        finally:
            panel.reset()
            panel.destroy()

    def test_stirrup_calibration_captures_saves_and_restarts(self):
        link = Mock()
        link.connected = True
        link.send.return_value = True
        on_restart = Mock()
        panel = CalibrationPanel(self.root, link, on_restart)
        try:
            panel._stirrup_action()
            self.assertEqual(link.send.call_args.args[0], {"cmd": "capture_stirrups", "id": 1})
            self.assertEqual(str(panel.rein_button["state"]), "disabled")
            panel.handle_message({"cmd": "capture_stirrups", "id": 99,
                                  "ok": True, "readings": {"left": 99, "right": 99}})
            self.assertEqual(panel._stirrup_stage, 0)
            panel.handle_message({"cmd": "capture_stirrups", "id": 1,
                                  "ok": True, "readings": {"left": 500, "right": 100}})
            panel._stirrup_action()
            panel.handle_message({"cmd": "start_stirrup_capture", "id": 2, "ok": True})
            panel._stirrup_action()
            panel.handle_message({"cmd": "finish_stirrup_capture", "id": 3, "ok": True,
                                  "samples": [[500, 100], [-500, 1100]] * 5 + [[500, 100]]})
            panel._stirrup_action()
            self.assertEqual(link.send.call_args.args[0], {
                "cmd": "save_stirrups", "id": 4,
                "data": {
                    "left": {"zero": 500, "medium": -500},
                    "right": {"zero": 100, "medium": 1100},
                    "thresholds": {"press": 16384, "release": 8192},
                },
            })
            panel.handle_message({"cmd": "save_stirrups", "id": 4, "ok": True})
            self.assertEqual(link.send.call_args.args[0], {"cmd": "reset_controller", "id": 5})
            panel.handle_message({"cmd": "reset_controller", "id": 5, "ok": True})
            on_restart.assert_called_once_with()
            self.assertEqual(panel._stirrup_stage, 0)
        finally:
            panel.reset()
            panel.destroy()

    def test_stirrup_calibration_rejects_missing_no_change_and_failed_save(self):
        link = Mock()
        link.connected = True
        link.send.return_value = True
        panel = CalibrationPanel(self.root, link)
        try:
            with patch("companion_app.calibration.messagebox.showerror") as error:
                panel._stirrup_action()
                panel.handle_message({"cmd": "capture_stirrups", "id": 1,
                                      "ok": False, "error": "Sensor not ready"})
                self.assertEqual(panel._stirrup_stage, 0)
                self.assertEqual(error.call_args.args[0], "Stirrup calibration")
                panel._stirrup_action()
                panel.handle_message({"cmd": "capture_stirrups", "id": 2,
                                      "ok": True, "readings": {"left": 100, "right": 100}})
                panel._stirrup_action()
                panel.handle_message({"cmd": "start_stirrup_capture", "id": 3, "ok": True})
                panel._stirrup_action()
                panel.handle_message({"cmd": "finish_stirrup_capture", "id": 4,
                                      "ok": True, "samples": [[100, 100]]})
                self.assertEqual(panel._stirrup_stage, 1)
                self.assertIn("Both stirrups", error.call_args.args[1])
                panel._stirrup_action()
                panel.handle_message({"cmd": "start_stirrup_capture", "id": 5, "ok": True})
                panel._stirrup_action()
                panel.handle_message({"cmd": "finish_stirrup_capture", "id": 6, "ok": True,
                                      "samples": [[100, 100], [300, 300]] * 5 + [[100, 100]]})
                panel._stirrup_action()
                panel.handle_message({"cmd": "save_stirrups", "id": 7,
                                      "ok": False, "error": "disk full"})
                self.assertEqual(panel._stirrup_stage, 3)
                self.assertEqual(error.call_args.args[0], "Stirrup calibration")
                self.assertEqual(link.send.call_args.args[0]["cmd"], "save_stirrups")
        finally:
            panel.reset()
            panel.destroy()

    def test_rein_capture_timeout_ignores_late_response(self):
        link = Mock()
        link.connected = True
        link.send.return_value = True
        panel = CalibrationPanel(self.root, link)
        try:
            with patch("companion_app.calibration.messagebox.showerror") as error:
                panel._rein_action()
                panel._rein_failed()
                self.assertIn("did not respond", error.call_args.args[1])
                panel._rein_action()
                panel.handle_message({"cmd": "capture_reins", "id": 1, "ok": True,
                                      "readings": {"left": 1, "right": 2}})
                self.assertEqual(panel._rein_stage, 0)
                panel.handle_message({"cmd": "capture_reins", "id": 2, "ok": True,
                                      "readings": {"left": 3, "right": 4}})
                self.assertEqual(panel._rein_stage, 1)
        finally:
            panel.reset()
            panel.destroy()

    def test_app_displays_sensor_failures_and_disconnects_on_restart(self):
        link = Mock()
        link.connected = False
        link.list_ports.return_value = ["/dev/ttyACM0"]
        link.connect.return_value = True
        link.send.return_value = True
        with patch("companion_app.app.SerialLink", return_value=link):
            app = App()
        app.root.withdraw()
        try:
            link.connected = True
            app._connect()
            link.disconnect.reset_mock()
            app.root.after_cancel(app._poll_timer)
            link.read_messages.return_value = [
                {"event": "sensor_error", "pin": 2, "error": "GP2 failed"},
                {"event": "sensor_error", "pin": 4, "error": "GP4 failed"},
                {"event": "sensor_ready", "pin": 2},
                {"raw": {"x": 32768}, "cal": {"x": 32768}},
            ]
            with self.assertLogs("companion_app.app", level="ERROR"):
                app._poll()
            self.assertEqual(app.status.get(), "GP4 failed")
            app._controller_restarting()
            link.disconnect.assert_called_once_with()
            self.assertFalse(app._connection_active)
            self.assertIn("reconnect", app.status.get())
        finally:
            link.connected = False
            app._close()

    def test_deadzone_visual_load_preview_save_and_reload(self):
        link = Mock()
        link.connected = True
        link.send.return_value = True
        panel = DeadzonePanel(self.root, link)
        panel.pack(fill=tk.BOTH, expand=True)
        try:
            panel.load()
            self.assertEqual(link.send.call_args.args[0], {"cmd": "get_deadzones", "id": 1})
            panel.handle_message({"cmd": "get_deadzones", "id": 99, "ok": True,
                                  "deadzones": {"x": 0, "y": 0}})
            self.assertFalse(panel._loaded)
            panel.handle_message({"cmd": "get_deadzones", "id": 1, "ok": True,
                                  "deadzones": {"x": 10, "y": 20, "yaw": 15},
                                  "rein_axis": "yaw", "stirrup_button": "y",
                                  "enabled_inputs": {"reins": True, "stirrup": False},
                                  "rumble_limit": 35, "rumble_gain": 100})
            self.root.update()
            self.assertEqual(panel.values["x"].get(), 10)
            self.assertEqual(panel.values["y"].get(), 20)
            self.assertEqual(panel.values["yaw"].get(), 15)
            self.assertEqual(panel.rein_axis.get(), "yaw")
            self.assertEqual(panel.stirrup_button.get(), "Y")
            self.assertFalse(panel.enabled_inputs["stirrup"].get())
            self.assertEqual(panel.rumble_limit.get(), "35")
            self.assertEqual(panel.rumble_gain.get(), "100")
            self.assertIn("Settings loaded.", panel.status.cget("text"))
            panel.update_snapshot({"x": 34000, "y": 1000, "yaw": 35000},
                                  {"x": 32768, "y": 0, "yaw": 32768})
            self.assertEqual(panel.readings["x"].cget("text"),
                             "Raw: 34000   Controller: 32768")
            self.assertEqual(panel.readings["yaw"].cget("text"),
                             "Raw: 35000   Controller: 32768")
            canvas = panel.canvases["x"]
            items = canvas.find_all()
            self.assertEqual(canvas.itemcget(items[1], "fill"), "#d9e7f2")
            self.assertEqual(canvas.itemcget(items[3], "fill"), "#2878b5")
            self.assertEqual(canvas.itemcget(items[4], "fill"), "#d26b20")
            shaded_before = canvas.coords(items[1])
            width = max(canvas.winfo_width() - 8, 24) - 8
            self.assertAlmostEqual(shaded_before[0], 8 + (32768 - 3276) * width / 65535)
            self.assertAlmostEqual(shaded_before[2], 8 + (32768 + 3276) * width / 65535)
            self.assertAlmostEqual(canvas.coords(items[3])[0], 8 + 34000 * width / 65535)
            panel.sliders["x"].set(25)
            panel.sliders["yaw"].set(30)
            panel.rein_axis.set("x")
            panel.stirrup_button.set("B")
            panel.enabled_inputs["reins"].set(False)
            panel.rumble_limit.set("65")
            panel.rumble_gain.set("200")
            self.root.update()
            self.assertIn("Unsaved", panel.status.cget("text"))
            shaded_after = canvas.coords(canvas.find_all()[1])
            self.assertLess(shaded_after[0], shaded_before[0])
            self.assertGreater(shaded_after[2], shaded_before[2])
            panel.save()
            self.assertEqual(link.send.call_args.args[0], {
                "cmd": "save_deadzones", "id": 2,
                "data": {"x": 25, "y": 20, "yaw": 30, "rein_axis": "x",
                         "stirrup_button": "b",
                         "enabled_inputs": {"reins": False, "stirrup": False},
                         "rumble_limit": 65, "rumble_gain": 200},
            })
            self.assertEqual(str(panel.save_button["state"]), "disabled")
            panel.handle_message({"cmd": "save_deadzones", "id": 2, "ok": True})
            self.assertIn("Settings saved.", panel.status.cget("text"))
            panel.load()
            panel.handle_message({"cmd": "get_deadzones", "id": 3, "ok": True,
                                  "deadzones": {"x": 25, "y": 20, "yaw": 30},
                                  "rein_axis": "x", "stirrup_button": "b",
                                  "enabled_inputs": {"reins": False, "stirrup": False},
                                  "rumble_limit": 65, "rumble_gain": 200})
            self.assertEqual(panel.values["x"].get(), 25)
            self.assertEqual(panel.values["yaw"].get(), 30)
            self.assertEqual(panel.stirrup_button.get(), "B")
            self.assertFalse(panel.enabled_inputs["reins"].get())
            self.assertEqual(panel.rumble_gain.get(), "200")
            panel.test_rumble()
            self.assertEqual(link.send.call_args.args[0],
                             {"cmd": "test_rumble", "id": 4, "data": {"level": 65}})
            panel.handle_message({"cmd": "test_rumble", "id": 4, "ok": True})
            self.assertIn("Motor test started.", panel.status.cget("text"))
        finally:
            panel.reset()
            panel.destroy()

    def test_deadzone_errors_timeouts_and_disconnect(self):
        link = Mock()
        link.connected = True
        link.send.return_value = True
        panel = DeadzonePanel(self.root, link)
        try:
            panel.load()
            panel.handle_message({"cmd": "get_deadzones", "id": 1, "ok": True,
                                  "deadzones": {"x": -1, "y": 0, "yaw": 0},
                                  "rein_axis": "x", "stirrup_button": "a"})
            self.assertIn("invalid", panel.status.cget("text"))
            self.assertFalse(panel._loaded)
            panel.load()
            panel.handle_message({"cmd": "get_deadzones", "id": 2, "ok": True,
                                  "deadzones": {"x": 0, "y": 0, "yaw": 0},
                                  "rein_axis": "x", "stirrup_button": "a",
                                  "enabled_inputs": {"reins": True, "stirrup": True},
                                  "rumble_limit": 0, "rumble_gain": 100})
            panel.save()
            panel._failed()
            self.assertIn("may have succeeded", panel.status.cget("text"))
            panel.handle_message({"cmd": "save_deadzones", "id": 3, "ok": True})
            self.assertIn("may have succeeded", panel.status.cget("text"))
            panel.save()
            panel.handle_message({"cmd": "save_deadzones", "id": 4, "ok": False,
                                  "error": "disk full"})
            self.assertEqual(panel.status.cget("text"), "disk full")
            link.connected = False
            panel.reset()
            self.assertEqual(str(panel.save_button["state"]), "disabled")
            self.assertEqual(str(panel.load_button["state"]), "disabled")
        finally:
            panel.reset()
            panel.destroy()

    def test_deadzone_rejects_older_firmware_without_yaw(self):
        link = Mock(connected=True)
        link.send.return_value = True
        panel = DeadzonePanel(self.root, link)
        try:
            panel.load()
            panel.handle_message({"cmd": "get_deadzones", "id": 1, "ok": True,
                                  "deadzones": {"x": 0, "y": 0}})
            self.assertFalse(panel._loaded)
            self.assertIn("update the firmware", panel.status.cget("text"))
            self.assertEqual(str(panel.save_button["state"]), "disabled")
        finally:
            panel.reset()
            panel.destroy()

    def test_rein_axis_rejects_missing_or_invalid_controller_setting(self):
        link = Mock(connected=True)
        link.send.return_value = True
        panel = DeadzonePanel(self.root, link)
        try:
            for index, value in enumerate((None, "invalid"), start=1):
                panel.load()
                message = {"cmd": "get_deadzones", "id": index, "ok": True,
                           "deadzones": {"x": 0, "y": 0, "yaw": 0}}
                if value is not None:
                    message["rein_axis"] = value
                panel.handle_message(message)
                self.assertFalse(panel._loaded)
                self.assertEqual(str(panel.save_button["state"]), "disabled")
                self.assertIn("update the firmware" if value is None else "invalid rein axis",
                              panel.status.cget("text"))
        finally:
            panel.reset()
            panel.destroy()

    def test_stirrup_button_rejects_missing_or_invalid_controller_setting(self):
        link = Mock(connected=True)
        link.send.return_value = True
        panel = DeadzonePanel(self.root, link)
        try:
            for index, value in enumerate((None, "invalid"), start=1):
                panel.load()
                message = {"cmd": "get_deadzones", "id": index, "ok": True,
                           "deadzones": {"x": 0, "y": 0, "yaw": 0}, "rein_axis": "x"}
                if value is not None:
                    message["stirrup_button"] = value
                panel.handle_message(message)
                self.assertFalse(panel._loaded)
                self.assertEqual(str(panel.save_button["state"]), "disabled")
                self.assertIn("update the firmware" if value is None else "invalid stirrup button",
                              panel.status.cget("text"))
        finally:
            panel.reset()
            panel.destroy()

    def test_input_settings_reject_missing_or_invalid_controller_setting(self):
        link = Mock(connected=True)
        link.send.return_value = True
        panel = DeadzonePanel(self.root, link)
        try:
            for index, value in enumerate((None, {}, {"reins": 1, "stirrup": False}), start=1):
                panel.load()
                message = {"cmd": "get_deadzones", "id": index, "ok": True,
                           "deadzones": {"x": 0, "y": 0, "yaw": 0},
                           "rein_axis": "x", "stirrup_button": "a"}
                if value is not None:
                    message["enabled_inputs"] = value
                panel.handle_message(message)
                self.assertFalse(panel._loaded)
                self.assertIn("update the firmware" if value is None else "invalid input settings",
                              panel.status.cget("text"))
        finally:
            panel.reset()
            panel.destroy()

    def test_rumble_settings_validate_input_and_report_test_failure(self):
        link = Mock(connected=True)
        link.send.return_value = True
        panel = DeadzonePanel(self.root, link)
        try:
            panel.load()
            panel.handle_message({"cmd": "get_deadzones", "id": 1, "ok": True,
                                  "deadzones": {"x": 0, "y": 0, "yaw": 0},
                                  "rein_axis": "x", "stirrup_button": "a",
                                  "enabled_inputs": {"reins": True, "stirrup": True},
                                  "rumble_limit": 0, "rumble_gain": 100})
            for value in ("-1", "101", "1.5", ""):
                panel.rumble_limit.set(value)
                panel.test_rumble()
                self.assertIn("whole number", panel.status.cget("text"))
                self.assertEqual(link.send.call_count, 1)
            panel.rumble_limit.set("30")
            for value in ("-1", "501", "1.5", ""):
                panel.rumble_gain.set(value)
                panel.save()
                self.assertIn("Rumble gain", panel.status.cget("text"))
                self.assertEqual(link.send.call_count, 1)
            panel.rumble_gain.set("100")
            panel.test_rumble()
            panel.handle_message({"cmd": "test_rumble", "id": 2, "ok": False,
                                  "error": "PWM failed"})
            self.assertEqual(panel.status.cget("text"), "PWM failed")
        finally:
            panel.reset()
            panel.destroy()

    def test_rumble_gain_rejects_missing_or_invalid_controller_setting(self):
        link = Mock(connected=True)
        link.send.return_value = True
        panel = DeadzonePanel(self.root, link)
        try:
            for index, value in enumerate((None, -1, 501, True), start=1):
                panel.load()
                message = {"cmd": "get_deadzones", "id": index, "ok": True,
                           "deadzones": {"x": 0, "y": 0, "yaw": 0},
                           "rein_axis": "x", "stirrup_button": "a",
                           "enabled_inputs": {"reins": True, "stirrup": True},
                           "rumble_limit": 50}
                if value is not None:
                    message["rumble_gain"] = value
                panel.handle_message(message)
                self.assertFalse(panel._loaded)
                self.assertIn("update the firmware" if value is None else "invalid rumble gain",
                              panel.status.cget("text"))
        finally:
            panel.reset()
            panel.destroy()

    def test_deadzone_controls_fit_default_window(self):
        link = Mock(connected=False)
        link.list_ports.return_value = []
        with patch("companion_app.app.SerialLink", return_value=link):
            app = App()
        try:
            app.deadzone.master.select(app.deadzone)
            app.root.update()
            root = app.root
            right = root.winfo_rootx() + root.winfo_width()
            bottom = root.winfo_rooty() + root.winfo_height()
            widgets = (*app.deadzone.sliders.values(), *app.deadzone.canvases.values(),
                       *app.deadzone.axis_buttons, *app.deadzone.input_checks,
                       app.deadzone.tap_select, app.deadzone.rumble_spin, app.deadzone.gain_spin,
                       app.deadzone.rumble_test,
                       *app.deadzone.readings.values(), app.deadzone.save_button,
                       app.deadzone.load_button, app.deadzone.status)
            for widget in widgets:
                with self.subTest(widget=widget):
                    self.assertTrue(widget.winfo_ismapped())
                    self.assertLessEqual(widget.winfo_rootx() + widget.winfo_width(), right)
                    self.assertLessEqual(widget.winfo_rooty() + widget.winfo_height(), bottom)
        finally:
            app._close()


if __name__ == "__main__":
    unittest.main()
