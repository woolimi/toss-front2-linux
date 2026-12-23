#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""dtbo-img.py first <dtbo.img> <out.dtb> | pack <overlay.dtb> <out.img>

first  save the first device tree of an Android dtbo image and print its SHA-256
pack   make a dtbo image that holds one overlay
"""
import hashlib
import struct
import sys

MAGIC = 0xd7b7ab1e
FDT_MAGIC = 0xd00dfeed
HEAD = 32       # the table header and one entry are eight big-endian words each


def first(img):
    if len(img) < HEAD:
        raise ValueError('shorter than a dtbo header')
    magic, _, _, _, count, entries = struct.unpack('>6I', img[:24])
    if magic != MAGIC:
        raise ValueError(f'no dtbo image: magic {magic:#x}')
    if not count or len(img) < entries + 8:
        raise ValueError('no entry in the dtbo image')
    size, off = struct.unpack('>2I', img[entries:entries + 8])
    dtb = img[off:off + size]
    if len(dtb) != size or size < 8 or struct.unpack('>2I', dtb[:8]) != (FDT_MAGIC, size):
        raise ValueError('the first entry is no device tree')
    return dtb


def pack(dtb):
    if dtb[:4] != struct.pack('>I', FDT_MAGIC):
        raise ValueError('not a device tree')
    return (struct.pack('>8I', MAGIC, 2 * HEAD + len(dtb), HEAD, HEAD, 1, HEAD, 4096, 0) +
            struct.pack('>8I', len(dtb), 2 * HEAD, 0, 0, 0, 0, 0, 0) + dtb)


def main():
    if len(sys.argv) != 4 or sys.argv[1] not in ('first', 'pack'):
        sys.exit(__doc__)
    cmd, src, dst = sys.argv[1:]
    try:
        with open(src, 'rb') as f:
            out = {'first': first, 'pack': pack}[cmd](f.read())
    except (OSError, ValueError) as e:
        sys.exit(f'dtbo-img: {src}: {e}; nothing written')
    with open(dst, 'wb') as f:
        f.write(out)
    print(f'{hashlib.sha256(out).hexdigest()}  {dst}')


if __name__ == '__main__':
    main()
