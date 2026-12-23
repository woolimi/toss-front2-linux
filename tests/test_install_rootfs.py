# SPDX-License-Identifier: GPL-2.0-only
"""Offline tests for install-rootfs.sh: its refusal logic and the Mac side of the transfer.

The script is sourced in bash with tcmd (the telnet call) replaced by a fake device whose partition
is the file $FAKE/disk; a local TCP server stands in for the device's nc | gunzip | dd at the seek
offset recv was given, so the real compress-and-send path runs. DeviceHelperBusyboxTest runs the
device-side helper itself under the initramfs's busybox.
"""
import gzip
import hashlib
import os
import shlex
import socket
import struct
import subprocess
import tempfile
import threading
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, '..', 'install-rootfs.sh')
MIB = 1 << 20

# fake device: answers the helper commands from files in $FAKE, logs every command to $FAKE/log
FAKE_TCMD = r'''
tcmd() {
  echo "$2" >> "$FAKE/log"
  case $2 in
    "readlink /proc/1/exe") [ -f "$FAKE/no-telnet" ] && return 1; cat "$FAKE/pid1" ;;
    "cat > "*) ;;
    *" part "*) cat "$FAKE/part" ;;
    *" mounts "*) cat "$FAKE/mounts" ;;
    *" umount "*) [ -f "$FAKE/umount-ok" ] && : > "$FAKE/mounts"; return 0 ;;
    *" wipehead "*) [ -f "$FAKE/puthead.done" ] && [ -f "$FAKE/rewipe-fail" ] && { echo "dd: I/O error"; return 1; }
                    python3 -c 'import sys; f = open(sys.argv[1], "r+b" if __import__("os").path.exists(sys.argv[1]) else "wb"); f.write(bytes(1 << 20))' "$FAKE/disk" ;;
    *" stop "*) [ -f "$FAKE/stop-fail" ] && { echo "an earlier receiver (pid 42) is still running"; return 1; }; : ;;
    *" recv "*) set -- $2; echo "$5 $6" > "$FAKE/target" ;;
    *" wait "*) for i in $(seq 30); do [ -f "$FAKE/received.done" ] && break; sleep 0.1; done
                [ -f "$FAKE/received.done" ] || { echo "1: gunzip: unexpected end of file"; return 1; }
                rm -f "$FAKE/received.done"; echo "1+0 records out" ;;
    *" sum /tmp/ir.head") [ -f "$FAKE/sum-head" ] && { cat "$FAKE/sum-head"; return 0; }
                          shasum -a 256 "$FAKE/head" | cut -d" " -f1 ;;
    *" puthead "*) touch "$FAKE/puthead.done"; [ -f "$FAKE/puthead-fail" ] && { echo "dd: I/O error"; return 1; }
                   python3 -c 'import sys; d = open(sys.argv[2], "rb").read(); f = open(sys.argv[1], "r+b"); f.write(d)' "$FAKE/disk" "$FAKE/head" ;;
    "rm -f /tmp/ir.head") ;;
    *" readback "*) set -- $2; [ "$5" = 1 ] && [ -f "$FAKE/readback-rest" ] && { cat "$FAKE/readback-rest"; return 0; }
                    [ "$5" = 0 ] && [ -f "$FAKE/readback-head" ] && { cat "$FAKE/readback-head"; return 0; }
                    dd if="$FAKE/disk" bs=1048576 skip=$5 count=$6 2>/dev/null | shasum -a 256 | cut -d" " -f1 ;;
    *) echo "unexpected command: $2" >&2; return 1 ;;
  esac
}
'''


def make_image(path, mib=4, label=b'tf2root'):
    data = bytearray(os.urandom(mib * MIB))
    struct.pack_into('<H', data, 1024 + 0x38, 0xEF53)
    data[1024 + 0x78:1024 + 0x88] = label.ljust(16, b'\0')
    with open(path, 'wb') as f:
        f.write(data)
    return hashlib.sha256(data).hexdigest()


class FakeNc(threading.Thread):
    """Receives gzip streams like `nc -l | gunzip -c | dd seek=N` into $FAKE/disk, one per connection."""

    def __init__(self, fake, mode=''):
        """mode 'drop': close after the first chunk; 'nodone': take the data but never finish."""
        super().__init__(daemon=True)
        self.fake, self.mode = fake, mode
        self.srv = socket.socket()
        self.srv.bind(('127.0.0.1', 0))
        self.srv.listen(1)
        self.srv.settimeout(20)
        self.port = self.srv.getsockname()[1]

    def run(self):
        with self.srv:
            while True:
                try:
                    c, _ = self.srv.accept()
                except (socket.timeout, OSError):
                    return
                with c:
                    buf = b''
                    while (d := c.recv(1 << 16)):
                        buf += d
                        if self.mode == 'drop':
                            c.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack('ii', 1, 0))
                            break                                  # close with unread data: RST
                    if self.mode:
                        continue
                    with open(os.path.join(self.fake, 'target')) as f:
                        target, seek = f.read().split()
                    if target == '/tmp/ir.head':
                        with open(os.path.join(self.fake, 'head'), 'wb') as f:
                            f.write(gzip.decompress(buf))
                    else:
                        with open(os.path.join(self.fake, 'disk'), 'r+b') as f:
                            f.seek(int(seek) * MIB)
                            f.write(gzip.decompress(buf))
                    open(os.path.join(self.fake, 'received.done'), 'w').close()

    def stop(self):
        self.srv.close()


class InstallRootfsTest(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.fake = os.path.join(self.tmp.name, 'dev')
        os.mkdir(self.fake)
        self.img = os.path.join(self.tmp.name, 'tf2root.img')
        self.sha = make_image(self.img)
        self.dev(pid1='/bin/busybox', part='/dev/sda23 21474836480', mounts='')

    def tearDown(self):
        self.tmp.cleanup()

    def dev(self, **files):
        for k, v in files.items():
            with open(os.path.join(self.fake, k.replace('_', '-')), 'w') as f:
                f.write(v + ('\n' if v else ''))

    def run_main(self, ip='127.0.0.1', port=1):
        cmd = (f'source {shlex.quote(SCRIPT)}\n{FAKE_TCMD}\n'
               f'IMG={shlex.quote(self.img)}; INSTALL_PORT={port}; CONNECT_WAIT=1; main {ip}')
        p = subprocess.run(['bash', '-c', cmd], capture_output=True, text=True, timeout=60,
                           env={**os.environ, 'FAKE': self.fake})
        log_path = os.path.join(self.fake, 'log')
        log = ''
        if os.path.exists(log_path):
            with open(log_path) as f:
                log = f.read()
        return p.returncode, p.stdout + p.stderr, log

    def assertRefused(self, why):
        rc, out, log = self.run_main()
        self.assertNotEqual(rc, 0, out)
        self.assertIn('refusing', out)
        self.assertIn(why, out)
        self.assertNotIn(' recv ', log, 'nothing may be written after a refusal')
        return out, log

    # --- refusals ---

    def test_refuses_ubuntu(self):
        self.dev(pid1='/usr/lib/systemd/systemd')
        out, _ = self.assertRefused('runs Ubuntu')
        self.assertIn('tf2-rescue', out)

    def test_refuses_other_pid1(self):
        self.dev(pid1='/sbin/init')
        self.assertRefused('not the rescue environment')

    def test_refuses_without_telnet(self):
        self.dev(no_telnet='')
        out, log = self.assertRefused('no telnet shell')
        self.assertNotIn(' part ', log)

    def test_refuses_no_partition(self):
        self.dev(part='')
        self.assertRefused('matches 0 partitions')

    def test_refuses_two_partitions(self):
        self.dev(part='/dev/sda23 21474836480\n/dev/sdb5 1048576')
        self.assertRefused('matches 2 partitions')

    def test_refuses_garbled_lookup(self):
        self.dev(part='/dev/mmcblk0p3 1000')
        self.assertRefused('unexpected')

    def test_refuses_image_larger_than_partition(self):
        self.dev(part=f'/dev/sda23 {4 * MIB - 4096}')
        self.assertRefused('larger than userdata')

    def test_image_equal_to_partition_is_accepted(self):
        self.dev(part=f'/dev/sda23 {4 * MIB}')
        rc, out, _ = self.run_with_receiver()
        self.assertEqual(rc, 0, out)

    def test_refuses_when_unmount_fails(self):
        self.dev(mounts='/newroot')
        out, log = self.assertRefused('still mounted at: /newroot')
        self.assertIn(' umount /dev/sda23', log)

    def test_refuses_wrong_label_before_contacting_device(self):
        make_image(self.img, label=b'other')
        _, log = self.assertRefused('bad image')
        self.assertEqual(log, '')

    def test_refuses_partial_mib(self):
        with open(self.img, 'ab') as f:
            f.write(b'\0' * 4096)
        self.assertRefused('bad image')

    def test_refuses_image_changed_since_build(self):
        with open(self.img + '.sha256', 'w') as f:
            f.write('0' * 64 + '\n')
        _, log = self.assertRefused('differs from the build')
        self.assertEqual(log, '')

    # --- transfer ---

    def run_with_receiver(self, mode=''):
        nc = FakeNc(self.fake, mode)
        self.port = nc.port
        nc.start()
        try:
            return self.run_main(port=nc.port)
        finally:
            nc.stop()
            nc.join(5)

    def disk(self):
        with open(os.path.join(self.fake, 'disk'), 'rb') as f:
            return f.read()

    def test_writes_image_and_verifies(self):
        with open(self.img + '.sha256', 'w') as f:
            f.write(self.sha + '\n')
        rc, out, log = self.run_with_receiver()
        self.assertEqual(rc, 0, out)
        self.assertEqual(hashlib.sha256(self.disk()).hexdigest(), self.sha)
        self.assertIn(f'image sha256 {self.sha} matches', out)
        # superblock last: wipe, rest at MiB 1 and verify, then the first MiB and verify
        order = [[w for i, w in enumerate(l.split()[2:]) if not (l.split()[2] == 'recv' and i == 1)]
                 for l in log.splitlines() if l.startswith('sh /tmp/install-rootfs.sh')
                 and l.split()[2] in ('stop', 'wipehead', 'recv', 'sum', 'puthead', 'readback')]  # recv's port left out
        self.assertEqual(order, [['stop', str(self.port)], ['wipehead', '/dev/sda23'], ['recv', '/dev/sda23', '1'],
                                 ['readback', '/dev/sda23', '1', '3'], ['recv', '/tmp/ir.head', '0'],
                                 ['sum', '/tmp/ir.head'], ['puthead', '/dev/sda23', '/tmp/ir.head'],
                                 ['readback', '/dev/sda23', '0', '1']])

    def test_unmounts_then_writes(self):
        self.dev(mounts='/newroot', umount_ok='')
        rc, out, log = self.run_with_receiver()
        self.assertEqual(rc, 0, out)
        self.assertIn('unmounting', out)
        self.assertLess(log.index(' umount '), log.index(' recv '))

    def test_readback_mismatch_leaves_no_superblock(self):
        self.android_disk()
        self.dev(readback_rest='f' * 64)
        rc, out, log = self.run_with_receiver()
        self.assertNotEqual(rc, 0)
        self.assertIn('no filesystem header', out)
        self.assertNotIn(' 0\n', ''.join(l + '\n' for l in log.splitlines() if ' recv ' in l))
        self.assertEqual(self.disk()[:MIB], bytes(MIB))          # first MiB zero: init stays in rescue

    def android_disk(self):
        with open(os.path.join(self.fake, 'disk'), 'wb') as f:   # Android data with an ext4 header
            f.write(b'\x53' * (4 * MIB))

    def test_head_corrupt_in_transit_is_never_written(self):
        self.android_disk()
        self.dev(sum_head='e' * 64)
        rc, out, log = self.run_with_receiver()
        self.assertNotEqual(rc, 0)
        self.assertIn('first MiB arrived with sha256', out)
        self.assertNotIn(' puthead ', log)
        self.assertEqual(self.disk()[:MIB], bytes(MIB))

    def test_head_readback_mismatch_zeroes_it_again(self):
        self.android_disk()
        self.dev(readback_head='d' * 64)
        rc, out, log = self.run_with_receiver()
        self.assertNotEqual(rc, 0)
        self.assertIn('readback of the first MiB', out)
        self.assertIn('no filesystem header', out)
        self.assertEqual(log.count(' wipehead '), 2)
        self.assertLess(log.index(' puthead '), log.rindex(' wipehead '))
        self.assertEqual(self.disk()[:MIB], bytes(MIB))

    def test_puthead_failure_zeroes_it_again(self):
        self.android_disk()
        self.dev(puthead_fail='')
        rc, out, log = self.run_with_receiver()
        self.assertNotEqual(rc, 0)
        self.assertIn('writing the first MiB failed: dd: I/O error', out)
        self.assertIn('no filesystem header', out)
        self.assertEqual(log.count(' wipehead '), 2)
        self.assertEqual(self.disk()[:MIB], bytes(MIB))

    def test_failed_rezero_warns_of_partial_superblock(self):
        self.android_disk()
        self.dev(puthead_fail='', rewipe_fail='')
        rc, out, _ = self.run_with_receiver()
        self.assertNotEqual(rc, 0)
        self.assertIn('may hold a partial superblock; run again before rebooting', out)
        self.assertNotIn('no filesystem header', out)

    def test_stale_receiver_refuses_before_writing(self):
        self.dev(stop_fail='')
        out, log = self.assertRefused('earlier receiver (pid 42) is still running')
        self.assertNotIn(' wipehead ', log)
        self.assertNotIn('is overwritten', out)

    def test_connection_dropped_during_transfer(self):
        self.android_disk()
        rc, out, _ = self.run_with_receiver('drop')
        self.assertNotEqual(rc, 0)
        self.assertIn('rest: send failed during the transfer', out)
        self.assertEqual(self.disk()[:MIB], bytes(MIB))

    def test_write_failure_on_device_is_reported(self):
        self.android_disk()
        rc, out, _ = self.run_with_receiver('nodone')
        self.assertNotEqual(rc, 0)
        self.assertIn('rest: write on the device failed: 1: gunzip', out)
        self.assertEqual(self.disk()[:MIB], bytes(MIB))

    def test_receiver_never_listening_is_reported(self):
        rc, out, _ = self.run_main(port=1)                        # nothing listens on port 1
        self.assertNotEqual(rc, 0)
        self.assertIn('receiver never listened; nothing of it was sent', out)
        self.assertIn('no filesystem header', out)


BUSYBOX_IMAGE = 'tf2-build'   # its /bin/busybox is the one build.sh puts in the initramfs
BUSYBOX_SCRIPT = r"""
set -e
B=/bin/busybox; H=/w/helper.sh
truncate -s 64M /tmp/disk; L=$(losetup -f --show /tmp/disk)
trap 'set +e; umount /m1 /m2 2>/dev/null; losetup -d $L 2>/dev/null; true' EXIT
head -c 8388608 /dev/urandom > /tmp/img
echo "want $($B sha256sum /tmp/img | cut -d' ' -f1)"
echo "pid1 $($B sh $H pid1)"
echo "part [$($B sh $H part no-such-partname)]"
echo "mounts-none [$($B sh $H mounts $L)]"
$B sh $H recv 5002 $L 0; sleep 1
$B sh $H recv 5002 $L 0; sleep 1        # a second recv replaces the first receiver
echo "listeners $(for q in /proc/[0-9]*; do tr '\0' ' ' < $q/cmdline 2>/dev/null; echo; done | grep -c '^nc -l -p 5002 $')"
gzip -1 -c /tmp/img | python3 -c '
import socket, sys
s = socket.create_connection(("127.0.0.1", 5002), timeout=30)
while (b := sys.stdin.buffer.read(1 << 20)):
    s.sendall(b)
s.shutdown(socket.SHUT_WR)
while s.recv(4096): pass
'
$B sh $H wait 30 >/dev/null
echo "got $($B sh $H readback $L 0 8)"
$B sh $H recv 5002 $L 1; sleep 1
printf 'HEADDATA' | gzip -c | python3 -c '
import socket, sys
s = socket.create_connection(("127.0.0.1", 5002), timeout=30); s.sendall(sys.stdin.buffer.read())
s.shutdown(socket.SHUT_WR)
while s.recv(4096): pass
'
$B sh $H wait 30 >/dev/null
echo "at1mib $(dd if=$L bs=1M skip=1 count=1 2>/dev/null | head -c 8)"
printf 'NEWHEAD' > /tmp/ir.head
echo "headsum-ok $([ "$($B sh $H sum /tmp/ir.head)" = "$($B sha256sum /tmp/ir.head | cut -d' ' -f1)" ] && echo yes)"
$B sh $H puthead $L /tmp/ir.head
echo "puthead $(dd if=$L bs=1M count=1 2>/dev/null | head -c 7)"
$B sh $H wipehead $L
echo "head-zero $(dd if=$L bs=1M count=1 2>/dev/null | tr -d '\0' | wc -c)"
$B mke2fs -q $L >/dev/null; mkdir -p /m1 /m2; mount $L /m1; ln -s $L /tmp/alias; mount /tmp/alias /m2
echo "mounts-two [$($B sh $H mounts $L | tr '\n' ' ')]"
$B sh $H umount $L
echo "mounts-after [$($B sh $H mounts $L)]"
"""


def docker_has(image):
    try:
        return subprocess.run(['docker', 'image', 'inspect', image], capture_output=True,
                              timeout=20).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


@unittest.skipUnless(docker_has(BUSYBOX_IMAGE), f'needs Docker and the {BUSYBOX_IMAGE} image')
class DeviceHelperBusyboxTest(unittest.TestCase):
    """The device-side helper under the initramfs's busybox, on a loop device (privileged container)."""

    def test_helper_commands(self):
        with tempfile.TemporaryDirectory() as w:
            helper = subprocess.run(['bash', '-c', f'source {shlex.quote(SCRIPT)}; printf "%s\\n" "$DEVICE_HELPER"'],
                                    capture_output=True, text=True, check=True).stdout
            with open(os.path.join(w, 'helper.sh'), 'w') as f:
                f.write(helper)
            p = subprocess.run(['docker', 'run', '--rm', '--privileged', '-v', f'{w}:/w:ro', BUSYBOX_IMAGE,
                                'sh', '-c', BUSYBOX_SCRIPT], capture_output=True, text=True, timeout=120)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        out = dict(line.split(' ', 1) for line in p.stdout.splitlines() if ' ' in line)
        self.assertEqual(out['listeners'], '1')              # the stale receiver was stopped
        self.assertEqual(out['got'], out['want'])            # nc | gunzip | dd, then O_DIRECT readback
        self.assertEqual(out['at1mib'], 'HEADDATA')          # seek in MiB
        self.assertEqual(out['head-zero'], '0')
        self.assertEqual(out['headsum-ok'], 'yes')
        self.assertEqual(out['puthead'], 'NEWHEAD')
        self.assertEqual(out['part'], '[]')
        self.assertEqual(out['mounts-none'], '[]')
        self.assertEqual(out['mounts-two'], '[/m1 /m2 ]')
        self.assertEqual(out['mounts-after'], '[]')


if __name__ == '__main__':
    unittest.main()
