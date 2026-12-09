"""Controller charts discovered from streamed raw/calibrated snapshots."""

from collections import deque
from dataclasses import dataclass, field
import math
import tkinter as tk
from tkinter import ttk


HISTORY_LENGTH = 120
RAW_COLOR = "#2878b5"
CAL_COLOR = "#d26b20"


def numeric(value: object) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            result = float(value)
        except OverflowError:
            return None
        if math.isfinite(result):
            return result
    return None


@dataclass
class AxisHistory:
    samples: deque[tuple[float | None, float | None]] = field(
        default_factory=lambda: deque(maxlen=HISTORY_LENGTH)
    )

    def bounds(self, channel: int) -> tuple[float, float]:
        values = [sample[channel] for sample in self.samples if sample[channel] is not None]
        if not values:
            return 0.0, 1.0
        return min(values), max(values)

    def position(self, value: float, channel: int) -> float:
        low, high = self.bounds(channel)
        if low == high:
            return 0.5
        span = high - low
        if math.isfinite(span):
            return (value - low) / span
        # Halving avoids overflow for finite values near the float limits.
        return (value / 2 - low / 2) / (high / 2 - low / 2)


class ControllerState:
    """Bounded history and current buttons for a complete stream snapshot."""

    def __init__(self) -> None:
        self.axes: dict[str, AxisHistory] = {}
        self.buttons: dict[str, bool] = {}
        self.unsupported: list[str] = []

    def update(self, raw: dict[str, object], cal: dict[str, object]) -> None:
        axes: dict[str, AxisHistory] = {}
        buttons: dict[str, bool] = {}
        unsupported = []
        for name in sorted(raw.keys() | cal.keys()):
            value = raw[name] if name in raw else cal[name]
            if isinstance(value, bool) or (
                name.lower().startswith("button") and numeric(value) in (0.0, 1.0)
            ):
                buttons[name] = bool(value)
                continue
            raw_value, cal_value = numeric(raw.get(name)), numeric(cal.get(name))
            if raw_value is None and cal_value is None:
                unsupported.append(name)
                continue
            history = self.axes.get(name, AxisHistory())
            history.samples.append((raw_value, cal_value))
            axes[name] = history
            if any(
                name in source and numeric(source[name]) is None
                for source in (raw, cal)
            ):
                unsupported.append(name)
        self.axes = axes
        self.buttons = buttons
        self.unsupported = unsupported


class ControllerChartsPanel(ttk.Frame):
    """Scrollable gauges, traces, button lights, and selectable XY plot."""

    def __init__(self, parent: tk.Widget) -> None:
        super().__init__(parent)
        self.state = ControllerState()
        self.notice = ttk.Label(
            self, text="Start Streaming to discover controller axes and buttons."
        )
        self.notice.pack(fill=tk.X, padx=4, pady=4)

        controls = ttk.Frame(self)
        controls.pack(fill=tk.X, padx=4)
        self.x_axis = tk.StringVar()
        self.y_axis = tk.StringVar()
        self.selectors = []
        for label, variable in (("XY horizontal:", self.x_axis), ("vertical:", self.y_axis)):
            ttk.Label(controls, text=label).pack(side=tk.LEFT)
            selector = ttk.Combobox(
                controls, textvariable=variable, state="readonly", width=12
            )
            selector.pack(side=tk.LEFT, padx=4)
            selector.bind("<<ComboboxSelected>>", lambda _event: self._draw())
            self.selectors.append(selector)
        ttk.Button(controls, text="Clear History", command=self.clear).pack(side=tk.RIGHT)

        body = ttk.Frame(self)
        body.pack(fill=tk.BOTH, expand=True, padx=4, pady=4)
        self.canvas = tk.Canvas(body, background="white", highlightthickness=0)
        scrollbar = ttk.Scrollbar(body, orient=tk.VERTICAL, command=self.canvas.yview)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.canvas.configure(yscrollcommand=scrollbar.set)
        self.canvas.bind("<Configure>", lambda _event: self._draw())

    def update_snapshot(self, raw: dict[str, object], cal: dict[str, object]) -> None:
        self.state.update(raw, cal)
        names = list(self.state.axes)
        for index, (selector, variable) in enumerate(
            zip(self.selectors, (self.x_axis, self.y_axis))
        ):
            selector["values"] = names
            if variable.get() not in names:
                variable.set(names[min(index, len(names) - 1)] if names else "")
        text = "Observed ranges only; move each axis through its full travel."
        if self.state.unsupported:
            text += " Unsupported/non-finite values: " + ", ".join(self.state.unsupported)
        self.notice.configure(text=text)
        self._draw()

    def clear(self) -> None:
        self.state = ControllerState()
        self.x_axis.set("")
        self.y_axis.set("")
        for selector in self.selectors:
            selector["values"] = []
        self.notice.configure(text="History cleared. Waiting for streamed data.")
        self._draw()

    def _draw(self) -> None:
        canvas = self.canvas
        canvas.delete("all")
        width = max(canvas.winfo_width(), 300)
        top = 12
        for name, pressed in self.state.buttons.items():
            canvas.create_oval(
                12, top, 28, top + 16, fill="#228844" if pressed else "#cccccc"
            )
            canvas.create_text(
                36, top + 8, anchor="w", text=f"{name}: {'Pressed' if pressed else 'Released'}"
            )
            top += 24
        for name, history in self.state.axes.items():
            canvas.create_text(12, top, anchor="nw", text=name, font=("TkDefaultFont", 10, "bold"))
            top += 22
            for channel, label, color in ((0, "Raw", RAW_COLOR), (1, "Cal", CAL_COLOR)):
                value = history.samples[-1][channel]
                low, high = history.bounds(channel)
                text = f"{label}: unavailable"
                if value is not None:
                    text = f"{label}: {value:.5g}   observed [{low:.5g}, {high:.5g}]"
                canvas.create_text(12, top, anchor="nw", text=text, fill=color)
                top += 20
                left, right = 12, width - 12
                canvas.create_rectangle(left, top, right, top + 10, outline="#aaaaaa")
                if value is not None:
                    x = left + history.position(value, channel) * (right - left)
                    canvas.create_line(x, top - 2, x, top + 12, fill=color, width=3)
                top += 22
            left, right, bottom = 12, width - 12, top + 70
            canvas.create_rectangle(left, top, right, bottom, outline="#aaaaaa")
            for channel, color in ((0, RAW_COLOR), (1, CAL_COLOR)):
                segment: list[float] = []
                for index, sample in enumerate(history.samples):
                    value = sample[channel]
                    if value is None:
                        if len(segment) >= 4:
                            canvas.create_line(*segment, fill=color, width=2)
                        segment = []
                        continue
                    x = left + index / (HISTORY_LENGTH - 1) * (right - left)
                    y = bottom - history.position(value, channel) * (bottom - top)
                    segment.extend((x, y))
                if len(segment) >= 4:
                    canvas.create_line(*segment, fill=color, width=2)
            canvas.create_text(
                12, bottom + 4, anchor="nw",
                text=f"Last {HISTORY_LENGTH} samples; raw/cal independently scaled",
            )
            top = bottom + 32
        top = self._draw_xy(width, top)
        canvas.configure(scrollregion=(0, 0, width, top + 12))

    def _draw_xy(self, width: int, top: int) -> int:
        x_history = self.state.axes.get(self.x_axis.get())
        y_history = self.state.axes.get(self.y_axis.get())
        if x_history is None or y_history is None or self.x_axis.get() == self.y_axis.get():
            self.canvas.create_text(
                12, top, anchor="nw", text="Select two different axes for the XY plot."
            )
            return top + 30
        channel = (
            1 if x_history.samples[-1][1] is not None and y_history.samples[-1][1] is not None
            else 0
        )
        self.canvas.create_text(
            12, top, anchor="nw",
            text=f"XY: {self.x_axis.get()} / {self.y_axis.get()} "
                 f"({'calibrated' if channel else 'raw'}; observed-range midpoint)",
        )
        top += 24
        size = min(width - 24, 220)
        left, right, bottom = 12, 12 + size, top + size
        self.canvas.create_rectangle(left, top, right, bottom, outline="#aaaaaa")
        self.canvas.create_line(left, top + size / 2, right, top + size / 2, fill="#dddddd")
        self.canvas.create_line(left + size / 2, top, left + size / 2, bottom, fill="#dddddd")
        x_value, y_value = x_history.samples[-1][channel], y_history.samples[-1][channel]
        if x_value is not None and y_value is not None:
            x = left + x_history.position(x_value, channel) * size
            y = bottom - y_history.position(y_value, channel) * size
            self.canvas.create_oval(x - 4, y - 4, x + 4, y + 4, fill=CAL_COLOR)
        return bottom + 12
