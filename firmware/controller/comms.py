"""Serial link to the companion app.

Boilerplate: a simple line-based JSON protocol over the USB CDC
serial port. The companion app sends commands; the firmware replies
and can stream live sensor data.

Protocol (newline-delimited JSON):
  {"cmd": "ping"}                         -> {"ok": true, "pong": true}
  {"cmd": "stream", "enable": true}       -> live {"raw": ..., "cal": ...} frames
  {"cmd": "get_calibration"}              -> {"ok": true, "calibration": {...}}
  {"cmd": "set_calibration", "data": {}}  -> {"ok": true}
"""

import json
import sys

try:
    import select
except ImportError:
    select = None


class CompanionLink:
    """Handles companion-app commands over USB serial."""

    def __init__(self):
        self.streaming = False
        if select is not None:
            self._poll = select.poll()
            self._poll.register(sys.stdin, select.POLLIN)
        else:
            self._poll = None

    def poll(self, raw: dict, calibrated: dict, calibration) -> None:
        """Process any pending command and emit a stream frame if enabled."""
        line = self._readline_nonblocking()
        if line:
            self._handle(line, calibration)
        if self.streaming:
            print(json.dumps({"raw": raw, "cal": calibrated}))

    def _readline_nonblocking(self):
        if self._poll and self._poll.poll(0):
            return sys.stdin.readline().strip()
        return None

    def _handle(self, line: str, calibration) -> None:
        try:
            msg = json.loads(line)
        except ValueError:
            print(json.dumps({"ok": False, "error": "bad json"}))
            return

        cmd = msg.get("cmd")
        if cmd == "ping":
            print(json.dumps({"ok": True, "pong": True}))
        elif cmd == "stream":
            self.streaming = bool(msg.get("enable"))
            print(json.dumps({"ok": True}))
        elif cmd == "get_calibration":
            print(json.dumps({"ok": True, "calibration": calibration.data}))
        elif cmd == "set_calibration":
            calibration.data = msg.get("data", calibration.data)
            print(json.dumps({"ok": True}))
        else:
            print(json.dumps({"ok": False, "error": "unknown cmd"}))
