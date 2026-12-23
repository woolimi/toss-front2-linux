# SPDX-License-Identifier: GPL-2.0-only
"""tf2-reboot (the initramfs /bin/reboot): reboot -f starts the APSS watchdog through its registers
(bite and bark 30 s, counter reset, enable last) before the real reboot; a plain reboot does not.
Runs the script with the host sh, devmem and busybox replaced by recording functions."""
import os
import subprocess
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(__file__), '..', 'tf2-reboot')


def run(*args, devmem_rc=0, arg_tool=True):
    with open(SCRIPT) as f:
        src = f.read()
    stub = f'devmem() {{ echo "devmem $*"; return {devmem_rc}; }}\n'
    src = src.replace('exec /bin/busybox reboot', 'exec echo REBOOT')
    lines = src.split('\n')
    src = '\n'.join(lines[:1] + [stub] + lines[1:])
    d = tempfile.mkdtemp()
    s = os.path.join(d, 'tf2-reboot')
    with open(s, 'w') as f:
        f.write(src)
    if arg_tool:
        tool = os.path.join(d, 'tf2-reboot-arg')
        with open(tool, 'w') as f:
            f.write('#!/bin/sh\necho ARG "$@"\n')
        os.chmod(tool, 0o755)
    r = subprocess.run(['sh', s, *args], capture_output=True, text=True)
    return r.returncode, r.stdout.splitlines(), r.stderr


ARM = ['devmem 251752456 32 0', 'devmem 251752464 32 0xf0000', 'devmem 251752468 32 0xf0000',
       'devmem 251752452 32 1', 'devmem 251752456 32 1']


class Tf2Reboot(unittest.TestCase):
    def test_force_arms_then_reboots(self):
        rc, out, _ = run('-f')
        self.assertEqual(rc, 0)
        self.assertEqual(out[:5], ARM)   # EN 0x8 off, BARK 0x10, BITE 0x14, RST 0x4, EN on
        self.assertEqual(out[5:], ['reboot: watchdog armed (30 s)', 'REBOOT -f'])

    def test_combined_flags(self):
        self.assertEqual(run('-nf')[1][:5], ARM)

    def test_plain_reboot_leaves_watchdog_alone(self):
        self.assertEqual(run()[1], ['REBOOT'])

    def test_bootloader_arms_then_passes_the_argument(self):
        rc, out, _ = run('-f', 'bootloader')
        self.assertEqual((rc, out[:5], out[-1]), (0, ARM, 'ARG bootloader'))

    def test_bootloader_needs_force(self):
        for args in (('bootloader',), ('-nf', 'bootloader'), ('-f', '-n', 'bootloader')):
            rc, out, err = run(*args)
            self.assertEqual((rc, out), (64, []), args)     # and the watchdog stays off
            self.assertIn('usage', err)

    def test_bootloader_without_the_tool_leaves_the_watchdog_off(self):
        rc, out, err = run('-f', 'bootloader', arg_tool=False)
        self.assertEqual((rc, out), (1, []))
        self.assertIn('no tf2-reboot-arg', err)

    def test_devmem_failure_still_reboots(self):
        rc, out, err = run('-f', devmem_rc=1)
        self.assertEqual(rc, 0)
        self.assertEqual(out[-1], 'REBOOT -f')
        self.assertIn('could not arm', err)


if __name__ == '__main__':
    unittest.main()
