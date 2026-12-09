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

    def _read(self) -> None:
        if not self.link.connected:
            messagebox.showwarning("Calibration", "Not connected to a device.")
            return
        self.link.send({"cmd": "get_calibration"})
        msg = self.link.read_message()
        if msg and msg.get("ok"):
            self.editor.delete("1.0", tk.END)
            self.editor.insert("1.0", json.dumps(msg["calibration"], indent=2))
        else:
            messagebox.showerror("Calibration", "Failed to read calibration.")

    def _write(self) -> None:
        if not self.link.connected:
            messagebox.showwarning("Calibration", "Not connected to a device.")
            return
        try:
            data = json.loads(self.editor.get("1.0", tk.END))
        except json.JSONDecodeError as exc:
            messagebox.showerror("Calibration", f"Invalid JSON: {exc}")
            return
        self.link.send({"cmd": "set_calibration", "data": data})
