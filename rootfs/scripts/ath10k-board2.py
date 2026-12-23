#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""ath10k board-2.bin (board API 2) files.

  ath10k-board2.py pack <board data> <board name> <board-2.bin>   one entry with that name
  ath10k-board2.py list <board-2.bin>                             the entry names, one per line

ath10k looks for board data in <fw dir>/<DT firmware-name>/board-2.bin before <fw dir>/board-2.bin and
picks the entry whose name is "bus=snoc,qmi-board-id=<id>,qmi-chip-id=<id>[,variant=<DT
qcom,calibration-variant>]". The layout (drivers/net/wireless/ath/ath10k/core.c, ath10k_core_search_bd):
the magic "QCA-ATH10K-BOARD\\0" padded to 4 bytes, then IEs of <u32 id, u32 len, data padded to 4>;
an ATH10K_BD_IE_BOARD (0) IE holds a BOARD_NAME (0) and a BOARD_DATA (1) IE.
"""
import struct
import sys

MAGIC = b'QCA-ATH10K-BOARD\0'
IE_BOARD, IE_BOARD_NAME, IE_BOARD_DATA = 0, 0, 1


def pad4(b):
    return b + b'\0' * (-len(b) % 4)


def ie(ie_id, data):
    return struct.pack('<II', ie_id, len(data)) + pad4(data)


def pack(data, name):
    if not data:
        raise ValueError('empty board data')
    if not name.isascii() or not name.isprintable() or not name:
        raise ValueError(f'board name {name!r} is not printable ASCII')
    return pad4(MAGIC) + ie(IE_BOARD, ie(IE_BOARD_NAME, name.encode()) + ie(IE_BOARD_DATA, data))


def ies(buf):
    off = 0
    while off + 8 <= len(buf):
        ie_id, n = struct.unpack_from('<II', buf, off)
        if off + 8 + n > len(buf):
            raise ValueError(f'IE {ie_id} at {off} runs past the end')
        yield ie_id, buf[off + 8:off + 8 + n]
        off += 8 + n + (-n % 4)


def entries(buf):
    """[(name, board data)] of the BOARD IEs."""
    if not buf.startswith(MAGIC):
        raise ValueError('not a board-2.bin (magic)')
    out = []
    for ie_id, body in ies(buf[len(pad4(MAGIC)):]):
        if ie_id != IE_BOARD:
            continue
        sub = dict(ies(body))
        out.append((sub.get(IE_BOARD_NAME, b'').decode('ascii', 'replace'), sub.get(IE_BOARD_DATA)))
    return out


def main(argv):
    if len(argv) == 5 and argv[1] == 'pack':
        with open(argv[2], 'rb') as f:
            out = pack(f.read(), argv[3])
        with open(argv[4], 'wb') as f:
            f.write(out)
    elif len(argv) == 3 and argv[1] == 'list':
        with open(argv[2], 'rb') as f:
            for name, _ in entries(f.read()):
                print(name)
    else:
        sys.exit(__doc__.split('\n\n')[1])


if __name__ == '__main__':
    try:
        main(sys.argv)
    except (OSError, ValueError) as e:
        sys.exit(f'ath10k-board2: {e}')
