"""Calibration panel: read, edit, and write device calibration."""

import json
import tkinter as tk
from tkinter import messagebox, ttk

from companion_app.serial_link import SerialLink


class CalibrationPanel(ttk.Frame):
    """Fetches calibration from the device and writes updates back."""

    def __init__(self, parent: tk.Widget, link: SerialLink) -> None:
        super().__init__(parent)
        self.link = link
        self._read_timeout: str | None = None

        controls = ttk.Frame(self)
        controls.pack(fill=tk.X, pady=4)
        ttk.Button(controls, text="Read from Device", command=self._read).pack(
            side=tk.LEFT, padx=4
        )
        ttk.Button(controls, text="Write to Device", command=self._write).pack(
            side=tk.LEFT, padx=4
        )

        self.editor = tk.Text(self, height=16)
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
