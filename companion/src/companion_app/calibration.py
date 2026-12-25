"""Calibration panel: read, edit, and write device calibration."""

import json
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Callable

from companion_app.serial_link import SerialLink


class StirrupTapCalibration:
    """Count simultaneous press/release cycles using the captured full presses."""

    def __init__(self, neutral: dict, maximum: dict) -> None:
        self.values = {}
        self.spans = []
        for side in ("left", "right"):
            zero, full = neutral[side], maximum[side]
            delta = full - zero
            if abs(delta) < 2:
                raise ValueError("No change detected on the %s stirrup. Try again." % side)
            half = (abs(delta) // 2) * (1 if delta > 0 else -1)
            self.values[side] = {"zero": zero, "medium": zero + half}
            self.spans.append(half)
        self.peaks: list[list[int]] = []
        self.armed = False
        self.active = False
        self.peak = [0, 0]

    def add_sample(self, sample: object) -> int:
        if not isinstance(sample, list) or len(sample) != 2 or any(
            type(value) is not int or not -8388608 <= value <= 8388607 for value in sample
        ):
            raise ValueError("Controller returned an invalid stirrup sample.")
        forces = [
            max(0, (sample[index] - self.values[side]["zero"])
                * (1 if self.spans[index] > 0 else -1)) * 16384 // abs(self.spans[index])
            for index, side in enumerate(("left", "right"))
        ]
        released = all(force <= 1638 for force in forces)
        if self.active:
            self.peak = [max(peak, force) for peak, force in zip(self.peak, forces)]
            if released:
                self.peaks.append(self.peak)
                self.active = False
                self.armed = True
        elif released:
            self.armed = True
        elif self.armed and all(force >= 3277 for force in forces):
            self.active = True
            self.armed = False
            self.peak = forces
        return len(self.peaks)

    def result(self) -> dict:
        if len(self.peaks) != 5:
            raise ValueError("Record five distinct taps, releasing both stirrups between taps.")
        thresholds = {}
        for index, side in enumerate(("left", "right")):
            mean_peak = sum(peak[index] for peak in self.peaks) // 5
            thresholds[side] = {"press": mean_peak // 2, "release": mean_peak // 4}
            if not 0 <= thresholds[side]["release"] < thresholds[side]["press"] <= 65536:
                raise ValueError("Tap readings produce invalid button thresholds.")
        return {**self.values, "thresholds": thresholds}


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
        self._stirrup_taps: StirrupTapCalibration | None = None
        self._stirrup_stream_id: int | None = None
        self._stirrup_timeout: str | None = None
        self._sensitivity_loaded = False
        self._sensitivity_calibrated = False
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

        stirrup = ttk.LabelFrame(self, text="Stirrup calibration")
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
        sensitivity_row = ttk.Frame(stirrup)
        sensitivity_row.pack(fill=tk.X, padx=4, pady=(0, 4))
        ttk.Label(sensitivity_row, text="Tap sensitivity (1-5):").pack(side=tk.LEFT)
        self.sensitivity = tk.StringVar(value="1")
        self.sensitivity_select = ttk.Combobox(
            sensitivity_row, textvariable=self.sensitivity,
            values=("1", "2", "3", "4", "5"), width=3, state="disabled",
        )
        self.sensitivity_select.pack(side=tk.LEFT, padx=4)
        self.sensitivity_load = ttk.Button(
            sensitivity_row, text="Load", command=self._load_sensitivity
        )
        self.sensitivity_load.pack(side=tk.LEFT, padx=(0, 4))
        self.sensitivity_save = ttk.Button(
            sensitivity_row, text="Save", command=self._save_sensitivity
        )
        self.sensitivity_save.pack(side=tk.LEFT)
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
        if self._rein_pending is not None:
            messagebox.showwarning("Calibration", "Wait for the current operation to finish.")
            return
        if self._send({"cmd": "get_calibration"}):
            self.status.configure(text="Reading calibration...")
            self._read_timeout = self.after(2000, self._read_failed)

    def handle_message(self, msg: dict) -> None:
        if msg.get("event") == "stirrup_sample":
            self._handle_stirrup_sample(msg)
            return
        if msg.get("cmd") in ("get_deadzones", "save_deadzones"):
            return
        if msg.get("cmd") in (
            "capture_reins", "save_reins", "capture_stirrups", "save_stirrups",
            "start_stirrup_capture", "finish_stirrup_capture", "reset_controller",
            "get_stirrup_sensitivity", "save_stirrup_sensitivity",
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
        self._reset_sensitivity()
        self._reset_reins()
        self._reset_stirrup()

    def _reset_sensitivity(self) -> None:
        self._sensitivity_loaded = False
        self._sensitivity_calibrated = False
        self.sensitivity.set("1")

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
             "Capture Left Medium"),
            ("3. Apply maximum force to the LEFT rein only, hold steady for one second, then capture.",
             "Capture Left Maximum"),
            ("4. Apply medium force to the RIGHT rein only, hold steady for one second, then capture.",
             "Capture Right Medium"),
            ("5. Apply maximum force to the RIGHT rein only, hold steady for one second, then capture.",
             "Capture Right Maximum"),
            ("6. Save the readings and restart the controller. Reconnect after it restarts.",
             "Save and Restart"),
        )
        prompt, button = prompts[self._rein_stage]
        self.rein_prompt.configure(text=prompt)
        self.rein_button.configure(
            text=button, state=tk.DISABLED if self._rein_pending or self._stirrup_stage == 4 else tk.NORMAL
        )
        self.rein_restart.configure(
            state=tk.DISABLED if self._rein_pending or self._stirrup_stage == 4 else tk.NORMAL
        )

    def _rein_action(self) -> None:
        if self._rein_pending is not None:
            return
        if self._rein_stage < 5:
            self._send_rein_command("capture_reins")
        else:
            self._send_rein_command("save_reins", self._rein_values)

    def _reset_stirrup(self) -> None:
        if self._stirrup_timeout is not None:
            self.after_cancel(self._stirrup_timeout)
            self._stirrup_timeout = None
        self._stop_stirrup_stream()
        self._stirrup_taps = None
        self._stirrup_stage = 0
        self._stirrup_values = {}
        self.status.configure(text="")
        self._update_stirrup_prompt()
        self._update_rein_prompt()

    def _stop_stirrup_stream(self) -> None:
        if self._stirrup_stream_id is not None and self.link.connected:
            self._request_id += 1
            self._send({"cmd": "finish_stirrup_capture", "id": self._request_id})
        self._stirrup_stream_id = None

    def _update_stirrup_prompt(self) -> None:
        prompts = (
            ("1. Release both stirrups, hold steady for one second, then capture.",
             "Capture Neutral"),
            ("2. Press the LEFT stirrup all the way, hold steady, then capture.",
             "Capture Left Full"),
            ("3. Release the left stirrup, press the RIGHT stirrup all the way, hold steady, then capture.",
             "Capture Right Full"),
            ("4. Release both stirrups, then start recording.",
             "Start Recording"),
            ("5. Tap both stirrups together five times, releasing both between taps. "
             "Taps: %d/5." % (len(self._stirrup_taps.peaks) if self._stirrup_taps else 0),
             "Recording..."),
            ("Calibration is ready to save and restart the controller.",
             "Save and Restart"),
        )
        prompt, button = prompts[self._stirrup_stage]
        self.stirrup_prompt.configure(text=prompt)
        self.stirrup_button.configure(
            text=button, state=tk.DISABLED if self._rein_pending or self._stirrup_stage == 4 else tk.NORMAL
        )
        self.stirrup_restart.configure(state=tk.DISABLED if self._rein_pending else tk.NORMAL)
        idle = self._rein_pending is None and self._stirrup_stage != 4
        self.sensitivity_load.configure(state=tk.NORMAL if idle else tk.DISABLED)
        enabled = idle and self._sensitivity_loaded and self._sensitivity_calibrated
        self.sensitivity_select.configure(state="readonly" if enabled else tk.DISABLED)
        self.sensitivity_save.configure(state=tk.NORMAL if enabled else tk.DISABLED)

    def _load_sensitivity(self) -> None:
        if self._read_timeout is not None:
            messagebox.showwarning("Stirrup sensitivity", "Wait for the calibration read to finish.")
            return
        if self._rein_pending is None and self._stirrup_stage != 4:
            self._send_rein_command("get_stirrup_sensitivity")

    def _save_sensitivity(self) -> None:
        if (self._rein_pending is not None or self._stirrup_stage == 4
                or not self._sensitivity_loaded or not self._sensitivity_calibrated):
            return
        value = self.sensitivity.get()
        if value not in ("1", "2", "3", "4", "5"):
            messagebox.showerror("Stirrup sensitivity", "Select a sensitivity from 1 to 5.")
            return
        self._send_rein_command("save_stirrup_sensitivity", int(value))

    def _stirrup_action(self) -> None:
        if self._rein_pending is not None:
            return
        if self._stirrup_stage == 4:
            return
        commands = ("capture_stirrups", "capture_stirrups", "capture_stirrups",
                    "start_stirrup_capture", "", "save_stirrups")
        self._send_rein_command(commands[self._stirrup_stage],
                                self._stirrup_values if self._stirrup_stage == 5 else None)

    def _send_rein_command(self, command: str, data: dict | int | None = None) -> bool:
        self._request_id += 1
        message: dict = {"cmd": command, "id": self._request_id}
        if command == "start_stirrup_capture":
            message["live"] = True
        if data is not None:
            message["data"] = data
        if not self._send(message):
            if command == "save_stirrup_sensitivity":
                self._sensitivity_loaded = False
                self._update_stirrup_prompt()
            return False
        self._rein_pending = (command, self._request_id)
        self._rein_timeout = self.after(2000, self._rein_failed)
        self._update_rein_prompt()
        self._update_stirrup_prompt()
        return True

    def _rein_failed(self, error: str | None = None, command: str | None = None) -> None:
        command = command or (self._rein_pending[0] if self._rein_pending else "")
        if command in ("start_stirrup_capture", "finish_stirrup_capture"):
            if self._stirrup_timeout is not None:
                self.after_cancel(self._stirrup_timeout)
                self._stirrup_timeout = None
            self._stop_stirrup_stream()
            self._stirrup_stage = 3
        if command in ("get_stirrup_sensitivity", "save_stirrup_sensitivity"):
            self._sensitivity_loaded = False
        if self._rein_timeout is not None:
            self.after_cancel(self._rein_timeout)
        self._rein_timeout = None
        self._rein_pending = None
        self._update_rein_prompt()
        self._update_stirrup_prompt()
        if error is None:
            if command == "reset_controller":
                error = "The controller did not respond. If it restarted, reconnect manually."
            elif "sensitivity" in command:
                error = "The controller did not respond. Update the firmware and retry."
            else:
                error = "The controller did not respond. Check the connection and retry."
        self.status.configure(text=error)
        title = "Stirrup calibration" if "stirrup" in command or (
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
                side = "left" if self._rein_stage in (1, 2) else "right"
                force = "medium" if self._rein_stage in (1, 3) else "max"
                zero = self._rein_values[side]["zero"]
                if force == "medium" and readings[side] == zero:
                    self._rein_failed("No change detected on the %s rein. Try again." % side)
                    return
                if force == "max" and (
                    (self._rein_values[side]["medium"] - zero)
                    * (readings[side] - self._rein_values[side]["medium"]) <= 0
                ):
                    self._rein_failed(
                        "%s rein maximum must be beyond medium force. Try again." % side.capitalize()
                    )
                    return
                self._rein_values[side][force] = readings[side]
                captured = "%s %s: %s" % (side.capitalize(), force, readings[side])
            self._rein_stage += 1
            self.status.configure(text=captured)
            self._update_rein_prompt()
            self._update_stirrup_prompt()
        elif command == "capture_stirrups":
            readings = msg.get("readings")
            if not isinstance(readings, dict) or any(
                type(readings.get(side)) is not int
                or not -8388608 <= readings[side] <= 8388607
                for side in ("left", "right")
            ):
                self._rein_failed("Controller returned invalid stirrup readings.", command)
                return
            if self._stirrup_stage == 0:
                self._stirrup_values = {"neutral": readings, "maximum": {}}
                captured = "Both stirrup neutral readings captured."
            else:
                side = "left" if self._stirrup_stage == 1 else "right"
                if abs(readings[side] - self._stirrup_values["neutral"][side]) < 2:
                    self._rein_failed("No change detected on the %s stirrup. Try again." % side,
                                      command)
                    return
                self._stirrup_values["maximum"][side] = readings[side]
                captured = "%s stirrup full press captured." % side.capitalize()
            self._stirrup_stage += 1
            self.status.configure(text=captured)
            self._update_rein_prompt()
            self._update_stirrup_prompt()
        elif command == "start_stirrup_capture":
            self._stirrup_taps = StirrupTapCalibration(
                self._stirrup_values["neutral"], self._stirrup_values["maximum"]
            )
            self._stirrup_stream_id = msg["id"]
            self._stirrup_stage = 4
            self._stirrup_timeout = self.after(
                32000, lambda: self._rein_failed(
                    "Stirrup recording timed out. Try again.", "start_stirrup_capture"
                )
            )
            self.status.configure(text="Recording stirrup taps...")
            self._update_rein_prompt()
            self._update_stirrup_prompt()
        elif command == "finish_stirrup_capture":
            try:
                if self._stirrup_taps is None:
                    raise ValueError("Stirrup recording has not started.")
                self._stirrup_values = self._stirrup_taps.result()
            except ValueError as error:
                self._rein_failed(str(error), command)
                return
            self._stirrup_stage = 5
            self.status.configure(text="Five taps captured; saving calibration...")
            self._update_rein_prompt()
            self._update_stirrup_prompt()
            self._stirrup_action()
        elif command == "get_stirrup_sensitivity":
            value, calibrated = msg.get("sensitivity"), msg.get("calibrated")
            if type(value) is not int or not 1 <= value <= 5 or type(calibrated) is not bool:
                self._rein_failed("Controller returned invalid stirrup sensitivity.", command)
                return
            self.sensitivity.set(str(value))
            self._sensitivity_loaded = True
            self._sensitivity_calibrated = calibrated
            self.status.configure(text=(
                "Tap sensitivity loaded." if calibrated
                else "Calibrate both stirrups before setting tap sensitivity."
            ))
            if not calibrated:
                messagebox.showwarning(
                    "Stirrup sensitivity", "Calibrate both stirrups before setting tap sensitivity."
                )
            self._update_rein_prompt()
            self._update_stirrup_prompt()
        elif command == "save_stirrup_sensitivity":
            self.status.configure(text="Tap sensitivity saved.")
            messagebox.showinfo("Stirrup sensitivity", "Tap sensitivity saved.")
            self._update_rein_prompt()
            self._update_stirrup_prompt()
        elif command in ("save_reins", "save_stirrups"):
            self._restart_kind = "stirrup" if command == "save_stirrups" else "rein"
            self.status.configure(text="Calibration saved; restarting controller...")
            if not self._send_rein_command("reset_controller"):
                self.status.configure(text="Calibration saved. Restart the controller manually.")
                self._update_rein_prompt()
                self._update_stirrup_prompt()
        else:
            self._reset_sensitivity()
            self._reset_reins()
            self._reset_stirrup()
            self.status.configure(text="Calibration saved. Reconnect after the controller restarts.")
            if self._on_restart is not None:
                self._on_restart()

    def _handle_stirrup_sample(self, msg: dict) -> None:
        if (self._stirrup_stage != 4 or self._stirrup_stream_id != msg.get("id")
                or self._stirrup_taps is None):
            return
        try:
            if "error" in msg:
                raise ValueError(str(msg["error"]))
            count = self._stirrup_taps.add_sample(msg.get("sample"))
        except ValueError as error:
            self._rein_failed(str(error), "start_stirrup_capture")
            return
        self._update_stirrup_prompt()
        if count == 5:
            if self._stirrup_timeout is not None:
                self.after_cancel(self._stirrup_timeout)
                self._stirrup_timeout = None
            self._stirrup_stream_id = None
            if not self._send_rein_command("finish_stirrup_capture"):
                self._stirrup_stage = 3
                self._update_rein_prompt()
                self._update_stirrup_prompt()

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
