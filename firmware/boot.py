"""Boot configuration for the horse game controller (RPi Pico 2).

Runs once on power-up before main.py. Keep this minimal: low-level
setup such as USB configuration belongs here.
"""

from controller.hid_report import configure_usb


configure_usb()
