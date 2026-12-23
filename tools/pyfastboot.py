# SPDX-License-Identifier: GPL-2.0-only
"""Minimal client for the bootloader's fastboot over libusb (pyusb), for macOS.

Usage:
  pyfastboot.py getvar <name>
  pyfastboot.py cmd <raw command>            e.g. set_active:a
  pyfastboot.py rawflash <partition> <image> the whole image in one download
"""
import sys

# before the USB module and the device: a mistyped command must not look like one that worked
if len(sys.argv) != {"getvar": 3, "cmd": 3, "rawflash": 4}.get("".join(sys.argv[1:2])):
    sys.exit(__doc__)

import usb.core

VID, PID = 0x18D1, 0x4EE0
EP_OUT, EP_IN = 0x01, 0x81
USB_CHUNK = 1 << 20

dev = usb.core.find(idVendor=VID, idProduct=PID)
if dev is None:
    sys.exit("no device in fastboot")
try:
    dev.set_configuration()
except usb.core.USBError:
    pass


def command(c, timeout=60000):
    dev.write(EP_OUT, c.encode(), timeout=5000)
    while True:
        r = bytes(dev.read(EP_IN, 256, timeout=timeout)).decode(errors="replace")
        tag, body = r[:4], r[4:]
        if tag == "INFO":
            print("  INFO", body)
            continue
        if tag == "FAIL":
            raise SystemExit(f"FAIL {c}: {body}")
        return tag, body


def download(data):
    tag, body = command(f"download:{len(data):08x}")
    if tag != "DATA":
        raise SystemExit(f"download not accepted: {tag}{body}")
    mv = memoryview(data)
    for i in range(0, len(data), USB_CHUNK):
        dev.write(EP_OUT, mv[i:i + USB_CHUNK], timeout=30000)
    return _wait()


def _wait(timeout=60000):
    while True:
        r = bytes(dev.read(EP_IN, 256, timeout=timeout)).decode(errors="replace")
        if r[:4] == "INFO":
            print("  INFO", r[4:])
            continue
        if r[:4] == "FAIL":
            raise SystemExit(f"FAIL: {r[4:]}")
        return r[:4], r[4:]


if __name__ == "__main__":
    op = sys.argv[1]
    if op == "getvar":
        print(command("getvar:" + sys.argv[2]))
    elif op == "cmd":
        print(command(sys.argv[2], timeout=300000))
    elif op == "rawflash":
        download(open(sys.argv[3], "rb").read())
        print(command(f"flash:{sys.argv[2]}", timeout=300000))
