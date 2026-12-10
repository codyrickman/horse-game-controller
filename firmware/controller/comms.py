"""Serial link to the companion app.

Boilerplate: a simple line-based JSON protocol over the USB CDC
serial port. The companion app sends commands; the firmware replies
and can stream live sensor data.

Protocol (newline-delimited JSON):
  {"cmd": "ping"}                         -> {"ok": true, "pong": true}
  {"cmd": "stream", "enable": true}       -> live {"raw": ..., "cal": ...} frames
  {"cmd": "get_calibration"}              -> {"ok": true, "calibration": {...}}
  {"cmd": "set_calibration", "data": {}}  -> {"ok": true}
  {"cmd": "capture_reins"}                -> signed HX711 readings
  {"cmd": "save_reins", "data": {...}}    -> persist rein calibration
  {"cmd": "capture_stirrup"}              -> signed left stirrup HX711 reading
  {"cmd": "save_stirrup", "data": {...}}  -> persist left stirrup calibration
  {"cmd": "get_deadzones"}                -> read deadzones and control settings
  {"cmd": "save_deadzones", "data": {...}} -> persist deadzones and control settings
  {"cmd": "reset_controller"}             -> acknowledge and reboot
"""

import config
import json
import sys
import time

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

    def poll(self, raw: dict, calibrated: dict, calibration, sensors) -> None:
        """Process any pending command and emit a stream frame if enabled."""
        line = self._readline_nonblocking()
        if line:
            self._handle(line, calibration, sensors)
        if self.streaming:
            print(json.dumps({"raw": raw, "cal": calibrated}))

    def _readline_nonblocking(self):
        if self._poll and self._poll.poll(0):
            return sys.stdin.readline().strip()
        return None

    def _handle(self, line: str, calibration, sensors) -> None:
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
            data = msg.get("data", calibration.data)
            try:
                if not isinstance(data, dict):
                    raise ValueError("Calibration must be an object")
                if "deadzones" in data:
                    calibration.validate_deadzones(data["deadzones"])
                if "rein_axis" in data:
                    calibration.validate_rein_axis(data["rein_axis"])
                if "stirrup_button" in data:
                    calibration.validate_stirrup_button(data["stirrup_button"])
            except ValueError as error:
                print(json.dumps({"ok": False, "error": str(error)}))
            else:
                calibration.data = data
                print(json.dumps({"ok": True}))
        elif cmd == "capture_reins":
            readings = sensors.rein_readings()
            if readings is None:
                print(json.dumps({
                    "cmd": cmd, "id": msg.get("id"), "ok": False,
                    "error": "Both HX711 sensors must be connected and ready.",
                }))
            else:
                print(json.dumps({"cmd": cmd, "id": msg.get("id"),
                                  "ok": True, "readings": readings}))
        elif cmd == "save_reins":
            try:
                calibration.save_reins(msg.get("data"), config.CALIBRATION_FILE)
            except (ValueError, OSError) as error:
                print(json.dumps({"cmd": cmd, "id": msg.get("id"),
                                  "ok": False, "error": str(error)}))
            else:
                print(json.dumps({"cmd": cmd, "id": msg.get("id"), "ok": True}))
        elif cmd == "capture_stirrup":
            reading = sensors.stirrup_reading()
            if reading is None:
                print(json.dumps({"cmd": cmd, "id": msg.get("id"), "ok": False,
                                  "error": "Left stirrup HX711 must be connected and ready."}))
            else:
                print(json.dumps({"cmd": cmd, "id": msg.get("id"), "ok": True,
                                  "reading": reading}))
        elif cmd == "save_stirrup":
            try:
                calibration.save_stirrup(msg.get("data"), config.CALIBRATION_FILE)
            except (ValueError, OSError) as error:
                print(json.dumps({"cmd": cmd, "id": msg.get("id"),
                                  "ok": False, "error": str(error)}))
            else:
                print(json.dumps({"cmd": cmd, "id": msg.get("id"), "ok": True}))
        elif cmd == "get_deadzones":
            try:
                zones = calibration.deadzones()
                rein_axis = calibration.rein_axis()
                stirrup_button = calibration.stirrup_button()
            except ValueError as error:
                print(json.dumps({"cmd": cmd, "id": msg.get("id"),
                                  "ok": False, "error": str(error)}))
            else:
                print(json.dumps({"cmd": cmd, "id": msg.get("id"),
                                  "ok": True, "deadzones": zones, "rein_axis": rein_axis,
                                  "stirrup_button": stirrup_button}))
        elif cmd == "save_deadzones":
            try:
                calibration.save_deadzones(msg.get("data"), config.CALIBRATION_FILE)
            except (ValueError, OSError) as error:
                print(json.dumps({"cmd": cmd, "id": msg.get("id"),
                                  "ok": False, "error": str(error)}))
            else:
                print(json.dumps({"cmd": cmd, "id": msg.get("id"), "ok": True}))
        elif cmd == "reset_controller":
            import machine  # type: ignore[import-not-found]

            print(json.dumps({"cmd": cmd, "id": msg.get("id"), "ok": True}))
            time.sleep_ms(250)
            machine.reset()
        else:
            print(json.dumps({"ok": False, "error": "unknown cmd"}))
