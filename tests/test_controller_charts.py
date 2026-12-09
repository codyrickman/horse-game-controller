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
from companion_app.live_view import LiveViewPanel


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
            {"raw": {"x": 12, "button_bootsel": False}, "cal": {"x": 12}},
            {"ok": True, "calibration": calibration},
            {"raw": {"x": 34, "button_bootsel": True}, "cal": {"x": 34}},
        ]
        with patch("companion_app.app.SerialLink", return_value=link):
            app = App()
        app.root.withdraw()
        try:
            link.connected = True
            app._connect()
            self.assertTrue(app.live.streaming)
            link.send.assert_called_with({"cmd": "stream", "enable": True})
            app.calibration._read()
            app.root.after_cancel(app._poll_timer)
            app._poll()
            link.read_messages.assert_called_once()
            self.assertEqual(app.live.charts.state.buttons, {"button_bootsel": True})
            self.assertEqual(app.live.charts.state.axes["x"].samples[-1], (34.0, 34.0))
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
            app.live.update_snapshot({"button_bootsel": True}, {})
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


if __name__ == "__main__":
    unittest.main()
