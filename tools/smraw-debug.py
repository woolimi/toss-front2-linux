#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""smraw-debug.py <smraw.img> <out.img>: a copy of the device's smraw partition with its two debug flags set.

SYSDEBUGMODE makes the bootloader boot unsigned images, APPDEBUGMODE turns adb on (docs/manual.md, Unlock).
Refuses an image that does not have the layout the flags were found in. Prints how many bytes changed.
"""
import sys

SIZE = 64 << 20
FIELDS = {0x000: b'SN=', 0x100: b'CSN=', 0x200: b'PRODUCT='}
FLAGS = {0x300: b'SYSDEBUGMODE=true\0', 0x400: b'APPDEBUGMODE=true\0'}


def set_flags(img):
    if len(img) != SIZE:
        raise ValueError(f'{len(img)} bytes, expected {SIZE}')
    for off, want in FIELDS.items():
        if not img.startswith(want, off):
            raise ValueError(f'no {want.decode()} at {off:#x}')
    out = bytearray(img)
    for off, flag in FLAGS.items():
        if any(img[off:off + len(flag)]):
            raise ValueError(f'{off:#x} is not empty')
        out[off:off + len(flag)] = flag
    return bytes(out)


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    src, dst = sys.argv[1:]
    try:
        with open(src, 'rb') as f:
            img = f.read()
        out = set_flags(img)
    except (OSError, ValueError) as e:
        sys.exit(f'smraw-debug: {src}: {e}; nothing written')
    try:
        with open(dst, 'xb') as f:
            f.write(out)
    except OSError as e:
        sys.exit(f'smraw-debug: {dst}: {e}')
    print(f'{sum(a != b for a, b in zip(img, out))} bytes changed: {dst}')


if __name__ == '__main__':
    main()
