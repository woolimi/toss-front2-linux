#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""slot-mark.py {show|active|dump|trial|good|fallback-off|fallback-on|keep-b|to-a} [ip]: read or set the A/B
state of boot_a and boot_b in the device's GPT from our rescue, over telnet.

Slot a is Ubuntu, slot b our rescue (slot-b.sh). ABL takes a retry per boot of an active slot that is
not successful. At 0 it marks the slot unbootable and switches to the other one if that is successful
and not unbootable; if it is not, ABL shows the Toss error picture and only EDL helps. No command
but to-a can leave the device without a slot ABL can boot.

  show          print boot_a / boot_b of the primary and backup GPT and what they mean
  active        print the active slot, a or b
  dump          save the primary and backup GPT areas to GPT_DUMP_DIR/<time>/ (rootfs/config.sh)
 on slot a:
  trial         boot_a successful=0 retry=7: ABL takes one retry per boot attempt, slot b at 0
  good          boot_a successful=1: ABL stops counting down
  fallback-off  boot_b successful=0 retry=7: slot b is not a fallback (while slot b is written)
  fallback-on   boot_b successful=1 retry=7 unbootable=0: slot b is the fallback
 on slot b:
  keep-b        boot_b successful=1: slot b, whose rescue is running, is the fallback once slot a is active
  to-a          UNPROVEN, no script uses it: boot_a successful=1 retry=7 unbootable=0, boot_b
                successful=0 retry=0, so that ABL should fall back to slot a. If it does not, the device
                needs EDL (rootfs/README.md, Recovery). slot-b.sh return is the proven way

The active bit is only read. ABL moves it itself, with the UFS boot LUN and the type GUIDs of every
slot partition (LUN 0, 1, 2 and 4), which these bits alone would leave behind.

The disk is the parent of PARTNAME=boot_a. All blocks are parsed and checked on the Mac, only
the changed 4096-byte blocks are sent back, written with dd conv=fsync and read back with
O_DIRECT. A write needs a verified dump of this disk's GPT and changes nothing but the retry field and
the successful and unbootable bits named above.
"""
import datetime
import hashlib
import os
import re
import socket
import subprocess
import sys
import time

import gptab

DEFAULT_IP = '172.16.42.1'
SLOT_PART = 'boot_a'
OTHER_PART = 'boot_b'
BS = 4096


def config(name):
    """A setting of rootfs/config.sh."""
    here = os.path.dirname(os.path.abspath(__file__))
    return subprocess.run(['sh', '-c', f'. ./rootfs/config.sh; printf %s "${name}"'], cwd=here,
                          capture_output=True, text=True, check=True).stdout


DUMP_ROOT = config('GPT_DUMP_DIR')
HEX_CHUNK = 800                 # hex chars per shell line; busybox line editing caps lines at 1024


# what each command writes: {partition: gptab.with_ab keywords}, and the slot that must be active
CHANGES = {
    'trial': ('a', {SLOT_PART: dict(retry=gptab.RETRY_MAX, successful=0)}),
    'good': ('a', {SLOT_PART: dict(successful=1)}),
    'fallback-off': ('a', {OTHER_PART: dict(retry=gptab.RETRY_MAX, successful=0)}),
    'fallback-on': ('a', {OTHER_PART: dict(retry=gptab.RETRY_MAX, successful=1, unbootable=0)}),
    'keep-b': ('b', {OTHER_PART: dict(successful=1)}),
    'to-a': ('b', {SLOT_PART: dict(retry=gptab.RETRY_MAX, successful=1, unbootable=0),
                   OTHER_PART: dict(retry=0, successful=0)}),
}


def die(msg):
    sys.exit(f'slot-mark: {msg}')


class Telnet:
    """One busybox telnetd shell session; run() returns (exit status, output)."""

    def __init__(self, ip):
        self.s = socket.create_connection((ip, 23), timeout=10)
        self.buf = b''
        self._until(rb'# ', 15)
        self.n = 0

    def _until(self, pat, tmo):
        t0 = time.time()
        while not (m := re.search(pat, self.buf)):
            if time.time() - t0 > tmo:
                raise TimeoutError(f'telnet: no {pat!r} within {tmo}s')
            self.s.settimeout(1)
            try:
                d = self.s.recv(65536)
            except socket.timeout:
                continue
            if not d:
                raise ConnectionError('telnet: connection closed')
            self.buf += d
        return m

    def run(self, cmd, tmo=30):
        self.n += 1
        b, e = f'@@B{self.n}@@', f'@@E{self.n}@@'
        self.buf = b''
        # the quotes keep the echoed command line from matching the markers
        # one line, so no prompt or echo sits between the output and the end marker
        line = f"echo '@@B'{self.n}'@@'; ( {cmd} ); echo '@@E'{self.n}'@@'$?\n"
        if len(line) > 1000:
            raise ValueError('command line too long for busybox line editing')
        self.s.sendall(line.encode())
        m = self._until(re.escape(e.encode()) + rb'(\d+)', tmo)
        out = self.buf.replace(b'\r', b'').decode('latin-1')
        if b + '\n' not in out:
            raise RuntimeError(f'telnet: no output marker for {cmd[:80]!r}: {out[-200:]!r}')
        return int(m.group(1)), out[out.index(b + '\n') + len(b) + 1:out.index(e)]

    def ok(self, cmd, tmo=30):
        rc, out = self.run(cmd, tmo)
        if rc:
            raise RuntimeError(f'device command failed ({rc}): {cmd[:80]}\n{out}')
        return out

    def close(self):
        self.s.close()


class NotWritten(RuntimeError):
    """A block write failed before its dd started; the block is as it was."""


class Changed(NotWritten):
    """A block no longer holds what it may hold before a write; nothing was written to it."""


class Disk:
    def __init__(self, t):
        self.t = t
        out = t.ok(f'm=$(grep -lx PARTNAME={SLOT_PART} /sys/class/block/*/uevent); '
                   '[ "$(echo "$m" | grep -c .)" = 1 ] || { echo "matches: $m"; exit 1; }; '
                   'p=$(basename $(dirname $m)); d=$(basename $(dirname $(readlink -f /sys/class/block/$p))); '
                   '[ -e /sys/class/block/$d/partition ] && { echo "parent $d is a partition"; exit 1; }; '
                   'echo $p $d $(cat /sys/class/block/$p/partition /sys/class/block/$p/start '
                   '/sys/class/block/$d/queue/logical_block_size /sys/class/block/$d/size)')
        f = out.split()
        if len(f) != 6 or not re.fullmatch(r'sd[a-z]+', f[1]):
            die(f'locating {SLOT_PART}: unexpected {out!r}')
        self.part, self.name = f[0], f[1]
        self.partno, start512, lbs, size512 = map(int, f[2:])
        if lbs != BS:
            die(f'/dev/{self.name} logical block size {lbs}, expected {BS}')
        if self.partno < 1:
            die(f'/dev/{self.part}: partition number {self.partno}')
        self.dev = f'/dev/{self.name}'
        self.part_start = start512 * 512 // BS
        self.nblocks = size512 * 512 // BS

    def read(self, lba, n):
        cmd = (f'echo 3 > /proc/sys/vm/drop_caches; '
               f'dd if={self.dev} bs={BS} skip={lba} count={n} iflag=direct 2>/dev/null')
        hexout = self.t.ok(cmd + ' | xxd -p', 60)
        data = bytes.fromhex(''.join(hexout.split()))
        if len(data) != n * BS or hashlib.sha256(data).hexdigest() != self.sum(lba, n):
            raise RuntimeError(f'read of LBA {lba}+{n} came back damaged')
        return data

    def sum(self, lba, n=1):
        out = self.t.ok(f'echo 3 > /proc/sys/vm/drop_caches; dd if={self.dev} bs={BS} skip={lba} '
                        f'count={n} iflag=direct 2>/dev/null | sha256sum').split()
        if not out or not re.fullmatch(r'[0-9a-f]{64}', out[0]):
            raise RuntimeError(f'sha256 of LBA {lba}+{n}: unexpected output {out!r}')
        return out[0]

    def write_block(self, lba, allowed, new):
        """Write `new` to one block that must currently hold one of `allowed` (None: anything, only
        for undoing our own failed write); verify with an O_DIRECT readback. Returns False when it
        already held `new` (nothing written)."""
        assert len(new) == BS and all(len(a) == BS for a in allowed or [])
        want = hashlib.sha256(new).hexdigest()
        try:
            cur = self.sum(lba)
            if allowed is not None and cur not in [hashlib.sha256(a).hexdigest() for a in allowed]:
                raise Changed(f'LBA {lba} changed since it was read; nothing written there')
            if cur == want:
                return False
            h = new.hex()
            self.t.ok('rm -f /tmp/sm.hex /tmp/sm.bin')
            for i in range(0, len(h), HEX_CHUNK):
                self.t.ok(f'printf %s {h[i:i + HEX_CHUNK]} >> /tmp/sm.hex')
            got = self.t.ok('xxd -r -p /tmp/sm.hex > /tmp/sm.bin && sha256sum /tmp/sm.bin').split()
            if got[:1] != [want]:
                raise NotWritten(f'LBA {lba}: staged block sha256 {got} != {want}; nothing written there')
        except NotWritten:
            raise
        except BaseException as e:
            raise NotWritten(f'LBA {lba}: {e!r} before writing; nothing written there') from e
        self.t.ok(f'dd if=/tmp/sm.bin of={self.dev} bs={BS} seek={lba} count=1 conv=fsync,notrunc '
                  f'2>&1 && sync', 60)
        back = self.sum(lba)
        if back != want:
            raise RuntimeError(f'LBA {lba}: readback sha256 {back} != written {want}')
        self.t.ok('rm -f /tmp/sm.hex /tmp/sm.bin')
        return True


class Copy:
    """One GPT copy (primary or backup) as read from the disk."""

    def __init__(self, disk, hdr_lba, label):
        self.label, self.hdr_lba = label, hdr_lba
        self.hblock = disk.read(hdr_lba, 1)
        self.hdr = gptab.parse_header(self.hblock, hdr_lba)
        self.ent_lbas = gptab.entry_blocks(self.hdr, BS)
        self.ents = disk.read(self.ent_lbas[0], len(self.ent_lbas))
        gptab.check_entries(self.hdr, self.ents)
        self.slot = gptab.find_entry(self.ents, self.hdr, SLOT_PART)
        self.other = gptab.find_entry(self.ents, self.hdr, OTHER_PART)

    def ab(self, i=None):
        return gptab.ab_byte(self.ents, self.hdr, self.slot if i is None else i)


def read_gpt(disk):
    pri = Copy(disk, 1, 'primary')
    if pri.hdr['alt_lba'] != disk.nblocks - 1:
        die(f'primary says the backup header is at LBA {pri.hdr["alt_lba"]}, disk ends at {disk.nblocks - 1}')
    bak = Copy(disk, pri.hdr['alt_lba'], 'backup')
    gptab.check_pair(pri.hdr, bak.hdr, BS)
    if bak.slot != pri.slot or bak.other != pri.other:
        die(f'{SLOT_PART}/{OTHER_PART} sit at different entries in the primary and backup GPT')
    for c in (pri, bak):
        if gptab.entry_first_lba(c.ents, c.hdr, c.slot) != disk.part_start or c.slot + 1 != disk.partno:
            die(f'{SLOT_PART} in the {c.label} GPT does not match the kernel\'s /dev/{disk.part}')
    return pri, bak


def active_slot(c):
    """'a' or 'b': the slot ABL booted, the only one with the active bit."""
    a, b = (gptab.decode_ab(c.ab(i))['active'] for i in (c.slot, c.other))
    if a == b:
        raise RuntimeError(f'boot_a active={a}, boot_b active={b}: exactly one must be active')
    return 'a' if a else 'b'


def is_fallback(b):
    """Whether ABL switches to a slot with this attribute byte when the active one fails."""
    d = gptab.decode_ab(b)
    return bool(d['successful'] and not d['unbootable'])


def describe(pri):
    if active_slot(pri) == 'b':
        r = 'active: slot b (rescue). slot-b.sh return goes back to slot a'
        if not is_fallback(pri.ab(pri.other)):
            r += ('\nSlot b is NOT marked successful: once slot a is active, only EDL helps if it does not come up, '
                  'unless keep-b runs first')
        return r
    if is_fallback(pri.ab(pri.other)):
        return 'active: slot a. Fallback: slot b (rescue)'
    return 'active: slot a. Slot b is NOT a fallback: if slot a fails, only EDL helps'


def show(pri, bak):
    for c in (pri, bak):
        print(f'{c.label:7} LBA {c.hdr_lba:>6}: {SLOT_PART} {gptab.fmt_ab(c.ab())}')
        print(f'{"":7} {"":10}  {OTHER_PART} {gptab.fmt_ab(c.ab(c.other))}')
    if pri.ents != bak.ents:
        print('note: primary and backup entry arrays differ')
    print(describe(pri))


def save_dump(disk, pri, root=DUMP_ROOT):
    first, last, alt = pri.hdr['first_lba'], pri.hdr['last_lba'], pri.hdr['alt_lba']
    pdata = disk.read(0, first)
    bdata = disk.read(last + 1, alt - last)
    ts = datetime.datetime.now().strftime('%Y%m%dT%H%M%S')
    d = os.path.join(root, ts)
    os.makedirs(d)          # FileExistsError if two dumps land in the same second
    files = {f'primary-lba0-{first - 1}.bin': pdata, f'backup-lba{last + 1}-{alt}.bin': bdata}
    for n, b in files.items():
        with open(os.path.join(d, n), 'wb') as f:
            f.write(b)
    with open(os.path.join(d, 'SHA256SUMS'), 'w') as f:
        for n, b in files.items():
            f.write(f'{hashlib.sha256(b).hexdigest()}  {n}\n')
    with open(os.path.join(d, 'info.txt'), 'w') as f:
        f.write(f'disk {disk.dev} ({disk.nblocks} x {BS}) guid {pri.hdr["guid"].hex()}\n'
                f'{SLOT_PART} {gptab.fmt_ab(pri.ab())}\n'
                f'{OTHER_PART} {gptab.fmt_ab(pri.ab(pri.other))}\n')
    print(f'saved {d}')


def have_dump(pri, root=DUMP_ROOT):
    """The newest dump of this disk's GPT whose files still match SHA256SUMS, or None."""
    want = f'guid {pri.hdr["guid"].hex()}'
    if not os.path.isdir(root):
        return None
    for ts in sorted(os.listdir(root), reverse=True):
        d = os.path.join(root, ts)
        try:
            with open(os.path.join(d, 'info.txt')) as f:
                if want not in f.read():
                    continue
            r = subprocess.run(['shasum', '-a', '256', '-c', 'SHA256SUMS'], cwd=d, capture_output=True)
            if r.returncode == 0:
                return d
        except OSError:
            continue
    return None


def masked(c, changes):
    """Entry array with the bits `changes` ({index: change}) edits cleared: what both copies must share
    for a write (a rerun after a failure between the copies sees them differ only there)."""
    e = bytearray(c.ents)
    for i, change in changes.items():
        e[i * c.hdr['esz'] + gptab.AB_BYTE_OFF] &= ~gptab.editable_bits(change) & 0xff
    return bytes(e)


def mark(disk, pri, bak, cmd, root=DUMP_ROOT):
    """Write CHANGES[cmd] in both GPT copies (ABL keeps the backup in step
    when it counts the retries down). Returns the LBAs written."""
    slot, parts = CHANGES[cmd]
    # needs no dump and no equal copies: the way back to slot a is safe without a write
    if cmd == 'keep-b' and active_slot(pri) == slot and all(is_fallback(c.ab(c.other)) for c in (pri, bak)):
        print(f'already {cmd}; nothing written')
        return []
    dump = have_dump(pri, root)
    if not dump:
        raise RuntimeError(f'no verified GPT dump of this disk under {root}; run "slot-mark.py dump" first')
    if active_slot(pri) != slot:
        raise RuntimeError(f'{cmd} is for slot {slot}, but slot {active_slot(pri)} is active; nothing written')
    index = {SLOT_PART: pri.slot, OTHER_PART: pri.other}
    changes = {index[p]: c for p, c in parts.items()}
    if cmd == 'fallback-off' and gptab.decode_ab(pri.ab(pri.other))['unbootable']:
        print(f'{OTHER_PART} is marked unbootable, so it is no fallback already; nothing written')
        return []
    for p, change in parts.items():
        if gptab.decode_ab(pri.ab(index[p]))['unbootable'] and 'unbootable' not in change:
            raise RuntimeError(f'{p} is marked unbootable ({gptab.fmt_ab(pri.ab(index[p]))}); not touching it')
    a, b = pri.ab(), pri.ab(pri.other)
    if cmd == 'trial' and not is_fallback(b):
        raise RuntimeError(f'{OTHER_PART} is no fallback ({gptab.fmt_ab(b)}): a trial that runs out would leave '
                           f'no bootable slot; nothing written')
    if cmd == 'fallback-off' and not gptab.decode_ab(a)['successful']:
        raise RuntimeError(f'{SLOT_PART} is not marked successful ({gptab.fmt_ab(a)}); {OTHER_PART} stays the '
                           f'fallback; nothing written')
    if masked(pri, changes) != masked(bak, changes):
        raise RuntimeError(f'primary and backup entry arrays differ beyond what {cmd} edits; not writing'
                           + (f'. Compare them with the GPT dump in {dump}: without the mark slot b is no fallback '
                              f'while slot a is on trial' if cmd == 'keep-b' else ''))
    copies = [pri, bak]
    if all(gptab.with_ab(c.ab(i), **ch) == c.ab(i) for c in copies for i, ch in changes.items()):
        print(f'already {cmd}; nothing written')
        return []
    plans = []
    for c in copies:
        h, e = gptab.set_abs(c.hblock, c.ents, changes)
        blocks = [(lba, c.ents[k * BS:(k + 1) * BS], e[k * BS:(k + 1) * BS])
                  for k, lba in enumerate(c.ent_lbas)]
        # entry blocks first, header last: the header CRC only ever describes a written array
        plans.append((c, [b for b in blocks + [(c.hdr_lba, c.hblock, h)] if b[1] != b[2]]))
    written = []
    for c, blocks in plans:
        done = []
        for lba, old, new in blocks:
            try:
                disk.write_block(lba, [old], new)
            except Changed as e:            # refused: someone else changed the block
                raise RuntimeError(f'{e}\n' + rollback(disk, c, done, written, dump, [lba])) from e
            except NotWritten as e:         # failed before its dd: the block is as it was
                raise RuntimeError(f'{e}\n' + rollback(disk, c, done, written, dump)) from e
            except BaseException as e:      # the dd may have landed, whole, partly or wrong
                raise RuntimeError(f'{e}\n' + rollback(disk, c, done + [(lba, old, None)], written, dump)) from e
            done.append((lba, old, new))
            written.append(lba)
        if blocks:
            print(f'{c.label}: wrote LBA {", ".join(str(b[0]) for b in blocks)}')
    return written


def rollback(disk, c, blocks, written, dump, foreign=()):
    """Put this copy's touched blocks back to what was read, so the copy is whole again and a rerun
    can finish. `blocks` is [(lba, old, new)]: a block we wrote is only rewritten while it holds
    old or new, and new=None marks the block whose write failed after its dd may have started,
    which is restored whatever it holds. A block someone else changed is left alone and the rest
    still rolled back; `foreign` starts with blocks already known to be changed by someone else.
    Any other failure stops the rollback."""
    restored, unchanged, foreign = [], [], list(foreign)
    for k, (lba, old, new) in enumerate(blocks):
        try:
            allowed = None if new is None else [old, new]
            (restored if disk.write_block(lba, allowed, old) else unchanged).append(lba)
        except Changed:
            foreign.append(lba)
        except BaseException as e:
            return (f'rollback of the {c.label} GPT copy stopped at LBA {lba} ({e}; that block may hold '
                    f'the old, the new or a partial write): restored LBA {restored}, already as read '
                    f'LBA {unchanged}, changed by someone else LBA {foreign}, not checked LBA '
                    f'{[b[0] for b in blocks[k + 1:]]}. The other copy is whole; GPT dump: {dump}')
    done = [lba for lba in written if lba not in restored + foreign]
    if foreign:
        return (f'{c.label} GPT copy: LBA {foreign} changed by someone else and left alone; restored '
                f'LBA {restored}, already as read LBA {unchanged}; still written: LBA {done or "none"}. '
                f'The other copy is whole. Compare LBA {foreign} with the GPT dump in {dump} '
                f'before anything else writes the GPT')
    return (f'rolled the {c.label} copy back (restored LBA {restored}, already as read LBA {unchanged}); '
            f'still written: LBA {done or "none"}. Both copies are whole, rerun to finish.')


def main():
    if len(sys.argv) not in (2, 3) or sys.argv[1] not in ('show', 'dump', 'active', *CHANGES):
        sys.exit(__doc__)
    cmd, ip = sys.argv[1], (sys.argv[2] if len(sys.argv) == 3 else DEFAULT_IP)
    t = None
    try:
        t = Telnet(ip)
        disk = Disk(t)
        pri, bak = read_gpt(disk)
        if cmd == 'active':         # for the scripts: just the letter
            print(active_slot(pri))
            return
        print(f'{SLOT_PART} = /dev/{disk.part} on {disk.dev}')
        if cmd == 'dump':
            save_dump(disk, pri)
        elif cmd in CHANGES:
            print(f'before: {SLOT_PART} {gptab.fmt_ab(pri.ab())}, {OTHER_PART} {gptab.fmt_ab(pri.ab(pri.other))}')
            mark(disk, pri, bak, cmd)
            pri, bak = read_gpt(disk)
        show(pri, bak)
    except (gptab.GptError, RuntimeError, ValueError, OSError) as e:
        die(str(e))
    finally:
        if t:
            t.close()


if __name__ == '__main__':
    main()
