# SPDX-License-Identifier: GPL-2.0-only
"""tf2-root check: only an ext4 superblock labelled tf2root counts as the rootfs (Android data,
also ext4, must never be mounted). Runs the script with the host sh, hexdump, dd and tr."""
import os
import subprocess
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(__file__), '..', 'tf2-root')


def image(magic=b'\x53\xef', label=b''):
    d = bytearray(4096)
    d[1024 + 0x38:1024 + 0x3a] = magic
    d[1024 + 0x78:1024 + 0x78 + len(label)] = label
    f = tempfile.NamedTemporaryFile(suffix='.img', delete=False)
    f.write(d)
    f.close()
    return f.name


def check(path):
    r = subprocess.run(['sh', SCRIPT, 'check', path], capture_output=True, text=True)
    return r.returncode, r.stdout


class Tf2RootCheck(unittest.TestCase):
    def test_rootfs(self):
        self.assertEqual(check(image(label=b'tf2root'))[0], 0)

    def test_android_data_unlabelled(self):
        rc, out = check(image())
        self.assertEqual(rc, 1)
        self.assertIn("labelled ''", out)

    def test_other_label_and_prefix(self):
        self.assertEqual(check(image(label=b'tf2rootx'))[0], 1)
        self.assertEqual(check(image(label=b'tf2roo'))[0], 1)
        self.assertEqual(check(image(label=b'tf2root' + b'\0' * 8 + b'x'))[0], 1)

    def test_not_ext4(self):
        rc, out = check(image(magic=b'\x10\x20', label=b'tf2root'))
        self.assertEqual(rc, 1)
        self.assertIn('not ext4', out)

    def test_usage_is_not_no_rootfs(self):
        # flash-lan.sh reads exit 2 of rescue-once as "no rootfs installed": nothing else may use it
        r = subprocess.run(['sh', SCRIPT, 'bogus'], capture_output=True, text=True)
        self.assertNotIn(r.returncode, (0, 2))

    def test_missing_device(self):
        self.assertEqual(check('/nonexistent/dev')[0], 1)


if __name__ == '__main__':
    unittest.main()
