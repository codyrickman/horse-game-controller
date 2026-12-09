#!/usr/bin/env python3
"""Deploy development firmware to a Pico already running MicroPython."""

import argparse
import importlib.util
from pathlib import Path
import runpy
import subprocess
import sys


FIRMWARE_DIR = Path(__file__).resolve().parents[1] / "firmware"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--port", help="Explicit serial port, e.g. /dev/ttyACM0 or COM3")
    target.add_argument("--serial", help="Select a controller by its USB serial number")
    parser.add_argument("--list", action="store_true", help="List USB serial devices only")
    args = parser.parse_args()

    if importlib.util.find_spec("mpremote") is None:
        parser.error("mpremote is required; install it with: python -m pip install mpremote")

    from serial.tools import list_ports

    ports = sorted(list_ports.comports(), key=lambda port: port.device)
    if args.list:
        for port in ports:
            if port.vid is not None and port.pid is not None:
                print(
                    f"{port.device} serial={port.serial_number} "
                    f"manufacturer={port.manufacturer!r} product={port.product!r}"
                )
        return 0

    identity = runpy.run_path(str(FIRMWARE_DIR / "config.py"))
    if args.port:
        port_name = args.port
    else:
        candidates = [
            port
            for port in ports
            if port.manufacturer == identity["USB_MANUFACTURER"]
            and port.product == identity["USB_PRODUCT"]
            and (args.serial is None or port.serial_number == args.serial)
        ]
        if not candidates:
            parser.error(
                "no matching controller found; use --list and --port for the first "
                "deployment to a stock MicroPython Pico"
            )
        if len(candidates) != 1:
            parser.error("multiple controllers found; select one with --serial or --port")
        port_name = candidates[0].device

    print(f"Deploying development firmware to {port_name}", flush=True)
    # Avoid soft reset: runtime USB descriptors would disconnect the serial port.
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "mpremote",
            "connect",
            port_name,
            "resume",
            "cp",
            "-r",
            "boot.py",
            "main.py",
            "config.py",
            "controller",
            ":",
            "+",
            "reset",
        ],
        cwd=FIRMWARE_DIR,
        check=False,
    )
    if result.returncode:
        print("Firmware deployment failed; see mpremote output above.", file=sys.stderr)
        return result.returncode
    print("Firmware copied and hard reset requested. The USB port may re-enumerate.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
