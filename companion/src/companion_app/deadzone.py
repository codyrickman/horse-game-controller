"""Axis deadzones and controller settings."""

import tkinter as tk
from tkinter import ttk

from companion_app.serial_link import SerialLink

AXES = ("x", "y", "yaw")
INPUTS = ("reins", "stirrup")
WINDOWS_STEAM_MAPPING = (
    "030010518a2e00000500000000000000,Horse Game Controller V1,"
    "platform:Windows,a:b0,leftx:a0,-lefty:-a1,crc:5110,"
)


class DeadzonePanel(ttk.Frame):
    """Preview and persist centered controller deadzones."""

    def __init__(self, parent: tk.Widget, link: SerialLink) -> None:
        super().__init__(parent)
        self.link = link
        self._request_id = 0
        self._pending: tuple[str, int] | None = None
        self._timeout: str | None = None
        self._loaded = False
        self._updating = False
        self._inactivity_supported = False
        self._mapping_settings: tuple[str, str] | None = None
        self._raw: dict[str, int] = {}
        self._cal: dict[str, int] = {}
        self.values: dict[str, tk.IntVar] = {}
        self.sliders: dict[str, tk.Scale] = {}
        self.canvases: dict[str, tk.Canvas] = {}
        self.readings: dict[str, ttk.Label] = {}
        self.movement_rates: dict[str, tk.StringVar] = {}
        self.rate_spins: dict[str, tk.Spinbox] = {}

        safety = ttk.Frame(self)
        safety.pack(fill=tk.X, padx=8, pady=3)
        ttk.Label(safety, text="Inactivity timeout (s; 0 = off):").pack(side=tk.LEFT)
        self.inactivity_timeout = tk.StringVar(value="30")
        self.inactivity_spin = tk.Spinbox(
            safety, from_=0, to=3600, width=5, textvariable=self.inactivity_timeout
        )
        self.inactivity_spin.pack(side=tk.LEFT, padx=4)
        self.inactivity_timeout.trace_add("write", lambda *_args: self._changed())
        self.load_button = ttk.Button(safety, text="Reload", command=self.load)
        self.load_button.pack(side=tk.LEFT, padx=4)
        self.save_button = ttk.Button(safety, text="Save Settings", command=self.save)
        self.save_button.pack(side=tk.LEFT)

        self.status = ttk.Label(self, text="Connect to load settings.", wraplength=590)
        self.status.pack(fill=tk.X, padx=8, pady=3)

        axes = ttk.Frame(self)
        axes.pack(fill=tk.X, padx=4)
        axes.columnconfigure(0, weight=1)
        axes.columnconfigure(1, weight=1)
        for index, axis in enumerate(AXES):
            group = ttk.LabelFrame(axes, text=axis.upper() + " axis")
            group.grid(row=index // 2, column=index % 2, sticky="nsew", padx=4, pady=4)
            self.values[axis] = tk.IntVar(value=0)
            slider_row = ttk.Frame(group)
            slider_row.pack(fill=tk.X, padx=4)
            slider = tk.Scale(
                slider_row, from_=0, to=99, orient=tk.HORIZONTAL, resolution=1,
                variable=self.values[axis], label="Deadzone (%)",
            )
            slider.pack(side=tk.LEFT, fill=tk.X, expand=True)
            if axis == "y":
                rate_group = ttk.Frame(slider_row)
                rate_group.pack(side=tk.RIGHT, padx=4)
                for name, label in (("acceleration", "Accel (%)"), ("deceleration", "Brake (%)")):
                    row = ttk.Frame(rate_group)
                    row.pack(fill=tk.X)
                    ttk.Label(row, text=label).pack(side=tk.LEFT)
                    value = tk.StringVar(value="100")
                    spin = tk.Spinbox(row, from_=1, to=500, width=4, textvariable=value)
                    spin.pack(side=tk.RIGHT)
                    self.movement_rates[name] = value
                    self.rate_spins[name] = spin
                    value.trace_add("write", lambda *_args: self._changed())
                coast_row = ttk.Frame(rate_group)
                coast_row.pack(fill=tk.X)
                self.coast_enabled = tk.BooleanVar(value=True)
                self.coast_check = ttk.Checkbutton(
                    coast_row, text="Coast (s)", variable=self.coast_enabled
                )
                self.coast_check.pack(side=tk.LEFT)
                self.coast_enabled.trace_add("write", lambda *_args: self._changed())
                self.coast_duration = tk.StringVar(value="20")
                self.coast_spin = tk.Spinbox(
                    coast_row, from_=1, to=3600, width=4, textvariable=self.coast_duration
                )
                self.coast_spin.pack(side=tk.RIGHT)
                self.coast_duration.trace_add("write", lambda *_args: self._changed())
            self.sliders[axis] = slider
            canvas = tk.Canvas(group, width=200, height=28, background="white", highlightthickness=0)
            canvas.pack(fill=tk.X, padx=8)
            canvas.bind("<Configure>", lambda _event, name=axis: self._draw(name))
            self.canvases[axis] = canvas
            label = ttk.Label(group, text="Raw: unavailable   Controller: unavailable")
            label.pack(anchor=tk.W, padx=8)
            self.readings[axis] = label
            self.values[axis].trace_add("write", lambda *_args, name=axis: self._changed(name))

        steering = ttk.LabelFrame(axes, text="Steering and stirrup")
        steering.grid(row=1, column=1, sticky="nsew", padx=4, pady=4)
        self.rein_axis = tk.StringVar(value="x")
        self.axis_buttons = []
        axis_row = ttk.Frame(steering)
        axis_row.pack(fill=tk.X, padx=4, pady=4)
        for value, label in (("x", "X"), ("yaw", "Yaw (Rz)")):
            button = ttk.Radiobutton(axis_row, text=label, value=value,
                                     variable=self.rein_axis)
            button.pack(side=tk.LEFT, padx=4)
            self.axis_buttons.append(button)
        self.rein_axis.trace_add("write", lambda *_args: self._changed())
        tap_row = ttk.Frame(steering)
        tap_row.pack(fill=tk.X, padx=8, pady=4)
        ttk.Label(tap_row, text="Stirrup tap/hold (1-4):").pack(side=tk.LEFT)
        self.stirrup_button = tk.StringVar(value="A")
        self.tap_select = ttk.Combobox(
            tap_row, textvariable=self.stirrup_button,
            values=("A", "B", "X", "Y"), state="disabled", width=4,
        )
        self.tap_select.pack(side=tk.LEFT, padx=4)
        self.stirrup_button.trace_add("write", lambda *_args: self._changed())
        input_row = ttk.Frame(steering)
        input_row.pack(fill=tk.X, padx=4, pady=4)
        self.enabled_inputs: dict[str, tk.BooleanVar] = {}
        self.input_checks: list[ttk.Checkbutton] = []
        for name, label in (("reins", "Reins enabled"), ("stirrup", "Stirrup enabled")):
            variable = tk.BooleanVar(value=True)
            self.enabled_inputs[name] = variable
            check = ttk.Checkbutton(input_row, text=label, variable=variable)
            check.pack(side=tk.LEFT)
            self.input_checks.append(check)
            variable.trace_add("write", lambda *_args: self._changed())
        self.gallop_enabled = tk.BooleanVar(value=False)
        self.gallop_check = ttk.Checkbutton(
            steering, text="Gallop rumble effect", variable=self.gallop_enabled
        )
        self.gallop_check.pack(anchor=tk.W, padx=8, pady=4)
        self.gallop_enabled.trace_add("write", lambda *_args: self._changed())

        buttons = ttk.Frame(self)
        buttons.pack(fill=tk.X, padx=8, pady=6)
        ttk.Label(buttons, text="Rumble limit (%):").pack(side=tk.LEFT, padx=(12, 4))
        self.rumble_limit = tk.StringVar(value="0")
        self.rumble_spin = tk.Spinbox(buttons, from_=0, to=100, width=4,
                                     textvariable=self.rumble_limit)
        self.rumble_spin.pack(side=tk.LEFT)
        self.rumble_limit.trace_add("write", lambda *_args: self._changed())
        ttk.Label(buttons, text="Gain (%):").pack(side=tk.LEFT, padx=(8, 4))
        self.rumble_gain = tk.StringVar(value="100")
        self.gain_spin = tk.Spinbox(buttons, from_=0, to=500, width=4,
                                    textvariable=self.rumble_gain)
        self.gain_spin.pack(side=tk.LEFT)
        self.rumble_gain.trace_add("write", lambda *_args: self._changed())
        self.rumble_test = ttk.Button(buttons, text="Test motor", command=self.test_rumble)
        self.rumble_test.pack(side=tk.LEFT, padx=4)
        self._update_controls()

    def _update_controls(self) -> None:
        idle = self._pending is None
        enabled = self.link.connected and idle and self._loaded
        for slider in self.sliders.values():
            slider.configure(state=tk.NORMAL if enabled else tk.DISABLED)
        for spin in self.rate_spins.values():
            spin.configure(state=tk.NORMAL if enabled else tk.DISABLED)
        for button in self.axis_buttons:
            button.configure(state=tk.NORMAL if enabled else tk.DISABLED)
        for check in self.input_checks:
            check.configure(state=tk.NORMAL if enabled else tk.DISABLED)
        self.gallop_check.configure(state=tk.NORMAL if enabled else tk.DISABLED)
        self.coast_check.configure(state=tk.NORMAL if enabled else tk.DISABLED)
        self.coast_spin.configure(state=tk.NORMAL if enabled else tk.DISABLED)
        self.tap_select.configure(state="readonly" if enabled else tk.DISABLED)
        self.save_button.configure(state=tk.NORMAL if enabled else tk.DISABLED)
        self.rumble_spin.configure(state=tk.NORMAL if enabled else tk.DISABLED)
        self.gain_spin.configure(state=tk.NORMAL if enabled else tk.DISABLED)
        self.inactivity_spin.configure(
            state=tk.NORMAL if enabled and self._inactivity_supported else tk.DISABLED
        )
        self.rumble_test.configure(state=tk.NORMAL if enabled else tk.DISABLED)
        self.load_button.configure(
            state=tk.NORMAL if self.link.connected and idle else tk.DISABLED
        )

    def _changed(self, axis: str | None = None) -> None:
        if axis is not None:
            self._draw(axis)
        if self._loaded and not self._updating:
            self.status.configure(text="Unsaved changes. Select Save Settings to apply.")

    def _draw(self, axis: str) -> None:
        canvas = self.canvases[axis]
        canvas.delete("all")
        left, right = 8, max(canvas.winfo_width() - 8, 24)
        width = right - left
        center = 32768
        percent = self.values[axis].get()
        low = center - center * percent // 100
        high = center + 32767 * percent // 100

        def position(value: int) -> float:
            return left + max(0, min(65535, value)) * width / 65535

        canvas.create_rectangle(left, 9, right, 19, outline="#999999")
        canvas.create_rectangle(position(low), 9, position(high), 19,
                                fill="#d9e7f2", outline="")
        canvas.create_line(position(center), 6, position(center), 22, fill="#666666")
        if axis in self._raw:
            x = position(self._raw[axis])
            canvas.create_line(x, 2, x, 25, fill="#2878b5", width=2)
        if axis in self._cal:
            x = position(self._cal[axis])
            canvas.create_line(x, 5, x, 22, fill="#d26b20", width=2)

    def update_snapshot(self, raw: dict, cal: dict) -> None:
        for source, target in ((raw, self._raw), (cal, self._cal)):
            for axis in AXES:
                value = source.get(axis)
                if type(value) is int and 0 <= value <= 65535:
                    target[axis] = value
                else:
                    target.pop(axis, None)
        for axis in AXES:
            raw_value = str(self._raw[axis]) if axis in self._raw else "unavailable"
            cal_value = str(self._cal[axis]) if axis in self._cal else "unavailable"
            self.readings[axis].configure(text=f"Raw: {raw_value}   Controller: {cal_value}")
            self._draw(axis)

    def reset(self) -> None:
        if self._timeout is not None:
            self.after_cancel(self._timeout)
        self._timeout = None
        self._pending = None
        self._loaded = False
        self._inactivity_supported = False
        self._mapping_settings = None
        self._raw.clear()
        self._cal.clear()
        self._updating = True
        for value in self.values.values():
            value.set(0)
        self.rein_axis.set("x")
        self.stirrup_button.set("A")
        self.rumble_limit.set("0")
        self.rumble_gain.set("100")
        self.inactivity_timeout.set("30")
        self.gallop_enabled.set(False)
        self.coast_enabled.set(True)
        self.coast_duration.set("20")
        for value in self.movement_rates.values():
            value.set("100")
        for value in self.enabled_inputs.values():
            value.set(True)
        self._updating = False
        self.update_snapshot({}, {})
        self.status.configure(text="Connect to load settings.")
        self._update_controls()

    def _send(self, command: str, data: dict | None = None) -> None:
        if self._pending is not None:
            return
        if not self.link.connected:
            self.status.configure(text="Connect to a controller first.")
            self._update_controls()
            return
        self._request_id += 1
        message: dict = {"cmd": command, "id": self._request_id}
        if data is not None:
            message["data"] = data
        if command == "save_deadzones":
            self._mapping_settings = None
        if not self.link.send(message):
            self.status.configure(text=self.link.last_error or "Controller command failed.")
            self._update_controls()
            return
        self._pending = (command, self._request_id)
        self._timeout = self.after(2000, self._failed)
        self.status.configure(text={
            "get_deadzones": "Reading settings...",
            "save_deadzones": "Saving settings...",
            "test_rumble": "Testing motor...",
        }[command])
        self._update_controls()

    def load(self) -> None:
        self._send("get_deadzones")

    def save(self) -> None:
        if self._loaded:
            limit = self._rumble_value()
            gain = self._rumble_value(gain=True)
            if limit is None or gain is None:
                return
            duration = self.coast_duration.get()
            if not duration.isascii() or not duration.isdecimal() or not 1 <= int(duration) <= 3600:
                self.status.configure(text="Coasting duration must be a whole number from 1 to 3600 seconds.")
                return
            rates = {}
            for name, variable in self.movement_rates.items():
                value = variable.get()
                if not value.isascii() or not value.isdecimal() or not 1 <= int(value) <= 500:
                    self.status.configure(
                        text=f"{name.capitalize()} rate must be a whole number from 1 to 500."
                    )
                    return
                rates[name] = int(value)
            data: dict = {
                axis: value.get() for axis, value in self.values.items()
            }
            data["rein_axis"] = self.rein_axis.get()
            data["stirrup_button"] = self.stirrup_button.get().lower()
            data["enabled_inputs"] = {
                name: value.get() for name, value in self.enabled_inputs.items()
            }
            data["rumble_limit"] = limit
            data["rumble_gain"] = gain
            data["gallop_enabled"] = self.gallop_enabled.get()
            data["movement_rates"] = rates
            data["coasting"] = {
                "enabled": self.coast_enabled.get(), "duration_seconds": int(duration),
            }
            if self._inactivity_supported:
                timeout = self.inactivity_timeout.get()
                if not timeout.isascii() or not timeout.isdecimal() or not 0 <= int(timeout) <= 3600:
                    self.status.configure(text="Inactivity timeout must be a whole number from 0 to 3600 seconds.")
                    return
                data["inactivity_timeout"] = int(timeout)
            self._send("save_deadzones", data)

    def _rumble_value(self, *, gain: bool = False) -> int | None:
        value = (self.rumble_gain if gain else self.rumble_limit).get()
        maximum = 500 if gain else 100
        if not value.isascii() or not value.isdecimal() or not 0 <= int(value) <= maximum:
            name = "gain" if gain else "limit"
            self.status.configure(text=f"Rumble {name} must be a whole number from 0 to {maximum}.")
            return None
        return int(value)

    def test_rumble(self) -> None:
        if self._loaded:
            limit = self._rumble_value()
            if limit is not None:
                self._send("test_rumble", {"level": limit})

    def copy_steam_mapping(self) -> bool:
        if not self.link.connected or not self._loaded or self._pending is not None:
            self.status.configure(text="Connect and load controller settings first.")
            return False
        settings = (self.rein_axis.get(), self.stirrup_button.get())
        if self._mapping_settings is None or settings != self._mapping_settings:
            self.status.configure(text="Save or reload steering and stirrup button settings first.")
            return False
        if settings != ("x", "A"):
            self.status.configure(text="This Steam mapping requires X steering and stirrup tap A.")
            return False
        try:
            self.clipboard_clear()
            self.clipboard_append(WINDOWS_STEAM_MAPPING)
        except tk.TclError as error:
            self.status.configure(text=f"Could not copy Steam mapping: {error}")
            return False
        self.status.configure(text="Windows Steam mapping copied to clipboard.")
        return True

    def _failed(self, error: str | None = None) -> None:
        if self._timeout is not None:
            self.after_cancel(self._timeout)
        command = self._pending[0] if self._pending else ""
        self._timeout = None
        self._pending = None
        if command == "get_deadzones":
            self._loaded = False
        if command in ("get_deadzones", "save_deadzones"):
            self._mapping_settings = None
        if error is None:
            error = ("No response; the save may have succeeded. Reload to check."
                     if command == "save_deadzones"
                     else "No response. Check the connection and reload.")
        self.status.configure(text=error)
        self._update_controls()

    def handle_message(self, msg: dict) -> None:
        if self._pending != (msg.get("cmd"), msg.get("id")):
            return
        if msg.get("ok") is not True:
            self._failed(str(msg.get("error", "Controller command failed.")))
            return
        command = self._pending[0]
        if command == "get_deadzones":
            zones = msg.get("deadzones")
            if isinstance(zones, dict) and "yaw" not in zones:
                self._failed("Controller firmware does not support yaw deadzones; update the firmware.")
                return
            if not isinstance(zones, dict) or any(
                type(zones.get(axis)) is not int or not 0 <= zones[axis] <= 99
                for axis in AXES
            ):
                self._failed("Controller returned invalid deadzones.")
                return
            rein_axis = msg.get("rein_axis")
            if rein_axis is None:
                self._failed("Controller firmware does not support rein axis settings; update the firmware.")
                return
            if rein_axis not in ("x", "yaw"):
                self._failed("Controller returned an invalid rein axis.")
                return
            stirrup_button = msg.get("stirrup_button")
            if stirrup_button is None:
                self._failed("Controller firmware does not support stirrup button settings; update the firmware.")
                return
            if stirrup_button not in ("a", "b", "x", "y"):
                self._failed("Controller returned an invalid stirrup button.")
                return
            enabled_inputs = msg.get("enabled_inputs")
            if enabled_inputs is None:
                self._failed("Controller firmware does not support input settings; update the firmware.")
                return
            if (not isinstance(enabled_inputs, dict) or set(enabled_inputs) != set(INPUTS)
                    or any(type(enabled_inputs[name]) is not bool for name in INPUTS)):
                self._failed("Controller returned invalid input settings.")
                return
            rumble_limit = msg.get("rumble_limit")
            if rumble_limit is None:
                self._failed("Controller firmware does not support rumble settings; update the firmware.")
                return
            if type(rumble_limit) is not int or not 0 <= rumble_limit <= 100:
                self._failed("Controller returned an invalid rumble limit.")
                return
            rumble_gain = msg.get("rumble_gain")
            if rumble_gain is None:
                self._failed("Controller firmware does not support rumble gain; update the firmware.")
                return
            if type(rumble_gain) is not int or not 0 <= rumble_gain <= 500:
                self._failed("Controller returned an invalid rumble gain.")
                return
            gallop_enabled = msg.get("gallop_enabled")
            if gallop_enabled is None:
                self._failed("Controller firmware does not support gallop effect; update the firmware.")
                return
            if type(gallop_enabled) is not bool:
                self._failed("Controller returned an invalid gallop effect setting.")
                return
            movement_rates = msg.get("movement_rates")
            if movement_rates is None:
                self._failed("Controller firmware does not support movement rates; update the firmware.")
                return
            if (not isinstance(movement_rates, dict)
                    or set(movement_rates) != {"acceleration", "deceleration"}
                    or any(type(movement_rates[name]) is not int
                           or not 1 <= movement_rates[name] <= 500
                           for name in ("acceleration", "deceleration"))):
                self._failed("Controller returned invalid movement rates.")
                return
            coasting = msg.get("coasting")
            if coasting is None:
                self._failed("Controller firmware does not support Y coasting settings; update the firmware.")
                return
            if (not isinstance(coasting, dict)
                    or set(coasting) != {"enabled", "duration_seconds"}
                    or type(coasting["enabled"]) is not bool
                    or type(coasting["duration_seconds"]) is not int
                    or not 1 <= coasting["duration_seconds"] <= 3600):
                self._failed("Controller returned invalid Y coasting settings.")
                return
            inactivity = msg.get("inactivity_timeout")
            if "inactivity_timeout" in msg and (
                type(inactivity) is not int or not 0 <= inactivity <= 3600
            ):
                self._failed("Controller returned an invalid inactivity timeout.")
                return
            self._inactivity_supported = "inactivity_timeout" in msg
            self._updating = True
            for axis in AXES:
                self.values[axis].set(zones[axis])
                self._draw(axis)
            self.rein_axis.set(rein_axis)
            self.stirrup_button.set(stirrup_button.upper())
            self.rumble_limit.set(str(rumble_limit))
            self.rumble_gain.set(str(rumble_gain))
            self.gallop_enabled.set(gallop_enabled)
            self.coast_enabled.set(coasting["enabled"])
            self.coast_duration.set(str(coasting["duration_seconds"]))
            self.inactivity_timeout.set(str(inactivity) if self._inactivity_supported else "")
            for name, variable in self.movement_rates.items():
                variable.set(str(movement_rates[name]))
            for name in INPUTS:
                self.enabled_inputs[name].set(enabled_inputs[name])
            self._updating = False
            self._loaded = True
        if command in ("get_deadzones", "save_deadzones"):
            self._mapping_settings = (self.rein_axis.get(), self.stirrup_button.get())
        if self._timeout is not None:
            self.after_cancel(self._timeout)
        self._timeout = None
        self._pending = None
        message = {
            "get_deadzones": "Settings loaded. Shaded: proposed; blue: raw; orange: output.",
            "save_deadzones": "Settings saved.",
            "test_rumble": "Motor test started.",
        }[command]
        if command in ("get_deadzones", "save_deadzones") and not self._inactivity_supported:
            message += " Update firmware to configure inactivity timeout."
        self.status.configure(text=message)
        self._update_controls()
