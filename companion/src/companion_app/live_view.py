"""Live sensor data view."""

import tkinter as tk
from tkinter import messagebox, ttk

from companion_app.charts import ControllerChartsPanel
from companion_app.serial_link import SerialLink

class LiveViewPanel(ttk.Frame):
    """Streams and displays raw + calibrated sensor values."""

    def __init__(self, parent: tk.Widget, link: SerialLink) -> None:
        super().__init__(parent)
        self.link = link
        self.streaming = False

        controls = ttk.Frame(self)
        controls.pack(fill=tk.X, pady=4)
        self.toggle_btn = ttk.Button(
            controls, text="Start Streaming", command=self._toggle_stream, state=tk.DISABLED
        )
        self.toggle_btn.pack(side=tk.LEFT, padx=4)
        self.info = ttk.Label(controls, text="Connect to a controller to see live values.")
        self.info.pack(side=tk.LEFT, padx=4)

        views = ttk.Notebook(self)
        views.pack(fill=tk.BOTH, expand=True, padx=4, pady=4)
        table = ttk.Frame(views)
        self.charts = ControllerChartsPanel(views)
        views.add(table, text="Values")
        views.add(self.charts, text="Charts")
        self.tree = ttk.Treeview(table, columns=("raw", "cal"), show="tree headings", height=8)
        self.tree.heading("#0", text="Sensor")
        self.tree.heading("raw", text="Raw")
        self.tree.heading("cal", text="Calibrated")
        self.tree.pack(fill=tk.BOTH, expand=True, padx=4, pady=4)

    def _toggle_stream(self) -> None:
        self.set_streaming(not self.streaming)

    def set_streaming(self, enabled: bool) -> bool:
        if not self.link.send({"cmd": "stream", "enable": enabled}):
            messagebox.showerror("Live Data", self.link.last_error or "Streaming command failed.")
            return False
        self.streaming = enabled
        self.toggle_btn.config(
            text="Stop Streaming" if self.streaming else "Start Streaming"
        )
        self.info.configure(text="Waiting for controller data..." if enabled else "Streaming paused.")
        return True

    def reset(self, connected: bool = False) -> None:
        self.streaming = False
        self.toggle_btn.configure(
            text="Start Streaming", state=tk.NORMAL if connected else tk.DISABLED
        )
        self.info.configure(text="Connected." if connected else "Disconnected.")
        self.tree.delete(*self.tree.get_children())
        self.charts.clear()

    def update_snapshot(self, raw: dict, cal: dict) -> None:
        self._update_table(raw, cal)
        self.charts.update_snapshot(raw, cal)
        self.info.configure(text="Receiving controller data.")

    def _update_table(self, raw: dict, cal: dict) -> None:
        self.tree.delete(*self.tree.get_children())
        for key in sorted(raw.keys() | cal.keys()):
            self.tree.insert(
                "", tk.END, text=key, values=(raw.get(key, ""), cal.get(key, ""))
            )
