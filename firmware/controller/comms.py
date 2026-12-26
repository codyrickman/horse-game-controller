"""Serial link to the companion app.

Boilerplate: a simple line-based JSON protocol over the USB CDC
serial port. The companion app sends commands; the firmware replies
and can stream live sensor data.

Protocol (newline-delimited JSON):
  {"cmd": "ping"}                         -> {"ok": true, "pong": true}
  {"cmd": "get_version"}                  -> firmware release version
  {"cmd": "stream", "enable": true}       -> live {"raw": ..., "cal": ...} frames
  {"cmd": "get_calibration"}              -> {"ok": true, "calibration": {...}}
  {"cmd": "set_calibration", "data": {}}  -> {"ok": true}
  {"cmd": "capture_reins"}                -> signed HX711 readings
  {"cmd": "save_reins", "data": {...}}    -> persist rein calibration
  {"cmd": "capture_stirrup"}              -> signed left stirrup HX711 reading
  {"cmd": "save_stirrup", "data": {...}}  -> persist left stirrup calibration
  {"cmd": "capture_stirrups"}             -> signed readings from both stirrups
  {"cmd": "start_stirrup_capture", "live": true} -> record and stream raw samples
  {"cmd": "finish_stirrup_capture"}       -> return recorded samples
  {"cmd": "save_stirrups", "data": {...}} -> persist both calibrations and thresholds
  {"cmd": "get_stirrup_sensitivity"}      -> read tap sensitivity and calibration status
  {"cmd": "save_stirrup_sensitivity", "data": 1..5} -> persist tap sensitivity
  {"cmd": "get_deadzones"}                -> read deadzones and control settings
  {"cmd": "save_deadzones", "data": {...}} -> persist deadzones and control settings
  {"cmd": "test_rumble", "data": {"level": 0..100}} -> 500 ms motor test
  {"cmd": "reset_controller"}             -> acknowledge and reboot
"""

import config
import json
import sys
import time
from controller.version import VERSION

try:
    import select
except ImportError:
    select = None


class CompanionLink:
    """Handles companion-app commands over USB serial."""

    def __init__(self, rumble=None):
        self.rumble = rumble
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
        elif cmd == "get_version":
            print(json.dumps({"cmd": cmd, "id": msg.get("id"), "ok": True,
                              "version": VERSION}))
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
                if "stirrup_thresholds" in data:
                    calibration.validate_stirrup_thresholds(data["stirrup_thresholds"])
                if "stirrup_sensitivity" in data:
                    calibration.validate_stirrup_sensitivity(data["stirrup_sensitivity"])
                if "enabled_inputs" in data:
                    calibration.validate_enabled_inputs(data["enabled_inputs"])
                if "rumble_limit" in data:
                    calibration.validate_rumble_limit(data["rumble_limit"])
                if "rumble_gain" in data:
                    calibration.validate_rumble_gain(data["rumble_gain"])
                if "gallop_enabled" in data:
                    calibration.validate_gallop_enabled(data["gallop_enabled"])
                if "movement_rates" in data:
                    calibration.validate_movement_rates(data["movement_rates"])
                if "coasting" in data:
                    calibration.validate_coasting(data["coasting"])
                if "inactivity_timeout" in data:
                    calibration.validate_inactivity_timeout(data["inactivity_timeout"])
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
        elif cmd == "capture_stirrups":
            readings = sensors.stirrup_readings()
            if readings is None:
                print(json.dumps({"cmd": cmd, "id": msg.get("id"), "ok": False,
                                  "error": "Both stirrup sensors must be connected and ready."}))
            else:
                print(json.dumps({"cmd": cmd, "id": msg.get("id"), "ok": True,
                                  "readings": readings}))
        elif cmd in ("start_stirrup_capture", "finish_stirrup_capture"):
            try:
                if cmd == "start_stirrup_capture":
                    if msg.get("live") is True:
                        sensors.start_stirrup_capture(msg.get("id"))
                    else:
                        sensors.start_stirrup_capture()
                    result = {"cmd": cmd, "id": msg.get("id"), "ok": True}
                else:
                    result = {"cmd": cmd, "id": msg.get("id"), "ok": True,
                              "samples": sensors.finish_stirrup_capture()}
            except ValueError as error:
                result = {"cmd": cmd, "id": msg.get("id"), "ok": False, "error": str(error)}
            print(json.dumps(result))
        elif cmd == "save_stirrups":
            try:
                calibration.save_stirrups(msg.get("data"), config.CALIBRATION_FILE)
            except (ValueError, OSError) as error:
                print(json.dumps({"cmd": cmd, "id": msg.get("id"),
                                  "ok": False, "error": str(error)}))
            else:
                print(json.dumps({"cmd": cmd, "id": msg.get("id"), "ok": True}))
        elif cmd == "get_stirrup_sensitivity":
            try:
                sensitivity = calibration.stirrup_sensitivity()
                calibrated = calibration.stirrup_thresholds() is not None
            except ValueError as error:
                print(json.dumps({"cmd": cmd, "id": msg.get("id"),
                                  "ok": False, "error": str(error)}))
            else:
                print(json.dumps({"cmd": cmd, "id": msg.get("id"), "ok": True,
                                  "sensitivity": sensitivity, "calibrated": calibrated}))
        elif cmd == "save_stirrup_sensitivity":
            try:
                calibration.save_stirrup_sensitivity(msg.get("data"), config.CALIBRATION_FILE)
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
                enabled_inputs = calibration.enabled_inputs()
                rumble_limit = calibration.rumble_limit()
                rumble_gain = calibration.rumble_gain()
                gallop_enabled = calibration.gallop_enabled()
                movement_rates = calibration.movement_rates()
                coasting = calibration.coasting()
                inactivity_timeout = calibration.inactivity_timeout()
            except ValueError as error:
                print(json.dumps({"cmd": cmd, "id": msg.get("id"),
                                  "ok": False, "error": str(error)}))
            else:
                print(json.dumps({"cmd": cmd, "id": msg.get("id"),
                                  "ok": True, "deadzones": zones, "rein_axis": rein_axis,
                                  "stirrup_button": stirrup_button,
                                  "enabled_inputs": enabled_inputs, "rumble_limit": rumble_limit,
                                  "rumble_gain": rumble_gain, "gallop_enabled": gallop_enabled,
                                  "movement_rates": movement_rates, "coasting": coasting,
                                  "inactivity_timeout": inactivity_timeout}))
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
        elif cmd == "test_rumble":
            try:
                data = msg.get("data")
                if not isinstance(data, dict):
                    raise ValueError("Rumble test requires a level.")
                level = calibration.validate_rumble_limit(data.get("level"))
                if self.rumble is None:
                    raise ValueError("Rumble motor is unavailable.")
                if sensors.inactive is True:
                    raise ValueError("Move a sensor before testing the motor.")
                self.rumble.test(level)
            except (ValueError, OSError) as error:
                print(json.dumps({"cmd": cmd, "id": msg.get("id"), "ok": False,
                                  "error": str(error)}))
            else:
                print(json.dumps({"cmd": cmd, "id": msg.get("id"), "ok": True}))
        else:
            print(json.dumps({"ok": False, "error": "unknown cmd"}))
