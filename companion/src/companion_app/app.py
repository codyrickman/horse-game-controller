"""Main application window (Tkinter, runs on Windows and Linux)."""

import logging
import tkinter as tk
from tkinter import ttk

import serial

from companion_app.calibration import CalibrationPanel
from companion_app.deadzone import DeadzonePanel
from companion_app.live_view import LiveViewPanel
from companion_app.serial_link import SerialLink

POLL_INTERVAL_MS = 50
LOGGER = logging.getLogger(__name__)


class App:
    """Top-level companion app: serial connection + tabbed UI."""

    def __init__(self) -> None:
        self.link = SerialLink()

        self.root = tk.Tk()
        self.root.title("Horse Game Controller Companion")
        self.root.geometry("640x480")
        self.status = tk.StringVar(value="Disconnected")
        self._connection_active = False
        self._device_error: str | None = None
        self._sensor_errors: dict[int, str] = {}

        self._build_toolbar()

        notebook = ttk.Notebook(self.root)
        notebook.pack(fill=tk.BOTH, expand=True)
        self.live = LiveViewPanel(notebook, self.link)
        self.calibration = CalibrationPanel(notebook, self.link, self._controller_restarting)
        self.deadzone = DeadzonePanel(notebook, self.link)
        notebook.add(self.live, text="Live Data")
        notebook.add(self.calibration, text="Calibration")
        notebook.add(self.deadzone, text="Controls")

        ttk.Label(self.root, textvariable=self.status, anchor=tk.W).pack(
            fill=tk.X, side=tk.BOTTOM
        )
        self.root.protocol("WM_DELETE_WINDOW", self._close)
        self._poll_timer = self.root.after(POLL_INTERVAL_MS, self._poll)

    def _build_toolbar(self) -> None:
        bar = ttk.Frame(self.root)
        bar.pack(fill=tk.X)

        ttk.Label(bar, text="Port:").pack(side=tk.LEFT, padx=(4, 2))
        self.port_var = tk.StringVar()
        self.port_combo = ttk.Combobox(bar, textvariable=self.port_var, width=24)
        self.port_combo.pack(side=tk.LEFT, padx=2)

        ttk.Button(bar, text="Refresh", command=self._refresh_ports).pack(
            side=tk.LEFT, padx=2
        )
        ttk.Button(bar, text="Connect", command=self._connect).pack(
            side=tk.LEFT, padx=2
        )
        ttk.Button(bar, text="Disconnect", command=self._disconnect).pack(
            side=tk.LEFT, padx=2
        )

        self._refresh_ports()

    def _refresh_ports(self) -> None:
        try:
            ports = self.link.list_ports()
        except OSError as error:
            LOGGER.exception("Serial device discovery failed")
            self.status.set("Serial device discovery failed: " + str(error))
            return
        self.port_combo["values"] = ports
        if not self._connection_active:
            if self.port_var.get() not in ports:
                self.port_var.set(ports[0] if len(ports) == 1 else "")
            self.status.set(
                "Select a controller." if ports
                else "No matching controller found. Refresh or enter its port manually."
            )

    def _connect(self) -> None:
        port = self.port_var.get().strip()
        if not port:
            self.status.set("Select a controller port first.")
            return
        if self.link.connected:
            self._disconnect()
        self.live.reset()
        self.calibration.reset()
        self.deadzone.reset()
        self._connection_active = False
        self._device_error = None
        self._sensor_errors.clear()
        if not self.link.connect(port):
            self.status.set(self.link.last_error or "Connection failed.")
            return
        self._connection_active = True
        self.live.reset(connected=True)
        if not self.live.set_streaming(True):
            self._connection_error(self.link.last_error or "Could not start streaming.")
            return
        self.deadzone.load()
        self.status.set(f"Connected to {port}; waiting for controller data.")

    def _disconnect(self) -> None:
        error = None
        if self.link.connected and not self.link.send({"cmd": "stream", "enable": False}):
            error = self.link.last_error
        self.link.disconnect()
        self._connection_active = False
        self._device_error = None
        self._sensor_errors.clear()
        self.live.reset()
        self.calibration.reset()
        self.deadzone.reset()
        self.status.set("Disconnected." if error is None else "Disconnected: " + error)

    def _connection_error(self, error: str) -> None:
        LOGGER.error("Controller connection failed: %s", error)
        self.link.disconnect()
        self._connection_active = False
        self._sensor_errors.clear()
        self.live.reset()
        self.calibration.reset()
        self.deadzone.reset()
        self.status.set(error)

    def _controller_restarting(self) -> None:
        self.link.disconnect()
        self._connection_active = False
        self._device_error = None
        self._sensor_errors.clear()
        self.live.reset()
        self.deadzone.reset()
        self.status.set("Controller restarting; reconnect when ready.")

    def _poll(self) -> None:
        try:
            if self.link.connected:
                latest = None
                for msg in self.link.read_messages():
                    self.calibration.handle_message(msg)
                    self.deadzone.handle_message(msg)
                    if not self._connection_active:
                        latest = None
                        break
                    if "raw" in msg:
                        raw, cal = msg["raw"], msg.get("cal", {})
                        if not isinstance(raw, dict) or not isinstance(cal, dict):
                            raise ValueError("Controller raw/cal fields must be JSON objects.")
                        latest = (raw, cal)
                    if msg.get("ok") is False:
                        self._device_error = "Controller error: " + str(msg.get("error", "Command failed"))
                        LOGGER.error(self._device_error)
                        self.status.set(self._device_error)
                    elif msg.get("ok") is True and msg.get("cmd") in (
                        "capture_reins", "save_reins", "capture_stirrups",
                        "start_stirrup_capture", "finish_stirrup_capture",
                        "save_stirrups", "reset_controller",
                        "get_deadzones", "save_deadzones", "test_rumble",
                    ):
                        self._device_error = None
                    if msg.get("event") == "sensor_error" and isinstance(msg.get("pin"), int):
                        error = str(msg.get("error", "Sensor error"))
                        self._sensor_errors[msg["pin"]] = error
                        LOGGER.error(error)
                        self.status.set(error)
                    elif msg.get("event") == "sensor_ready" and isinstance(msg.get("pin"), int):
                        self._sensor_errors.pop(msg["pin"], None)
                        self.status.set(
                            self._device_error or next(iter(self._sensor_errors.values()),
                                                       "Controller sensor ready.")
                        )
                if latest is not None:
                    self.live.update_snapshot(*latest)
                    self.deadzone.update_snapshot(*latest)
                    self.status.set(
                        self._device_error or next(iter(self._sensor_errors.values()),
                                                   f"Connected to {self.port_var.get()}; receiving data.")
                    )
            elif self._connection_active:
                self._connection_error(self.link.last_error or "Controller disconnected.")
        except (serial.SerialException, OSError, ValueError) as error:
            self._connection_error(str(error))
        self._poll_timer = self.root.after(POLL_INTERVAL_MS, self._poll)

    def _close(self) -> None:
        self.root.after_cancel(self._poll_timer)
        self._disconnect()
        self.root.destroy()

    def run(self) -> None:
        try:
            self.root.mainloop()
        finally:
            if self.link.connected:
                self.link.send({"cmd": "stream", "enable": False})
            self.link.disconnect()
