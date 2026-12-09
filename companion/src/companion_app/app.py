"""Main application window (Tkinter, runs on Windows and Linux)."""

import tkinter as tk
from tkinter import ttk

from companion_app.calibration import CalibrationPanel
from companion_app.live_view import LiveViewPanel
from companion_app.serial_link import SerialLink


class App:
    """Top-level companion app: serial connection + tabbed UI."""

    def __init__(self) -> None:
        self.link = SerialLink()

        self.root = tk.Tk()
        self.root.title("Horse Game Controller Companion")
        self.root.geometry("640x480")

        self._build_toolbar()

        notebook = ttk.Notebook(self.root)
        notebook.pack(fill=tk.BOTH, expand=True)
        notebook.add(LiveViewPanel(notebook, self.link), text="Live Data")
        notebook.add(CalibrationPanel(notebook, self.link), text="Calibration")

        self.status = tk.StringVar(value="Disconnected")
        ttk.Label(self.root, textvariable=self.status, anchor=tk.W).pack(
            fill=tk.X, side=tk.BOTTOM
        )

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
        ports = self.link.list_ports()
        self.port_combo["values"] = ports
        if ports and not self.port_var.get():
            self.port_var.set(ports[0])

    def _connect(self) -> None:
        if self.link.connect(self.port_var.get()):
            self.status.set(f"Connected to {self.port_var.get()}")
        else:
            self.status.set("Connection failed")

    def _disconnect(self) -> None:
        self.link.disconnect()
        self.status.set("Disconnected")

    def run(self) -> None:
        self.root.mainloop()
        self.link.disconnect()
