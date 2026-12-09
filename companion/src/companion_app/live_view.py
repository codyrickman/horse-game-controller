"""Live sensor data view."""

import tkinter as tk
from tkinter import ttk

from companion_app.serial_link import SerialLink

POLL_INTERVAL_MS = 50


class LiveViewPanel(ttk.Frame):
    """Streams and displays raw + calibrated sensor values."""

    def __init__(self, parent: tk.Widget, link: SerialLink) -> None:
        super().__init__(parent)
        self.link = link
        self.streaming = False

        controls = ttk.Frame(self)
        controls.pack(fill=tk.X, pady=4)
        self.toggle_btn = ttk.Button(
            controls, text="Start Streaming", command=self._toggle_stream
        )
        self.toggle_btn.pack(side=tk.LEFT, padx=4)

        self.tree = ttk.Treeview(
            self, columns=("raw", "cal"), show="tree headings", height=8
        )
        self.tree.heading("#0", text="Sensor")
        self.tree.heading("raw", text="Raw")
        self.tree.heading("cal", text="Calibrated")
        self.tree.pack(fill=tk.BOTH, expand=True, padx=4, pady=4)

        self.after(POLL_INTERVAL_MS, self._poll)

    def _toggle_stream(self) -> None:
        self.streaming = not self.streaming
        self.link.send({"cmd": "stream", "enable": self.streaming})
        self.toggle_btn.config(
            text="Stop Streaming" if self.streaming else "Start Streaming"
        )

    def _poll(self) -> None:
        msg = self.link.read_message() if self.link.connected else None
        if msg and "raw" in msg:
            self._update_table(msg["raw"], msg.get("cal", {}))
        self.after(POLL_INTERVAL_MS, self._poll)

    def _update_table(self, raw: dict, cal: dict) -> None:
        self.tree.delete(*self.tree.get_children())
        for key in sorted(raw):
            self.tree.insert(
                "", tk.END, text=key, values=(raw[key], cal.get(key, ""))
            )
