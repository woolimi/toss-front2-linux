# SPDX-License-Identifier: GPL-2.0-only
"""rootfs/scripts/install-firmware.sh, run as root in the tf2-build image on a stand-in firmware tree."""
import hashlib
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
BUILD_IMAGE = 'tf2-build'
ZAP = 'qcom/sm6225/toss-front2/a610_zap'


def docker_has(image):
    try:
        return subprocess.run(['docker', 'image', 'inspect', image], capture_output=True,
                              timeout=20).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


@unittest.skipUnless(docker_has(BUILD_IMAGE), f'needs Docker and the {BUILD_IMAGE} image')
class InstallFirmware(unittest.TestCase):
    def setUp(self):
        self.w = tempfile.mkdtemp()
        for d in ('fw', 'tree/etc'):
            os.makedirs(os.path.join(self.w, d))

    def tearDown(self):
        subprocess.run(['docker', 'run', '--rm', '-v', f'{self.w}:/w', BUILD_IMAGE, 'chown', '-R',
                        f'{os.getuid()}:{os.getgid()}', '/w'], capture_output=True)
        shutil.rmtree(self.w)

    def put(self, path, data):
        p = os.path.join(self.w, 'fw', path)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, 'wb') as f:
            f.write(data)

    def install(self):
        return subprocess.run(['docker', 'run', '--rm', '-v', f'{ROOT}/rootfs:/r:ro', '-v', f'{self.w}:/w',
                               BUILD_IMAGE, 'bash', '-c',
                               '/r/scripts/install-firmware.sh /w/fw /w/tree && '
                               'stat -c "%U %a %n" $(find /w/tree/usr/lib/firmware -type f | sort)'],
                              capture_output=True, text=True, timeout=120)

    def test_copies_lists_and_owns(self):
        files = {f'{ZAP}.mdt': b'mdt', f'{ZAP}.b00': b'b00', 'a.bin': b'top'}
        for p, d in files.items():
            self.put(p, d)
        self.put('.DS_Store', b'x')
        self.put(f'{ZAP}._b01', b'x')        # not a dot file: copied
        self.put('qcom/._a610_zap.mdt', b'x')  # AppleDouble: dot file, left out
        self.put('.git/objects/ab', b'x')      # in a dot directory: left out
        files[f'{ZAP}._b01'] = b'x'
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines()[0], '4 files')
        fw = os.path.join(self.w, 'tree/usr/lib/firmware')
        for p, d in files.items():
            with open(os.path.join(fw, p), 'rb') as f:
                self.assertEqual(f.read(), d, p)
        self.assertFalse(os.path.exists(os.path.join(fw, '.DS_Store')))
        self.assertFalse(os.path.exists(os.path.join(fw, 'qcom/._a610_zap.mdt')))
        self.assertFalse(os.path.exists(os.path.join(fw, '.git')))
        self.assertEqual({line.split()[0] + ' ' + line.split()[1] for line in r.stdout.splitlines()[1:]},
                         {'root 644'})
        with open(os.path.join(self.w, 'tree/etc/tf2-firmware.sha256')) as f:
            listed = dict(reversed(line.split('  ', 1)) for line in f.read().splitlines())
        self.assertEqual(listed, {p: hashlib.sha256(d).hexdigest() for p, d in files.items()})

    def test_only_dot_files_is_refused(self):
        self.put('.DS_Store', b'x')
        r = self.install()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('has no firmware files', r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.w, 'tree/etc/tf2-firmware.sha256')))


if __name__ == '__main__':
    unittest.main()
