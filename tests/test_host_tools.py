# SPDX-License-Identifier: GPL-2.0-only
"""The host tools of docs/manual.md: tools/dtbo-img.py (with dtbo-reject.dts) and tools/smraw-debug.py."""
import hashlib
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(__file__), '..')


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace('-', '_'), os.path.join(ROOT, 'tools', name + '.py'))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


dtbo, smraw = load('dtbo-img'), load('smraw-debug')
DTB = b'\xd0\x0d\xfe\xed' + (40).to_bytes(4, 'big') + bytes(32)
# the image ABL refused on the device
REJECT_SHA256 = '0e5c27667390cb2fa0ecfccd4746f1b8a2b330bf99b7c1140d992485fa39cd23'


class DtboImgTest(unittest.TestCase):

    def test_first_returns_what_pack_wrote_also_with_padding(self):
        self.assertEqual(dtbo.first(dtbo.pack(DTB)), DTB)
        self.assertEqual(dtbo.first(dtbo.pack(DTB) + bytes(4096)), DTB)

    def test_refusals(self):
        img = dtbo.pack(DTB)
        for bad in (b'', bytes(64), img[:-1], img[:16] + bytes(4) + img[20:], dtbo.pack(DTB[:4] + bytes(36))):
            with self.assertRaises(ValueError):
                dtbo.first(bad)
        with self.assertRaises(ValueError):
            dtbo.pack(b'no device tree')

    def test_a_refused_image_writes_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            src, dst = os.path.join(d, 'in'), os.path.join(d, 'out')
            with open(src, 'wb') as f:
                f.write(bytes(64))
            p = subprocess.run([sys.executable, os.path.join(ROOT, 'tools/dtbo-img.py'), 'first', src, dst],
                               capture_output=True, text=True)
            self.assertNotEqual(p.returncode, 0)
            self.assertIn('nothing written', p.stderr)
            self.assertFalse(os.path.exists(dst))

    @unittest.skipUnless(shutil.which('dtc'), 'no dtc')
    def test_dtbo_reject_is_the_image_abl_refused(self):
        dtb = subprocess.run(['dtc', '-q', '-I', 'dts', '-O', 'dtb', os.path.join(ROOT, 'dtbo-reject.dts')],
                             capture_output=True, check=True).stdout
        self.assertEqual(hashlib.sha256(dtbo.pack(dtb)).hexdigest(), REJECT_SHA256)


class PyfastbootTest(unittest.TestCase):

    def test_a_wrong_command_line_fails_before_usb(self):
        for args in ([], ['reboot'], ['set_active:a'], ['flash', 'boot_a', 'x'], ['cmd'], ['rawflash', 'boot_a']):
            p = subprocess.run([sys.executable, os.path.join(ROOT, 'tools/pyfastboot.py'), *args],
                               capture_output=True, text=True)
            self.assertEqual(p.returncode, 1, args)
            self.assertIn('Usage:', p.stderr)

    def test_commands_reach_the_bootloader_and_fail_is_an_error(self):
        # a stand-in for pyusb: logs what is written, answers from REPLIES
        usb = ('import os\nclass USBError(Exception): pass\nclass D:\n'
               '    r = os.environ["REPLIES"].split(",")\n'
               '    def set_configuration(self): pass\n'
               '    def write(self, ep, d, timeout): print("w", bytes(d))\n'
               '    def read(self, ep, n, timeout): return self.r.pop(0).encode()\n'
               'def find(**k): return D()\n')
        with tempfile.TemporaryDirectory() as d:
            os.mkdir(os.path.join(d, 'usb'))
            open(os.path.join(d, 'usb/__init__.py'), 'w').close()
            with open(os.path.join(d, 'usb/core.py'), 'w') as f:
                f.write(usb)
            img = os.path.join(d, 'img')
            with open(img, 'wb') as f:
                f.write(b'abc')

            def run(replies, *args):
                return subprocess.run([sys.executable, os.path.join(ROOT, 'tools/pyfastboot.py'), *args],
                                      env={**os.environ, 'PYTHONPATH': d, 'REPLIES': replies},
                                      capture_output=True, text=True)
            p = run('INFOx,DATA00000003,OKAY,OKAY', 'rawflash', 'boot_a', img)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual([x for x in p.stdout.splitlines() if x.startswith('w')],
                             ["w b'download:00000003'", "w b'abc'", "w b'flash:boot_a'"])
            self.assertIn("('OKAY', '')", p.stdout)
            self.assertEqual(run('OKAY', 'cmd', 'set_active:a').returncode, 0)
            self.assertNotEqual(run('FAILno', 'cmd', 'set_active:a').returncode, 0)
            self.assertNotEqual(run('DATA00000003,OKAY,FAILno', 'rawflash', 'boot_a', img).returncode, 0)


class SmrawDebugTest(unittest.TestCase):

    def setUp(self):
        img = bytearray(smraw.SIZE)
        for off, s in ((0, b'SN=X'), (0x100, b'CSN=X'), (0x200, b'PRODUCT=X')):
            img[off:off + len(s)] = s
        self.img = img

    def test_sets_the_two_flags_and_nothing_else(self):
        out = smraw.set_flags(bytes(self.img))
        self.assertEqual(out[0x300:0x312], b'SYSDEBUGMODE=true\0')
        self.assertEqual(out[0x400:0x412], b'APPDEBUGMODE=true\0')
        back = bytearray(out)
        back[0x300:0x312] = back[0x400:0x412] = bytes(18)
        self.assertEqual(back, self.img)

    def test_refuses_another_layout(self):
        for off, b in ((0, b'XX'), (0x100, b'XX'), (0x200, b'XX'), (0x300, b'S'), (0x405, b'x')):
            bad = bytearray(self.img)
            bad[off:off + len(b)] = b
            with self.assertRaises(ValueError, msg=hex(off)):
                smraw.set_flags(bytes(bad))
        with self.assertRaises(ValueError):
            smraw.set_flags(bytes(self.img[:-1]))

    def test_the_tool_counts_34_bytes_and_keeps_an_existing_output(self):
        with tempfile.TemporaryDirectory() as d:
            src, dst = os.path.join(d, 'in'), os.path.join(d, 'out')
            with open(src, 'wb') as f:
                f.write(self.img)
            cmd = [sys.executable, os.path.join(ROOT, 'tools/smraw-debug.py'), src, dst]
            p = subprocess.run(cmd, capture_output=True, text=True)
            self.assertIn('34 bytes changed', p.stdout, p.stderr)
            self.assertNotEqual(subprocess.run(cmd, capture_output=True).returncode, 0)


if __name__ == '__main__':
    unittest.main()
