"""Calibration panel: read, edit, and write device calibration."""

import json
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Callable

from companion_app.serial_link import SerialLink


def calibrate_stirrup_taps(neutral: dict, samples: object) -> dict:
    sides = ("left", "right")
    if (not isinstance(neutral, dict) or any(
        type(neutral.get(side)) is not int or not -8388608 <= neutral[side] <= 8388607
        for side in sides
    )):
        raise ValueError("Invalid neutral stirrup readings.")
    if not isinstance(samples, list) or not 1 <= len(samples) <= 600 or any(
        not isinstance(pair, list) or len(pair) != 2 or any(
            type(value) is not int or not -8388608 <= value <= 8388607 for value in pair
        ) for pair in samples
    ):
        raise ValueError("Controller returned invalid stirrup samples.")

    deltas = [(pair[0] - neutral["left"], pair[1] - neutral["right"]) for pair in samples]
    spans = [max(abs(pair[index]) for pair in deltas) for index in range(2)]
    if not all(spans):
        raise ValueError("Both stirrups must move during calibration.")
    magnitudes = [sum(abs(pair[index]) * 32768 // spans[index] for index in range(2))
                  for pair in deltas]
    release = max(magnitudes) // 4
    segments = []
    current = []
    for pair, magnitude in zip(deltas, magnitudes):
        if magnitude > release:
            current.append(pair)
        elif current:
            segments.append(current)
            current = []
    if current or len(segments) != 5:
        raise ValueError("Record exactly five distinct taps, releasing both stirrups between taps.")

    peaks = [[max(segment, key=lambda pair: abs(pair[index]))[index]
              for index in range(2)] for segment in segments]
    for index, side in enumerate(sides):
        values = [peak[index] for peak in peaks]
        if any(abs(value) * 4 < spans[index] for value in values) or any(
            value * values[0] <= 0 for value in values
        ):
            raise ValueError("Tap the %s stirrup consistently in all five taps." % side)
    average = [sum(peak[index] for peak in peaks) // 5 for index in range(2)]
    if not all(average):
        raise ValueError("Both stirrups must move during calibration.")
    peak_forces = [
        max(sum(max(0, pair[index] * (1 if average[index] > 0 else -1)) * 16384
                // abs(average[index]) for index in range(2)) for pair in segment)
        for segment in segments
    ]
    mean_peak = sum(peak_forces) // len(peak_forces)
    thresholds = {"press": mean_peak // 2, "release": mean_peak // 4}
    if not 0 <= thresholds["release"] < thresholds["press"] <= 65536:
        raise ValueError("Tap readings produce invalid button thresholds.")
    return {
        **{side: {"zero": neutral[side], "medium": neutral[side] + average[index]}
           for index, side in enumerate(sides)},
        "thresholds": thresholds,
    }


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
            "capture_reins", "save_reins", "capture_stirrups", "save_stirrups",
            "start_stirrup_capture", "finish_stirrup_capture", "reset_controller",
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
            text=button, state=tk.DISABLED if self._rein_pending else tk.NORMAL
        )
        self.rein_restart.configure(state=tk.DISABLED if self._rein_pending else tk.NORMAL)

    def _rein_action(self) -> None:
        if self._rein_pending is not None:
            return
        if self._rein_stage < 5:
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
            ("1. Release both stirrups, hold steady for one second, then capture.",
             "Capture Neutral"),
            ("2. Start recording, then tap both stirrups together five times.",
             "Start Recording"),
            ("3. Tap both stirrups together five times, releasing between taps, then finish within 30 seconds.",
             "Finish Recording"),
            ("4. Save the readings and restart the controller. Reconnect after it restarts.",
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
        commands = ("capture_stirrups", "start_stirrup_capture",
                    "finish_stirrup_capture", "save_stirrups")
        self._send_rein_command(commands[self._stirrup_stage],
                                self._stirrup_values if self._stirrup_stage == 3 else None)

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
        if command == "finish_stirrup_capture":
            self._stirrup_stage = 1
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
            self._stirrup_values = {"neutral": readings}
            self._stirrup_stage = 1
            self.status.configure(text="Both stirrup neutral readings captured.")
            self._update_rein_prompt()
            self._update_stirrup_prompt()
        elif command == "start_stirrup_capture":
            self._stirrup_stage = 2
            self.status.configure(text="Recording stirrup taps...")
            self._update_rein_prompt()
            self._update_stirrup_prompt()
        elif command == "finish_stirrup_capture":
            try:
                self._stirrup_values = calibrate_stirrup_taps(
                    self._stirrup_values["neutral"], msg.get("samples")
                )
            except ValueError as error:
                self._stirrup_stage = 1
                self._rein_failed(str(error), command)
                return
            self._stirrup_stage = 3
            self.status.configure(text="Five taps captured.")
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
