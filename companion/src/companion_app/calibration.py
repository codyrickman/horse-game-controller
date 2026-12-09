"""Calibration panel: read, edit, and write device calibration."""

import json
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Callable

from companion_app.serial_link import SerialLink


class CalibrationPanel(ttk.Frame):
    """Fetches calibration from the device and writes updates back."""

    def __init__(
        self, parent: tk.Widget, link: SerialLink,
        on_restart: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.link = link
        self._on_restart = on_restart
        self._read_timeout: str | None = None
        self._rein_timeout: str | None = None
        self._rein_pending: tuple[str, int] | None = None
        self._request_id = 0
        self._rein_stage = 0
        self._rein_values: dict = {}
        self._stirrup_stage = 0
        self._stirrup_values: dict = {}
        self._restart_kind = "rein"

        wizard = ttk.LabelFrame(self, text="Rein calibration")
        wizard.pack(fill=tk.X, padx=4, pady=4)
        self.rein_prompt = ttk.Label(wizard, wraplength=590)
        self.rein_prompt.pack(fill=tk.X, padx=4, pady=4)
        buttons = ttk.Frame(wizard)
        buttons.pack(fill=tk.X, padx=4, pady=(0, 4))
        self.rein_button = ttk.Button(buttons, command=self._rein_action)
        self.rein_button.pack(side=tk.LEFT, padx=(0, 4))
        self.rein_restart = ttk.Button(buttons, text="Start Over", command=self._reset_reins)
        self.rein_restart.pack(side=tk.LEFT)
        self._update_rein_prompt()

        stirrup = ttk.LabelFrame(self, text="Left stirrup calibration")
        stirrup.pack(fill=tk.X, padx=4, pady=4)
        self.stirrup_prompt = ttk.Label(stirrup, wraplength=590)
        self.stirrup_prompt.pack(fill=tk.X, padx=4, pady=4)
        stirrup_buttons = ttk.Frame(stirrup)
        stirrup_buttons.pack(fill=tk.X, padx=4, pady=(0, 4))
        self.stirrup_button = ttk.Button(stirrup_buttons, command=self._stirrup_action)
        self.stirrup_button.pack(side=tk.LEFT, padx=(0, 4))
        self.stirrup_restart = ttk.Button(
            stirrup_buttons, text="Start Over", command=self._reset_stirrup
        )
        self.stirrup_restart.pack(side=tk.LEFT)
        self._update_stirrup_prompt()

        controls = ttk.LabelFrame(self, text="Advanced calibration JSON")
        controls.pack(fill=tk.X, pady=4)
        ttk.Button(controls, text="Read from Device", command=self._read).pack(
            side=tk.LEFT, padx=4
        )
        ttk.Button(controls, text="Write to Device", command=self._write).pack(
            side=tk.LEFT, padx=4
        )

        self.editor = tk.Text(self, height=4)
        self.editor.pack(fill=tk.BOTH, expand=True, padx=4, pady=4)
        self.status = ttk.Label(self, text="")
        self.status.pack(fill=tk.X, padx=4, pady=4)

    def _send(self, message: dict) -> bool:
        if not self.link.connected:
            messagebox.showwarning("Calibration", "Not connected to a device.")
            return False
        if not self.link.send(message):
            messagebox.showerror("Calibration", self.link.last_error or "Device command failed.")
            return False
        return True

    def _read(self) -> None:
        if self._read_timeout is not None:
            return
        if self._send({"cmd": "get_calibration"}):
            self.status.configure(text="Reading calibration...")
            self._read_timeout = self.after(2000, self._read_failed)

    def handle_message(self, msg: dict) -> None:
        if msg.get("cmd") in ("get_deadzones", "save_deadzones"):
            return
        if msg.get("cmd") in (
            "capture_reins", "save_reins", "capture_stirrup", "save_stirrup",
            "reset_controller",
        ):
            self._handle_rein_message(msg)
            return
        if self._read_timeout is None or ("calibration" not in msg and msg.get("ok") is not False):
            return
        self.after_cancel(self._read_timeout)
        self._read_timeout = None
        if msg.get("ok") and isinstance(msg.get("calibration"), dict):
            self.editor.delete("1.0", tk.END)
            self.editor.insert("1.0", json.dumps(msg["calibration"], indent=2))
            self.status.configure(text="Calibration loaded.")
        else:
            self._read_failed()

    def _read_failed(self) -> None:
        self._read_timeout = None
        self.status.configure(text="Failed to read calibration.")
        messagebox.showerror("Calibration", "Failed to read calibration from the device.")

    def reset(self) -> None:
        if self._read_timeout is not None:
            self.after_cancel(self._read_timeout)
            self._read_timeout = None
        self.editor.delete("1.0", tk.END)
        self.status.configure(text="")
        self._reset_reins()
        self._reset_stirrup()

    def _reset_reins(self) -> None:
        if self._rein_timeout is not None:
            self.after_cancel(self._rein_timeout)
        self._rein_timeout = None
        self._rein_pending = None
        self._rein_stage = 0
        self._rein_values = {}
        self.status.configure(text="")
        self._update_rein_prompt()

    def _update_rein_prompt(self) -> None:
        prompts = (
            ("1. Release both reins, hold steady for one second, then capture.",
             "Capture Neutral"),
            ("2. Apply medium force to the LEFT rein only, hold steady for one second, then capture.",
             "Capture Left"),
            ("3. Apply medium force to the RIGHT rein only, hold steady for one second, then capture.",
             "Capture Right"),
            ("4. Save the readings and restart the controller. Reconnect after it restarts.",
             "Save and Restart"),
        )
        prompt, button = prompts[self._rein_stage]
        self.rein_prompt.configure(text=prompt)
        self.rein_button.configure(
            text=button, state=tk.DISABLED if self._rein_pending else tk.NORMAL
        )
        self.rein_restart.configure(state=tk.DISABLED if self._rein_pending else tk.NORMAL)

    def _rein_action(self) -> None:
        if self._rein_pending is not None:
            return
        if self._rein_stage < 3:
            self._send_rein_command("capture_reins")
        else:
            self._send_rein_command("save_reins", self._rein_values)

    def _reset_stirrup(self) -> None:
        self._stirrup_stage = 0
        self._stirrup_values = {}
        self.status.configure(text="")
        self._update_stirrup_prompt()

    def _update_stirrup_prompt(self) -> None:
        prompts = (
            ("1. Release the left stirrup, hold steady for one second, then capture.",
             "Capture Neutral"),
            ("2. Apply medium force to the left stirrup, hold steady for one second, then capture.",
             "Capture Medium"),
            ("3. Save the readings and restart the controller. Reconnect after it restarts.",
             "Save and Restart"),
        )
        prompt, button = prompts[self._stirrup_stage]
        self.stirrup_prompt.configure(text=prompt)
        self.stirrup_button.configure(
            text=button, state=tk.DISABLED if self._rein_pending else tk.NORMAL
        )
        self.stirrup_restart.configure(state=tk.DISABLED if self._rein_pending else tk.NORMAL)

    def _stirrup_action(self) -> None:
        if self._rein_pending is not None:
            return
        if self._stirrup_stage < 2:
            self._send_rein_command("capture_stirrup")
        else:
            self._send_rein_command("save_stirrup", self._stirrup_values)

    def _send_rein_command(self, command: str, data: dict | None = None) -> bool:
        self._request_id += 1
        message: dict = {"cmd": command, "id": self._request_id}
        if data is not None:
            message["data"] = data
        if not self._send(message):
            return False
        self._rein_pending = (command, self._request_id)
        self._rein_timeout = self.after(2000, self._rein_failed)
        self._update_rein_prompt()
        self._update_stirrup_prompt()
        return True

    def _rein_failed(self, error: str | None = None, command: str | None = None) -> None:
        command = command or (self._rein_pending[0] if self._rein_pending else "")
        if self._rein_timeout is not None:
            self.after_cancel(self._rein_timeout)
        self._rein_timeout = None
        self._rein_pending = None
        self._update_rein_prompt()
        self._update_stirrup_prompt()
        if error is None:
            error = (
                "The controller did not respond. If it restarted, reconnect manually."
                if command == "reset_controller"
                else "The controller did not respond. Check the connection and retry."
            )
        self.status.configure(text=error)
        title = "Stirrup calibration" if command.endswith("stirrup") or (
            command == "reset_controller" and self._restart_kind == "stirrup"
        ) else "Rein calibration"
        messagebox.showerror(title, error)

    def _handle_rein_message(self, msg: dict) -> None:
        if self._rein_pending != (msg.get("cmd"), msg.get("id")):
            return
        if msg.get("ok") is not True:
            self._rein_failed(str(msg.get("error", "Controller command failed.")))
            return
        command = self._rein_pending[0]
        if self._rein_timeout is not None:
            self.after_cancel(self._rein_timeout)
        self._rein_timeout = None
        self._rein_pending = None
        if command == "capture_reins":
            readings = msg.get("readings")
            if not isinstance(readings, dict) or any(
                type(readings.get(side)) is not int
                or not -8388608 <= readings[side] <= 8388607
                for side in ("left", "right")
            ):
                self._rein_failed("Controller returned invalid rein readings.")
                return
            if self._rein_stage == 0:
                self._rein_values = {
                    side: {"zero": readings[side]} for side in ("left", "right")
                }
                captured = "Neutral: left %s, right %s" % (
                    readings["left"], readings["right"]
                )
            else:
                side = "left" if self._rein_stage == 1 else "right"
                if readings[side] == self._rein_values[side]["zero"]:
                    self._rein_failed("No change detected on the %s rein. Try again." % side)
                    return
                self._rein_values[side]["medium"] = readings[side]
                captured = "%s medium: %s" % (side.capitalize(), readings[side])
            self._rein_stage += 1
            self.status.configure(text=captured)
            self._update_rein_prompt()
            self._update_stirrup_prompt()
        elif command == "capture_stirrup":
            reading = msg.get("reading")
            if type(reading) is not int or not -8388608 <= reading <= 8388607:
                self._rein_failed("Controller returned an invalid stirrup reading.", command)
                return
            if self._stirrup_stage == 0:
                self._stirrup_values = {"zero": reading}
            else:
                if reading == self._stirrup_values["zero"]:
                    self._rein_failed("No change detected on the left stirrup. Try again.", command)
                    return
                self._stirrup_values["medium"] = reading
            self._stirrup_stage += 1
            self.status.configure(text="Left stirrup reading: %s" % reading)
            self._update_rein_prompt()
            self._update_stirrup_prompt()
        elif command in ("save_reins", "save_stirrup"):
            self._restart_kind = "stirrup" if command == "save_stirrup" else "rein"
            self.status.configure(text="Calibration saved; restarting controller...")
            if not self._send_rein_command("reset_controller"):
                self.status.configure(text="Calibration saved. Restart the controller manually.")
                self._update_rein_prompt()
                self._update_stirrup_prompt()
        else:
            self._reset_reins()
            self._reset_stirrup()
            self.status.configure(text="Calibration saved. Reconnect after the controller restarts.")
            if self._on_restart is not None:
                self._on_restart()

    def _write(self) -> None:
        if not self.link.connected:
            messagebox.showwarning("Calibration", "Not connected to a device.")
            return
        try:
            data = json.loads(self.editor.get("1.0", tk.END))
        except json.JSONDecodeError as exc:
            messagebox.showerror("Calibration", f"Invalid JSON: {exc}")
            return
        if not isinstance(data, dict):
            messagebox.showerror("Calibration", "Calibration must be a JSON object.")
            return
        if self._send({"cmd": "set_calibration", "data": data}):
            self.status.configure(text="Calibration sent to device.")
