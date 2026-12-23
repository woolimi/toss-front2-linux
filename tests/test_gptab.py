# SPDX-License-Identifier: GPL-2.0-only
"""Offline tests for gptab.py: python3 -m unittest discover -s tests

fixtures/sde-primary-retryN.bin are LBA 0..5 (4096-byte blocks) of the device's sde, read from
Linux after consecutive boots in which ABL itself counted boot_a down (retry 6 -> 2). The disk GUID and
the unique partition GUIDs are made-up values with both CRCs recomputed; type GUIDs, names, ranges and
attributes are as read.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
import gptab  # noqa: E402

BS = 4096
FIX = os.path.join(os.path.dirname(__file__), 'fixtures')


def load(retry):
    with open(os.path.join(FIX, f'sde-primary-retry{retry}.bin'), 'rb') as f:
        d = f.read()
    hdr = gptab.parse_header(d[BS:2 * BS], 1)
    lbas = gptab.entry_blocks(hdr, BS)
    ents = d[lbas[0] * BS:(lbas[-1] + 1) * BS]
    return d, hdr, ents


def rehdr(block, **fields):
    """Header block with some fields replaced and its CRC recomputed."""
    import struct
    offs = dict(rev=(8, '<I'), hsz=(12, '<I'), my_lba=(24, '<Q'), alt_lba=(32, '<Q'),
                first_lba=(40, '<Q'), last_lba=(48, '<Q'), ent_lba=(72, '<Q'), n=(80, '<I'),
                esz=(84, '<I'), ent_crc=(88, '<I'), sig=(0, '8s'), guid=(56, '16s'))
    h = bytearray(block)
    for k, v in fields.items():
        struct.pack_into(offs[k][1], h, offs[k][0], v)
    struct.pack_into('<I', h, 16, 0)
    struct.pack_into('<I', h, 16, gptab.crc32(bytes(h[:92])))
    return bytes(h)


def backup_of(hblock, nblocks=786432, nent_blocks=3):
    """The backup header that pairs with primary header block `hblock` on a disk of `nblocks`."""
    return rehdr(hblock, my_lba=nblocks - 1, alt_lba=1, ent_lba=nblocks - 1 - nent_blocks)


class FixtureTest(unittest.TestCase):
    def test_fixtures_valid(self):
        for r in range(2, 7):
            d, hdr, ents = load(r)
            gptab.check_entries(hdr, ents)
            i = gptab.find_entry(ents, hdr, 'boot_a')
            ab = gptab.decode_ab(gptab.ab_byte(ents, hdr, i))
            self.assertEqual((ab['retry'], ab['successful'], ab['active'], ab['priority']), (r, 0, 1, 3))
            j = gptab.find_entry(ents, hdr, 'boot_b')
            self.assertEqual(gptab.ab_byte(ents, hdr, j), 0x7a)

    def test_reproduces_abl_decrement(self):
        """set_abs must turn each dump into ABL's next dump byte for byte."""
        for r in range(6, 2, -1):
            old, hdr, ents = load(r)
            new, _, _ = load(r - 1)
            i = gptab.find_entry(ents, hdr, 'boot_a')
            h2, e2 = gptab.set_abs(old[BS:2 * BS], ents, {i: dict(retry=r - 1)})
            lbas = gptab.entry_blocks(hdr, BS)
            built = old[:BS] + h2 + e2 + old[(lbas[-1] + 1) * BS:]
            self.assertEqual(built, new, f'retry {r} -> {r - 1}')

    def test_round_trip(self):
        d, hdr, ents = load(2)
        i = gptab.find_entry(ents, hdr, 'boot_a')
        h1, e1 = gptab.set_abs(d[BS:2 * BS], ents, {i: dict(retry=7, successful=0)})
        self.assertEqual(gptab.ab_byte(e1, gptab.parse_header(h1, 1), i), 0x3f)
        h2, e2 = gptab.set_abs(h1, e1, {i: dict(successful=1)})
        hdr2 = gptab.parse_header(h2, 1)
        gptab.check_entries(hdr2, e2)
        self.assertEqual(gptab.ab_byte(e2, hdr2, i), 0x7f)
        h3, e3 = gptab.set_abs(h2, e2, {i: dict(retry=2, successful=0)})
        self.assertEqual((h3, e3), (d[BS:2 * BS], ents))


class GuardTest(unittest.TestCase):
    def test_with_ab(self):
        self.assertEqual(gptab.with_ab(0x17, retry=7), 0x3f)
        self.assertEqual(gptab.with_ab(0x3f, successful=1), 0x7f)
        self.assertEqual(gptab.with_ab(0xff, retry=0, successful=0), 0x87)
        with self.assertRaises(gptab.GptError):
            gptab.with_ab(0x17, retry=8)

    def test_refuses_other_changes(self):
        d, hdr, ents = load(2)
        i = gptab.find_entry(ents, hdr, 'boot_a')
        h = d[BS:2 * BS]
        ab = i * 128 + gptab.AB_BYTE_OFF
        cases = [
            (h, ents[:ab] + bytes([ents[ab] ^ 0x01]) + ents[ab + 1:]),   # priority bit
            (h, ents[:ab] + bytes([ents[ab] ^ 0x80]) + ents[ab + 1:]),   # unbootable bit
            (h, ents[:ab + 1] + b'\xaa' + ents[ab + 2:]),                # neighbouring byte
            (h, ents[:0] + b'\x00' + ents[1:]),                          # another entry
            (h[:40] + b'\x99' + h[41:], ents),                           # header field
        ]
        for nh, ne in cases:
            with self.assertRaises(gptab.GptError):
                gptab.assert_only_ab_changed(h, ents, nh, ne, {i: gptab.EDITABLE_BITS}, 128)

    def test_unbootable_needs_to_be_named(self):
        self.assertEqual(gptab.with_ab(0x82, retry=7, successful=1, unbootable=0), 0x7a)
        self.assertEqual(gptab.editable_bits(dict(retry=7)) & gptab.UNBOOTABLE, 0)
        self.assertEqual(gptab.editable_bits(dict(unbootable=0)), 0xf8)

    def test_bad_crc_rejected(self):
        d, hdr, ents = load(2)
        with self.assertRaises(gptab.GptError):
            gptab.check_entries(hdr, ents[:5] + b'\x01' + ents[6:])
        h = d[BS:2 * BS]
        with self.assertRaises(gptab.GptError):
            gptab.parse_header(h[:30] + b'\x01' + h[31:], 1)
        with self.assertRaises(gptab.GptError):
            gptab.parse_header(h, 2)

    def test_exact_name(self):
        d, hdr, ents = load(2)
        with self.assertRaises(gptab.GptError):
            gptab.find_entry(ents, hdr, 'boot')
        with self.assertRaises(gptab.GptError):
            gptab.find_entry(ents, hdr, 'BOOT_A')


class RejectTest(unittest.TestCase):
    def setUp(self):
        d, self.hdr, self.ents = load(2)
        self.h = d[BS:2 * BS]

    def bad(self, **fields):
        with self.assertRaises(gptab.GptError):
            gptab.parse_header(rehdr(self.h, **fields), 1)

    def test_header_rejects(self):
        with self.assertRaises(gptab.GptError):
            gptab.parse_header(self.h[:60], 1)
        self.bad(sig=b'EFI PARX')
        self.bad(rev=0x00020000)
        self.bad(hsz=96)
        self.bad(n=0)
        self.bad(n=1025)
        self.bad(esz=256)
        gptab.parse_header(rehdr(self.h), 1)      # the helper itself keeps a valid header valid

    def test_short_entries(self):
        with self.assertRaises(gptab.GptError):
            gptab.check_entries(self.hdr, self.ents[:-1])

    def test_duplicate_name(self):
        i = gptab.find_entry(self.ents, self.hdr, 'boot_a')
        j = gptab.find_entry(self.ents, self.hdr, 'boot_b')
        e = bytearray(self.ents)
        e[j * 128 + 56:j * 128 + 128] = self.ents[i * 128 + 56:i * 128 + 128]
        with self.assertRaises(gptab.GptError):
            gptab.find_entry(bytes(e), self.hdr, 'boot_a')

    def test_retry_negative_and_size_change(self):
        with self.assertRaises(gptab.GptError):
            gptab.with_ab(0x17, retry=-1)
        i = gptab.find_entry(self.ents, self.hdr, 'boot_a')
        with self.assertRaises(gptab.GptError):
            gptab.assert_only_ab_changed(self.h, self.ents, self.h, self.ents[:-1], {i: gptab.EDITABLE_BITS}, 128)


class PairTest(unittest.TestCase):
    def setUp(self):
        d, self.hdr, _ = load(2)
        self.h = d[BS:2 * BS]
        self.b = backup_of(self.h)

    def pair(self, b):
        gptab.check_pair(self.hdr, gptab.parse_header(b, 786431), BS)

    def test_pair_ok(self):
        self.pair(self.b)

    def test_pair_rejects(self):
        for f in (dict(first_lba=7), dict(last_lba=786425), dict(n=95), dict(alt_lba=2),
                  dict(ent_lba=786426), dict(ent_lba=786429)):
            with self.assertRaises(gptab.GptError, msg=str(f)):
                self.pair(rehdr(self.b, **f))
        with self.assertRaises(gptab.GptError):
            self.pair(rehdr(self.b, guid=bytes(16)))
        pri_far = gptab.parse_header(rehdr(self.h, alt_lba=786430), 1)     # backup is at 786431
        with self.assertRaises(gptab.GptError):
            gptab.check_pair(pri_far, gptab.parse_header(self.b, 786431), BS)
        pri_moved = gptab.parse_header(rehdr(self.h, my_lba=2), 2)
        with self.assertRaises(gptab.GptError):
            gptab.check_pair(pri_moved, gptab.parse_header(self.b, 786431), BS)
        bad_pri = gptab.parse_header(rehdr(self.h, ent_lba=4), 1)      # array would run into LBA 6
        with self.assertRaises(gptab.GptError):
            gptab.check_pair(bad_pri, gptab.parse_header(self.b, 786431), BS)


if __name__ == '__main__':
    unittest.main()
