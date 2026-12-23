# SPDX-License-Identifier: GPL-2.0-only
"""Offline tests for slot-mark.py against an in-memory disk built from the fixtures."""
import importlib.util
import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, '..'))
import gptab  # noqa: E402
from test_gptab import BS, FIX, backup_of, rehdr  # noqa: E402

_spec = importlib.util.spec_from_file_location('slot_mark', os.path.join(HERE, '..', 'slot-mark.py'))
sm = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sm)

NBLK = 786432


class FakeDisk:
    """The parts of slot-mark's Disk that read_gpt/mark/save_dump use."""

    def __init__(self, ab=None, fail=None, ab_b=None):
        """fail: {n: 'before'|'after'|'garbage'|'interrupt'|callable} makes the n-th write_block
        call (0-based, rollbacks included) fail before its dd, after it landed, after it left a
        wrong block, or raise KeyboardInterrupt during the dd; a callable runs on the disk before
        the call and may raise."""
        with open(os.path.join(FIX, 'sde-primary-retry2.bin'), 'rb') as f:
            d = f.read()
        h, ents = d[BS:2 * BS], d[2 * BS:5 * BS]
        hdr = gptab.parse_header(h, 1)
        i = gptab.find_entry(ents, hdr, 'boot_a')
        if ab is not None or ab_b is not None:      # set the bytes directly, bypassing set_abs's guard
            e = bytearray(ents)
            for name, v in (('boot_a', ab), ('boot_b', ab_b)):
                if v is not None:
                    e[gptab.find_entry(ents, hdr, name) * 128 + gptab.AB_BYTE_OFF] = v
            ents = bytes(e)
            h = rehdr(h, ent_crc=gptab.crc32(ents[:hdr['n'] * 128]))
        self.blocks = {k: d[k * BS:(k + 1) * BS] for k in range(6)}
        self.blocks[1] = h
        for k in range(3):
            self.blocks[2 + k] = ents[k * BS:(k + 1) * BS]
            self.blocks[NBLK - 4 + k] = ents[k * BS:(k + 1) * BS]
        self.blocks[NBLK - 5] = bytes(BS)
        self.blocks[NBLK - 1] = backup_of(h)
        self.dev, self.part, self.partno, self.nblocks = '/dev/sde', 'sde53', i + 1, NBLK
        self.part_start = gptab.entry_first_lba(ents, hdr, i)
        self.writes, self.calls, self.fail = [], 0, fail or {}

    def read(self, lba, n):
        return b''.join(self.blocks[k] for k in range(lba, lba + n))

    def write_block(self, lba, allowed, new):
        how = self.fail.get(self.calls)
        self.calls += 1
        if callable(how):
            how(self)
        if how == 'before':
            raise sm.NotWritten(f'LBA {lba}: telnet closed before writing')
        if how == 'interrupt':
            raise KeyboardInterrupt
        if how == 'garbage':
            self.blocks[lba] = b'\xee' * BS
            raise RuntimeError(f'LBA {lba}: readback mismatch')
        if allowed is not None and self.blocks[lba] not in allowed:
            raise sm.Changed(f'LBA {lba} changed since it was read; nothing written there')
        if self.blocks[lba] == new:
            return False
        self.blocks[lba] = new
        if how == 'after':
            raise RuntimeError(f'LBA {lba}: readback mismatch')
        self.writes.append(lba)
        return True


def quiet(f, *a, **k):
    with redirect_stdout(io.StringIO()):
        return f(*a, **k)


class MarkBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def dumped(self, disk):
        pri, bak = sm.read_gpt(disk)
        quiet(sm.save_dump, disk, pri, self.root)
        return pri, bak


class MarkTest(MarkBase):
    def state(self, disk):
        pri, bak = sm.read_gpt(disk)
        return pri.ab(), bak.ab()

    def test_trial_then_good(self):
        disk = FakeDisk()
        pri, bak = self.dumped(disk)
        w = quiet(sm.mark, disk, pri, bak, 'trial', self.root)
        self.assertEqual(w, [3, 1, NBLK - 3, NBLK - 1])      # entry block before header, primary first
        self.assertEqual(self.state(disk), (0x3f, 0x3f))
        pri, bak = sm.read_gpt(disk)
        quiet(sm.mark, disk, pri, bak, 'good', self.root)
        self.assertEqual(self.state(disk), (0x7f, 0x7f))
        pri, bak = sm.read_gpt(disk)
        self.assertEqual(quiet(sm.mark, disk, pri, bak, 'good', self.root), [])
        untouched = FakeDisk()
        for k in disk.blocks:
            if k not in (1, 3, NBLK - 3, NBLK - 1):
                self.assertEqual(disk.blocks[k], untouched.blocks[k], k)

    def test_refuses_without_dump(self):
        disk = FakeDisk()
        pri, bak = sm.read_gpt(disk)
        with self.assertRaises(RuntimeError):
            sm.mark(disk, pri, bak, 'trial', self.root)
        self.assertEqual(disk.writes, [])

    def test_refuses_damaged_or_foreign_dump(self):
        disk = FakeDisk()
        pri, bak = self.dumped(disk)
        d = os.path.join(self.root, os.listdir(self.root)[0])
        with open(os.path.join(d, 'primary-lba0-5.bin'), 'r+b') as f:
            f.write(b'x')
        self.assertIsNone(sm.have_dump(pri, self.root))
        quiet(sm.save_dump, disk, pri, os.path.join(self.root, 'other'))
        other = os.path.join(self.root, 'other', os.listdir(os.path.join(self.root, 'other'))[0])
        with open(os.path.join(other, 'info.txt'), 'w') as f:
            f.write('disk /dev/sde guid 00\n')
        self.assertIsNone(sm.have_dump(pri, os.path.join(self.root, 'other')))

    def test_refuses_unbootable(self):
        disk = FakeDisk(ab=0x97)
        pri, bak = self.dumped(disk)
        with self.assertRaises(RuntimeError):
            sm.mark(disk, pri, bak, 'trial', self.root)
        self.assertEqual(disk.writes, [])

    def test_refuses_diverged_copies(self):
        disk = FakeDisk()
        pri, bak = self.dumped(disk)
        bak.ents = bak.ents[:100] + b'\x01' + bak.ents[101:]
        with self.assertRaises(RuntimeError):
            sm.mark(disk, pri, bak, 'trial', self.root)
        self.assertEqual(disk.writes, [])

    def test_failure_rolls_the_copy_back(self):
        """The primary header write (call 1) lands but fails its readback: both primary blocks
        go back to what was read and the disk is as before."""
        disk = FakeDisk(fail={1: 'after'})
        pri, bak = self.dumped(disk)
        with self.assertRaises(RuntimeError) as cm:
            quiet(sm.mark, disk, pri, bak, 'trial', self.root)
        self.assertIn('rolled the primary copy back (restored LBA [3, 1], already as read LBA []); '
                      'still written: LBA none', str(cm.exception))
        self.assertEqual(disk.blocks, FakeDisk().blocks)

    def test_failure_before_dd_leaves_block(self):
        disk = FakeDisk(fail={0: 'before'})
        pri, bak = self.dumped(disk)
        with self.assertRaises(RuntimeError) as cm:
            quiet(sm.mark, disk, pri, bak, 'trial', self.root)
        self.assertIn('restored LBA [], already as read LBA []); still written: LBA none', str(cm.exception))
        self.assertEqual(disk.blocks, FakeDisk().blocks)

    def test_block_changed_by_someone_else_is_left_alone(self):
        disk = FakeDisk()
        pri, bak = self.dumped(disk)
        disk.blocks[3] = b'\x55' * BS
        with self.assertRaises(RuntimeError) as cm:
            quiet(sm.mark, disk, pri, bak, 'trial', self.root)
        self.assertIn('primary GPT copy: LBA [3] changed by someone else and left alone; restored '
                      'LBA [], already as read LBA []; still written: LBA none', str(cm.exception))
        self.assertEqual(disk.blocks[3], b'\x55' * BS)
        self.assertEqual(disk.writes, [])

    def test_rollback_continues_past_a_foreign_block(self):
        """Our entry block is changed by someone else, then our header write lands but fails:
        the header still goes back and the foreign block is left alone."""
        def meddle(d):
            d.blocks[3] = b'\x55' * BS
        disk = FakeDisk(fail={1: 'after', 2: meddle})
        pri, bak = self.dumped(disk)
        with self.assertRaises(RuntimeError) as cm:
            quiet(sm.mark, disk, pri, bak, 'trial', self.root)
        self.assertIn('LBA [3] changed by someone else and left alone; restored LBA [1]', str(cm.exception))
        self.assertIn('still written: LBA none', str(cm.exception))
        self.assertEqual(disk.blocks[1], FakeDisk().blocks[1])
        self.assertEqual(disk.blocks[3], b'\x55' * BS)

    def test_unchecked_block_is_not_rolled_back(self):
        """The header write fails before its dd (e.g. the precheck's telnet broke) while someone
        else had changed the header: it is not rolled back over, our entry block is."""
        def meddle_and_fail(d):
            d.blocks[1] = b'\x55' * BS
            raise sm.NotWritten('LBA 1: telnet closed before writing')
        disk = FakeDisk(fail={1: meddle_and_fail})
        pri, bak = self.dumped(disk)
        with self.assertRaises(RuntimeError) as cm:
            quiet(sm.mark, disk, pri, bak, 'trial', self.root)
        self.assertIn('rolled the primary copy back (restored LBA [3]', str(cm.exception))
        self.assertEqual(disk.blocks[1], b'\x55' * BS)
        self.assertEqual(disk.blocks[3], FakeDisk().blocks[3])

    def test_garbage_write_is_rolled_back(self):
        disk = FakeDisk(fail={1: 'garbage'})
        pri, bak = self.dumped(disk)
        with self.assertRaises(RuntimeError) as cm:
            quiet(sm.mark, disk, pri, bak, 'trial', self.root)
        self.assertIn('restored LBA [3, 1]', str(cm.exception))
        self.assertEqual(disk.blocks, FakeDisk().blocks)

    def test_refused_block_is_not_rolled_back(self):
        """The header was changed by someone else before our write: it is refused and left
        alone, and our entry block is restored."""
        def meddle(d):
            d.blocks[1] = rehdr(d.blocks[1])[:200] + b'\x55' + d.blocks[1][201:]
        disk = FakeDisk(fail={1: meddle})
        pri, bak = self.dumped(disk)
        with self.assertRaises(RuntimeError) as cm:
            quiet(sm.mark, disk, pri, bak, 'trial', self.root)
        foreign = disk.blocks[1]
        self.assertIn('LBA [1] changed by someone else and left alone; restored LBA [3]', str(cm.exception))
        self.assertEqual(disk.blocks[3], FakeDisk().blocks[3])
        self.assertEqual(disk.blocks[1], foreign)
        self.assertEqual(foreign[200], 0x55)

    def test_rollback_write_lands_then_fails(self):
        disk = FakeDisk(fail={1: 'after', 2: 'after'})
        pri, bak = self.dumped(disk)
        with self.assertRaises(RuntimeError) as cm:
            quiet(sm.mark, disk, pri, bak, 'trial', self.root)
        self.assertIn('stopped at LBA 3', str(cm.exception))
        self.assertIn('not checked LBA [1]', str(cm.exception))

    def test_interrupt_during_rollback_is_reported(self):
        disk = FakeDisk(fail={1: 'after', 2: 'interrupt'})
        pri, bak = self.dumped(disk)
        with self.assertRaises(RuntimeError) as cm:
            quiet(sm.mark, disk, pri, bak, 'trial', self.root)
        self.assertIn('stopped at LBA 3', str(cm.exception))
        self.assertIn(self.root, str(cm.exception))

    def test_rerun_after_failure_in_backup(self):
        """Primary done, the backup entry block's dd landed but failed: the backup is rolled
        back, and a rerun accepts copies that differ only in boot_a's retry/successful."""
        disk = FakeDisk(fail={2: 'after'})
        pri, bak = self.dumped(disk)
        with self.assertRaises(RuntimeError) as cm:
            quiet(sm.mark, disk, pri, bak, 'trial', self.root)
        self.assertIn(f'rolled the backup copy back (restored LBA [{NBLK - 3}], already as read LBA []); '
                      f'still written: LBA [3, 1]', str(cm.exception))
        self.assertEqual(self.state(disk), (0x3f, 0x17))
        pri, bak = sm.read_gpt(disk)
        quiet(sm.mark, disk, pri, bak, 'trial', self.root)
        self.assertEqual(self.state(disk), (0x3f, 0x3f))

    def test_failed_rollback_says_so(self):
        disk = FakeDisk(fail={1: 'after', 2: 'before'})
        pri, bak = self.dumped(disk)
        with self.assertRaises(RuntimeError) as cm:
            quiet(sm.mark, disk, pri, bak, 'trial', self.root)
        self.assertIn('rollback of the primary GPT copy stopped at LBA 3', str(cm.exception))
        self.assertIn('not checked LBA [1]', str(cm.exception))
        self.assertIn(self.root, str(cm.exception))

    def test_refuses_backup_differing_in_other_ab_bits(self):
        disk = FakeDisk()
        pri, bak = self.dumped(disk)
        off = bak.slot * 128 + gptab.AB_BYTE_OFF
        for flip in (gptab.UNBOOTABLE, 0x01, gptab.ACTIVE):
            bak.ents = bak.ents[:off] + bytes([pri.ents[off] ^ flip]) + bak.ents[off + 1:]
            with self.assertRaises(RuntimeError):
                sm.mark(disk, pri, bak, 'trial', self.root)
        self.assertEqual(disk.writes, [])

    def test_read_gpt_checks_kernel_partition(self):
        disk = FakeDisk()
        disk.part_start += 1
        with self.assertRaises(SystemExit):
            sm.read_gpt(disk)
        disk = FakeDisk()
        disk.partno += 1
        with self.assertRaises(SystemExit):
            sm.read_gpt(disk)

    def test_read_gpt_checks_disk_end(self):
        disk = FakeDisk()
        disk.nblocks += 1
        with self.assertRaises(SystemExit):
            sm.read_gpt(disk)

    def swap_backup(self, disk, i, j):
        """Swap entries i and j in the backup copy only, CRCs fixed."""
        e = bytearray(disk.read(NBLK - 4, 3))
        a, b = e[i * 128:(i + 1) * 128], e[j * 128:(j + 1) * 128]
        e[i * 128:(i + 1) * 128], e[j * 128:(j + 1) * 128] = b, a
        e = bytes(e)
        for k in range(3):
            disk.blocks[NBLK - 4 + k] = e[k * BS:(k + 1) * BS]
        disk.blocks[NBLK - 1] = rehdr(disk.blocks[NBLK - 1], ent_crc=gptab.crc32(e[:96 * 128]))

    def test_read_gpt_checks_backup_slot(self):
        disk = FakeDisk()
        self.swap_backup(disk, disk.partno - 1, 0)
        with self.assertRaises(SystemExit):
            sm.read_gpt(disk)


class SlotBTest(MarkBase):
    """The commands that involve boot_b, from the states ABL leaves."""

    def both(self, disk):
        r = []
        for c in sm.read_gpt(disk):
            r.append((c.ab(), c.ab(c.other)))
        self.assertEqual(r[0], r[1])
        return r[0]

    def prepared(self, disk):
        # one dump per test: two in the same second would share a directory
        return sm.read_gpt(disk) if os.listdir(self.root) else self.dumped(disk)

    def run_cmd(self, disk, cmd):
        pri, bak = self.prepared(disk)
        quiet(sm.mark, disk, pri, bak, cmd, self.root)
        return self.both(disk)

    def test_rewriting_slot_b(self):
        disk = FakeDisk(ab=0x77, ab_b=0x7a)
        self.assertEqual(self.run_cmd(disk, 'fallback-off'), (0x77, 0x3a))
        self.assertEqual(self.run_cmd(disk, 'fallback-on'), (0x77, 0x7a))

    def test_fallback_and_return(self):
        # after ABL's fallback: boot_a unbootable, boot_b active
        self.assertEqual(self.run_cmd(FakeDisk(ab=0x82, ab_b=0x7f), 'to-a'), (0x7a, 0x07))
        # after fastboot's set_active:a and one boot: boot_a on trial
        self.assertEqual(self.run_cmd(FakeDisk(ab=0x37, ab_b=0x7a), 'good'), (0x77, 0x7a))
        self.assertEqual(self.run_cmd(FakeDisk(ab=0x7f, ab_b=0x82), 'fallback-on'), (0x7f, 0x7a))

    def test_keep_b_sets_one_bit(self):
        for a, b in ((0x7a, 0x3f), (0x7a, 0x37), (0x82, 0x3f)):
            self.assertEqual(self.run_cmd(FakeDisk(ab=a, ab_b=b), 'keep-b'), (a, b | 0x40))
        self.assertIn('unbootable', self.refused('keep-b', ab=0x7a, ab_b=0xbf))

    def differing(self, ab_b):
        """Copies that differ in boot_a: a trial interrupted between them."""
        disk, other = FakeDisk(ab=0x7a, ab_b=ab_b), FakeDisk(ab=0x3a, ab_b=ab_b)
        for lba in range(NBLK - 4, NBLK):
            disk.blocks[lba] = other.blocks[lba]
        return disk

    def test_keep_b_with_the_bit_set_needs_nothing(self):
        for disk in (FakeDisk(ab=0x7a, ab_b=0x7f), self.differing(0x7f)):
            quiet(sm.mark, disk, *sm.read_gpt(disk), 'keep-b', self.root)     # there is no dump
            self.assertEqual(disk.writes, [])

    def test_keep_b_names_the_risk_when_the_copies_differ(self):
        self.dumped(FakeDisk(ab=0x7a, ab_b=0x3f))
        disk = self.differing(0x3f)
        with self.assertRaisesRegex(RuntimeError, 'slot b is no fallback'):
            quiet(sm.mark, disk, *sm.read_gpt(disk), 'keep-b', self.root)
        self.assertEqual(disk.writes, [])

    def test_rewriting_an_unbootable_slot_b(self):
        disk = FakeDisk(ab=0x77, ab_b=0x82)
        self.assertEqual(self.run_cmd(disk, 'fallback-off'), (0x77, 0x82))
        self.assertEqual(self.run_cmd(disk, 'fallback-on'), (0x77, 0x7a))

    def test_never_without_a_bootable_slot(self):
        for b in (0x3a, 0x82, 0xfa):
            self.assertIn('no bootable slot', self.refused('trial', ab=0x77, ab_b=b))
        self.assertIn('not marked successful', self.refused('fallback-off', ab=0x37, ab_b=0x7a))

    def refused(self, cmd, **ab):
        disk = FakeDisk(**ab)
        pri, bak = self.prepared(disk)
        with self.assertRaises(RuntimeError) as cm:
            quiet(sm.mark, disk, pri, bak, cmd, self.root)
        self.assertEqual(disk.writes, [])
        return str(cm.exception)

    def test_commands_belong_to_a_slot(self):
        for cmd in ('trial', 'good', 'fallback-off', 'fallback-on'):
            self.assertIn('slot b is active', self.refused(cmd, ab=0x7a, ab_b=0x7f))
        for cmd in ('to-a', 'keep-b'):
            self.assertIn('slot a is active', self.refused(cmd, ab=0x77, ab_b=0x7a))

    def test_exactly_one_active(self):
        self.assertIn('exactly one', self.refused('good', ab=0x77, ab_b=0x7f))
        self.assertIn('exactly one', self.refused('good', ab=0x73, ab_b=0x7a))

    def test_only_retry_successful_unbootable_change(self):
        for cmd, (slot, _) in sm.CHANGES.items():
            a, b = (0x77, 0x7a) if slot == 'a' else (0x82, 0x7f)
            got = self.run_cmd(FakeDisk(ab=a, ab_b=b), cmd)
            for old, new in zip((a, b), got):
                self.assertEqual((old ^ new) & 0x07, 0, cmd)        # priority and active

    def test_describe(self):
        for ab, ab_b, want in ((0x77, 0x7a, 'Fallback: slot b (rescue)'), (0x77, 0x3a, 'NOT a fallback'),
                               (0x7f, 0x82, 'NOT a fallback'), (0x82, 0x7f, 'active: slot b (rescue)')):
            self.assertIn(want, sm.describe(sm.read_gpt(FakeDisk(ab=ab, ab_b=ab_b))[0]))
        # slot b entered by ABL's own fallback, and by fastboot's set_active:b
        for ab_b, warned in ((0x7f, False), (0x3f, True)):
            text = sm.describe(sm.read_gpt(FakeDisk(ab=0x7a, ab_b=ab_b))[0])
            self.assertEqual('NOT marked successful' in text, warned)


class FakeTelnet:
    """Answers Telnet.ok() from a queue; records the commands."""

    def __init__(self, replies):
        self.replies, self.cmds = list(replies), []

    def ok(self, cmd, tmo=30):
        self.cmds.append(cmd)
        return self.replies.pop(0)


class DiskInitTest(unittest.TestCase):
    def disk(self, reply):
        return sm.Disk(FakeTelnet([reply]))

    def test_ok(self):
        d = self.disk('sde53 sde 53 1312344 4096 6291456\n')
        self.assertEqual((d.dev, d.partno, d.part_start, d.nblocks), ('/dev/sde', 53, 164043, 786432))

    def test_rejects(self):
        for reply in ('sde53 sde 0 1312344 4096 6291456\n',        # partition number
                      'sde53 sde 53 1312344 512 6291456\n',        # logical block size
                      'sde53 mmcblk0 53 1312344 4096 6291456\n',   # not an sdX disk
                      'sde53 sde 53 1312344 4096\n'):              # missing field
            with self.assertRaises(SystemExit, msg=reply):
                self.disk(reply)


class WriteBlockTest(unittest.TestCase):
    OLD, NEW = bytes(BS), b'\x01' * BS

    def disk(self, replies):
        d = sm.Disk.__new__(sm.Disk)
        d.t, d.dev = FakeTelnet(replies), '/dev/sde'
        return d

    @staticmethod
    def h(b):
        import hashlib
        return hashlib.sha256(b).hexdigest() + '  -\n'

    def chunks(self):
        return [''] * (1 - (-len(self.NEW.hex()) // sm.HEX_CHUNK))     # rm + printf lines

    def test_writes_and_verifies(self):
        d = self.disk([self.h(self.OLD)] + self.chunks() + [self.h(self.NEW), '', self.h(self.NEW), ''])
        self.assertTrue(d.write_block(5, [self.OLD], self.NEW))
        self.assertTrue(any('seek=5 count=1 conv=fsync' in c for c in d.t.cmds))

    def test_changed_since_read(self):
        d = self.disk([self.h(b'x')])
        with self.assertRaises(RuntimeError):
            d.write_block(5, [self.OLD, self.NEW], self.OLD)
        self.assertEqual(len(d.t.cmds), 1)

    def test_staged_mismatch_never_writes(self):
        d = self.disk([self.h(self.OLD)] + self.chunks() + [self.h(b'y')])
        with self.assertRaises(RuntimeError):
            d.write_block(5, [self.OLD], self.NEW)
        self.assertFalse(any('of=/dev/sde' in c for c in d.t.cmds))

    def test_already_holds_new_writes_nothing(self):
        d = self.disk([self.h(self.OLD)])
        self.assertFalse(d.write_block(5, [self.OLD, self.NEW], self.OLD))
        self.assertEqual(len(d.t.cmds), 1)

    def test_rollback_over_landed_write(self):
        d = self.disk([self.h(self.NEW)] + self.chunks() + [self.h(self.OLD), '', self.h(self.OLD), ''])
        self.assertTrue(d.write_block(5, [self.OLD, self.NEW], self.OLD))

    def test_readback_mismatch(self):
        d = self.disk([self.h(self.OLD)] + self.chunks() + [self.h(self.NEW), '', self.h(self.OLD)])
        with self.assertRaises(RuntimeError):
            d.write_block(5, [self.OLD], self.NEW)

    def test_bad_sum_output(self):
        d = self.disk(['sha256sum: not found\n'])
        with self.assertRaises(RuntimeError):
            d.sum(5)

    def test_failures_before_dd_are_not_written(self):
        for replies in (['sha256sum: not found\n'],                              # precheck
                        [self.h(self.OLD)] + self.chunks() + [self.h(b'y')]):    # staging
            d = self.disk(replies)
            with self.assertRaises(sm.NotWritten):
                d.write_block(5, [self.OLD], self.NEW)
            self.assertFalse(any('of=/dev/sde' in c for c in d.t.cmds))


class FakeSock:
    def __init__(self, data):
        self.data, self.sent = [data], b''

    def settimeout(self, t):
        pass

    def recv(self, n):
        return self.data.pop(0) if self.data else b''

    def sendall(self, b):
        self.sent += b


class TelnetTest(unittest.TestCase):
    def telnet(self, reply):
        t = sm.Telnet.__new__(sm.Telnet)
        t.s, t.buf, t.n = FakeSock(reply), b'', 0
        return t

    def test_body_between_markers(self):
        t = self.telnet(b"# echo '@@B'1'@@'; ( x ); echo '@@E'1'@@'$?\r\n@@B1@@\r\nline1\r\nline2\r\n@@E1@@3\r\n# ")
        self.assertEqual(t.run('x'), (3, 'line1\nline2\n'))

    def test_missing_begin_marker(self):
        t = self.telnet(b'garbage @@E1@@0\n')
        with self.assertRaises(RuntimeError):
            t.run('x')

    def test_long_line_refused(self):
        with self.assertRaises(ValueError):
            self.telnet(b'').run('x' * 1000)


if __name__ == '__main__':
    unittest.main()
