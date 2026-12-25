"""Main application window (Tkinter, runs on Windows and Linux)."""

import logging
from pathlib import Path
import queue
import sys
import threading
import tkinter as tk
from tkinter import messagebox, ttk

import serial

from companion_app.calibration import CalibrationPanel
from companion_app.deadzone import DeadzonePanel
from companion_app import firmware_update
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
        if sys.platform == "win32":
            try:
                self.root.iconbitmap(str(Path(__file__).with_name("horse-controller.ico")))
            except tk.TclError:
                LOGGER.warning("Could not load the Windows application icon", exc_info=True)
        self.root.geometry("640x480")
        self.status = tk.StringVar(value="Disconnected")
        self._connection_active = False
        self._connected_port: str | None = None
        self._device_error: str | None = None
        self._sensor_errors: dict[int, str] = {}
        self._update_dialog: tk.Toplevel | None = None
        self._update_phase: str | None = None
        self._update_timeout: str | None = None
        self._update_queue: queue.Queue = queue.Queue()
        self._update_request_id = 0

        self._build_toolbar()

        status_bar = ttk.Frame(self.root)
        status_bar.pack(fill=tk.X, side=tk.BOTTOM)
        self.copy_mapping_button = ttk.Button(
            status_bar, text="Copy Steam mapping", command=self._copy_steam_mapping
        )
        self.copy_mapping_button.pack(side=tk.RIGHT, padx=4)
        ttk.Label(status_bar, textvariable=self.status, anchor=tk.W).pack(
            fill=tk.X, side=tk.LEFT, expand=True
        )

        notebook = ttk.Notebook(self.root)
        notebook.pack(fill=tk.BOTH, expand=True)
        self.live = LiveViewPanel(notebook, self.link)
        self.calibration = CalibrationPanel(notebook, self.link, self._controller_restarting)
        self.deadzone = DeadzonePanel(notebook, self.link)
        notebook.add(self.live, text="Live Data")
        notebook.add(self.calibration, text="Calibration")
        notebook.add(self.deadzone, text="Controls")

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
        ttk.Button(bar, text="Firmware", command=self._check_firmware).pack(
            side=tk.LEFT, padx=2
        )

        self._refresh_ports()

    def _copy_steam_mapping(self) -> None:
        copied = self.deadzone.copy_steam_mapping()
        message = self.deadzone.status.cget("text")
        self.status.set(message)
        if not copied:
            messagebox.showerror("Steam mapping", message, parent=self.root)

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
        self._connected_port = port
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
        self._connected_port = None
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
        self._connected_port = None
        self._sensor_errors.clear()
        self.live.reset()
        self.calibration.reset()
        self.deadzone.reset()
        self.status.set(error)

    def _controller_restarting(self) -> None:
        self.link.disconnect()
        self._connection_active = False
        self._connected_port = None
        self._device_error = None
        self._sensor_errors.clear()
        self.live.reset()
        self.deadzone.reset()
        self.status.set("Controller restarting; reconnect when ready.")

    def _check_firmware(self) -> None:
        if self._update_dialog is not None:
            return
        if not self.link.connected or not self._connected_port:
            messagebox.showwarning("Firmware update", "Connect a controller first.", parent=self.root)
            return
        if (self.calibration._rein_pending is not None
                or self.calibration._stirrup_stage == 4
                or self.calibration._read_timeout is not None
                or self.deadzone._pending is not None):
            messagebox.showwarning("Firmware update", "Wait for the current controller operation to finish.",
                                   parent=self.root)
            return
        self._update_port = self._connected_port
        self._update_dialog = tk.Toplevel(self.root)
        self._update_dialog.title("Firmware update")
        self._update_dialog.transient(self.root)
        self._update_dialog.protocol("WM_DELETE_WINDOW", self._close)
        self._update_text = tk.StringVar(value="Reading controller version...")
        ttk.Label(self._update_dialog, textvariable=self._update_text, padding=20).pack()
        self._update_dialog.grab_set()
        self._update_request_id += 1
        self._update_phase = "version"
        if not self.link.send({"cmd": "get_version", "id": self._update_request_id}):
            self._update_error(self.link.last_error or "Could not request the firmware version.")
            return
        self._update_timeout = self.root.after(3000, self._version_timeout)

    def _version_timeout(self) -> None:
        self._update_timeout = None
        self._update_error("The controller did not respond to the version request.")

    def _handle_version_reply(self, msg: dict) -> bool:
        if self._update_phase != "version":
            return False
        legacy = msg.get("ok") is False and msg.get("error") == "unknown cmd" and "cmd" not in msg
        if not legacy and (msg.get("cmd"), msg.get("id")) != ("get_version", self._update_request_id):
            return False
        if self._update_timeout is not None:
            self.root.after_cancel(self._update_timeout)
            self._update_timeout = None
        if not legacy and msg.get("ok") is not True:
            self._update_error("Controller version request failed: " + str(msg.get("error", "unknown error")))
            return True
        version = None
        if not legacy and msg.get("version") != "development":
            version = msg.get("version")
            try:
                firmware_update.parse_version(version)
            except ValueError as error:
                self._update_error(str(error))
                return True
        self._installed_version = version
        self._start_update_worker("checking", "Checking GitHub releases...", firmware_update.latest_release)
        return True

    def _start_update_worker(self, phase: str, text: str, function, *args) -> None:
        self._update_phase = phase
        self._update_text.set(text)

        def run() -> None:
            try:
                result = function(*args)
            except Exception as error:
                LOGGER.exception("Firmware %s failed", phase)
                self._update_queue.put((phase, None, error))
            else:
                self._update_queue.put((phase, result, None))

        threading.Thread(target=run, daemon=True).start()
        self.root.after(100, self._update_worker_result)

    def _update_worker_result(self) -> None:
        try:
            phase, result, error = self._update_queue.get_nowait()
        except queue.Empty:
            self.root.after(100, self._update_worker_result)
            return
        if error is not None:
            self._update_error(str(error), partial=phase == "flashing")
            return
        if phase == "checking":
            self._update_release = result
            installed = self._installed_version
            if installed is not None and firmware_update.parse_version(installed) >= firmware_update.parse_version(result.version):
                self._finish_update()
                messagebox.showinfo("Firmware update", f"Firmware {installed} is up to date.",
                                    parent=self.root)
                return
            version_text = (f"Installed version: {installed}." if installed else
                            "Installed version is unknown; this could be older or newer.")
            confirmed = messagebox.askyesno(
                "Install firmware",
                f"{version_text}\nAvailable version: {result.version}.\n\n"
                "Firmware files, including customized config.py, will be replaced. "
                "Saved calibration is preserved, but unsaved changes will be lost. "
                "Keep the controller connected and powered. Update now?",
                parent=self._update_dialog,
            )
            if not confirmed:
                self._finish_update()
                return
            self._start_update_worker("downloading", "Downloading and validating firmware...",
                                      firmware_update.download_archive, result)
        elif phase == "downloading":
            if not self.link.connected or self._connected_port != self._update_port:
                self._update_error("Controller disconnected during the download; no firmware was written.")
                return
            self._disconnect()
            self._start_update_worker("flashing", "Writing firmware; do not disconnect the controller...",
                                      firmware_update.flash, self._update_port, result)
        elif phase == "flashing":
            version = self._update_release.version
            self._finish_update()
            self.status.set("Firmware copied; reconnect to verify the installed version.")
            messagebox.showinfo(
                "Firmware update",
                f"Firmware {version} was copied and a restart requested. "
                "Reconnect after the controller reappears and check Firmware again to verify.",
                parent=self.root,
            )

    def _finish_update(self) -> None:
        self._update_phase = None
        if self._update_timeout is not None:
            self.root.after_cancel(self._update_timeout)
            self._update_timeout = None
        if self._update_dialog is not None:
            self._update_dialog.grab_release()
            self._update_dialog.destroy()
            self._update_dialog = None

    def _update_error(self, error: str, partial: bool = False) -> None:
        if partial:
            error += (
                "\n\nThe controller may contain partially written firmware. "
                "Keep it powered, close the companion app, and recover using "
                "scripts/flash_dev.py with an explicit serial port."
            )
        self._finish_update()
        self.status.set("Firmware update failed: " + error.split("\n", 1)[0])
        messagebox.showerror("Firmware update failed", error, parent=self.root)

    def _poll(self) -> None:
        try:
            if self.link.connected:
                latest = None
                for msg in self.link.read_messages():
                    if self._handle_version_reply(msg):
                        continue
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
                        "get_stirrup_sensitivity", "save_stirrup_sensitivity",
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
        if self._update_dialog is not None:
            messagebox.showwarning("Firmware update", "Wait for the firmware operation to finish.",
                                   parent=self._update_dialog)
            return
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
