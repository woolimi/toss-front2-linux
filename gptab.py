# SPDX-License-Identifier: GPL-2.0-only
"""Pure GPT parsing and A/B attribute editing (no device I/O).

Qualcomm A/B slot state lives in bits 48..55 of a partition entry's attribute field,
i.e. byte 54 of the 128-byte entry:
  bit 0-1 priority, bit 2 active, bit 3-5 retry count, bit 6 successful, bit 7 unbootable.
ABL rewrites that byte and both CRCs of the GPT header on every boot of an unsuccessful slot.
"""
import struct
import zlib

HEADER_FMT = '<8sIIIIQQQQ16sQIII'          # UEFI GPT header, 92 bytes
HEADER_SIZE = 92
SIGNATURE = b'EFI PART'
REVISION = 0x00010000
HDR_CRC_OFF = 16
ENT_CRC_OFF = 88
ATTR_OFF = 48                              # attribute field inside an entry
AB_BYTE_OFF = ATTR_OFF + 6                 # bits 48..55
NAME_OFF = 56

PRIO_MASK = 0x03
ACTIVE = 0x04
RETRY_SHIFT = 3
RETRY_MASK = 0x07 << RETRY_SHIFT
SUCCESSFUL = 0x40
UNBOOTABLE = 0x80
RETRY_MAX = 7
EDITABLE_BITS = RETRY_MASK | SUCCESSFUL    # plus UNBOOTABLE when a change names it (editable_bits)


class GptError(Exception):
    pass


def crc32(b):
    return zlib.crc32(b) & 0xffffffff


def parse_header(block, lba):
    """Validate the GPT header at the start of `block` (read from `lba`) and return its fields."""
    if len(block) < HEADER_SIZE:
        raise GptError(f'LBA {lba}: short header block')
    (sig, rev, hsz, hcrc, _res, my_lba, alt_lba, first, last, guid,
     ent_lba, n, esz, ecrc) = struct.unpack_from(HEADER_FMT, block)
    if sig != SIGNATURE:
        raise GptError(f'LBA {lba}: signature {sig!r}')
    if rev != REVISION or hsz != HEADER_SIZE:
        raise GptError(f'LBA {lba}: revision 0x{rev:x} / header size {hsz} not supported')
    zeroed = block[:HDR_CRC_OFF] + b'\0\0\0\0' + block[HDR_CRC_OFF + 4:hsz]
    if crc32(zeroed) != hcrc:
        raise GptError(f'LBA {lba}: header CRC 0x{crc32(zeroed):08x} != stored 0x{hcrc:08x}')
    if my_lba != lba:
        raise GptError(f'LBA {lba}: header says it lives at LBA {my_lba}')
    if esz != 128 or not 0 < n <= 1024:
        raise GptError(f'LBA {lba}: unexpected entry layout {n} x {esz}')
    return dict(my_lba=my_lba, alt_lba=alt_lba, first_lba=first, last_lba=last, guid=guid,
                ent_lba=ent_lba, n=n, esz=esz, ent_crc=ecrc, hdr_crc=hcrc)


def entry_blocks(hdr, bs):
    """LBAs covered by the entry array of `hdr`."""
    nblk = -(-hdr['n'] * hdr['esz'] // bs)
    return list(range(hdr['ent_lba'], hdr['ent_lba'] + nblk))


def check_entries(hdr, ents):
    """`ents` is the raw entry-array blocks; validate their CRC against the header."""
    size = hdr['n'] * hdr['esz']
    if len(ents) < size:
        raise GptError('entry array shorter than the header says')
    c = crc32(ents[:size])
    if c != hdr['ent_crc']:
        raise GptError(f'entry-array CRC 0x{c:08x} != stored 0x{hdr["ent_crc"]:08x}')


def check_pair(pri, bak, bs):
    """Primary (LBA 1) and backup headers must describe the same table, and each entry array must
    sit in its own reserved area: primary between LBA 2 and first_lba, backup between last_lba
    and the backup header."""
    for k in ('guid', 'first_lba', 'last_lba', 'n', 'esz'):
        if pri[k] != bak[k]:
            raise GptError(f'primary and backup headers differ in {k}')
    if pri['my_lba'] != 1 or pri['alt_lba'] != bak['my_lba'] or bak['alt_lba'] != 1:
        raise GptError('primary and backup headers do not point at each other')
    pl, bl = entry_blocks(pri, bs), entry_blocks(bak, bs)
    if not (2 <= pl[0] and pl[-1] < pri['first_lba']):
        raise GptError(f'primary entry array LBA {pl[0]}..{pl[-1]} outside 2..{pri["first_lba"] - 1}')
    if not (bak['last_lba'] < bl[0] and bl[-1] < bak['my_lba']):
        raise GptError(f'backup entry array LBA {bl[0]}..{bl[-1]} outside the backup area')


def entry_name(ents, hdr, i):
    off = i * hdr['esz']
    return ents[off + NAME_OFF:off + 128].decode('utf-16le').split('\0', 1)[0]


def find_entry(ents, hdr, name):
    """Index of the one entry named exactly `name`."""
    hits = [i for i in range(hdr['n']) if entry_name(ents, hdr, i) == name]
    if len(hits) != 1:
        raise GptError(f'{len(hits)} entries named {name!r}')
    return hits[0]


def entry_first_lba(ents, hdr, i):
    return struct.unpack_from('<Q', ents, i * hdr['esz'] + 32)[0]


def ab_byte(ents, hdr, i):
    return ents[i * hdr['esz'] + AB_BYTE_OFF]


def decode_ab(b):
    return dict(priority=b & PRIO_MASK, active=int(bool(b & ACTIVE)),
                retry=(b & RETRY_MASK) >> RETRY_SHIFT,
                successful=int(bool(b & SUCCESSFUL)), unbootable=int(bool(b & UNBOOTABLE)))


def fmt_ab(b):
    d = decode_ab(b)
    return (f'0x{b:02x} priority={d["priority"]} active={d["active"]} retry={d["retry"]} '
            f'successful={d["successful"]} unbootable={d["unbootable"]}')


def with_ab(b, retry=None, successful=None, unbootable=None):
    """Attribute byte `b` with only the retry field, successful bit and/or unbootable bit replaced."""
    if retry is not None:
        if not 0 <= retry <= RETRY_MAX:
            raise GptError(f'retry {retry} out of range')
        b = (b & ~RETRY_MASK & 0xff) | (retry << RETRY_SHIFT)
    if successful is not None:
        b = (b | SUCCESSFUL) if successful else (b & ~SUCCESSFUL & 0xff)
    if unbootable is not None:
        b = (b | UNBOOTABLE) if unbootable else (b & ~UNBOOTABLE & 0xff)
    return b


def editable_bits(change):
    """The bits a change (keyword arguments of with_ab) may touch. Priority and active are never among
    them: ABL switches the active slot itself, together with the UFS boot LUN and the type GUIDs."""
    return EDITABLE_BITS | (UNBOOTABLE if change.get('unbootable') is not None else 0)


def set_abs(hdr_block, ents, changes):
    """Return (new header block, new entry-array blocks) for one GPT copy with the attribute byte of
    each entry in `changes` ({index: with_ab keywords}) changed and both CRCs recomputed. Inputs must
    already be validated."""
    hdr = parse_header(hdr_block, struct.unpack_from('<Q', hdr_block, 24)[0])
    check_entries(hdr, ents)
    e = bytearray(ents)
    for index, change in changes.items():
        off = index * hdr['esz'] + AB_BYTE_OFF
        e[off] = with_ab(e[off], **change)
    size = hdr['n'] * hdr['esz']
    h = bytearray(hdr_block)
    struct.pack_into('<I', h, ENT_CRC_OFF, crc32(bytes(e[:size])))
    struct.pack_into('<I', h, HDR_CRC_OFF, 0)
    struct.pack_into('<I', h, HDR_CRC_OFF, crc32(bytes(h[:HEADER_SIZE])))
    new_h, new_e = bytes(h), bytes(e)
    assert_only_ab_changed(hdr_block, ents, new_h, new_e,
                           {i: editable_bits(c) for i, c in changes.items()}, hdr['esz'])
    return new_h, new_e


def assert_only_ab_changed(old_h, old_e, new_h, new_e, allowed, esz):
    """Refuse anything but the two CRC fields and, in the attribute byte of each entry of `allowed`
    ({index: bits}), those bits."""
    if len(old_h) != len(new_h) or len(old_e) != len(new_e):
        raise GptError('block size changed')
    allowed_h = set(range(HDR_CRC_OFF, HDR_CRC_OFF + 4)) | set(range(ENT_CRC_OFF, ENT_CRC_OFF + 4))
    for k in (i for i in range(len(old_h)) if old_h[i] != new_h[i]):
        if k not in allowed_h:
            raise GptError(f'header byte {k} would change')
    bits = {i * esz + AB_BYTE_OFF: b for i, b in allowed.items()}
    for k in (i for i in range(len(old_e)) if old_e[i] != new_e[i]):
        if k not in bits:
            raise GptError(f'entry-array byte {k} would change')
        if (old_e[k] ^ new_e[k]) & ~bits[k] & 0xff:
            raise GptError('a bit other than the ones to edit would change')
