# SPDX-License-Identifier: GPL-2.0-only
"""tf2-wdt-release (init, initramfs /bin): with tf2wdt= on the command line it stops the boot watchdog,
through /dev/watchdog (magic close) when qcom-wdt is bound and through WDT_EN when the watchdog still
runs; without tf2wdt= it does nothing. Runs the script with the host sh, /proc/cmdline and
/dev/watchdog replaced by files and devmem by a recording function."""
import os
import shutil
import subprocess
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(__file__), '..', 'tf2-wdt-release')
EN = 'devmem 251752456 32'   # 0x0f017008, WDT_EN


def read(path):
    with open(path) as f:
        return f.read()


class Tf2WdtRelease(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.d)

    def run_script(self, cmdline, driver=True, en='0x00000000', read_rc=0, bootstatus=None):
        cl, dev, up = (os.path.join(self.d, f) for f in ('cmdline', 'watchdog', 'uptime'))
        with open(up, 'w') as f:
            f.write('12.34 40.00\n')
        with open(cl, 'w') as f:
            f.write(cmdline + '\n')
        if driver:
            open(dev, 'w').close()
        with open(SCRIPT) as f:
            src = f.read()
        # a regular file stands in for the character device
        src = src.replace('/proc/uptime', up).replace('/proc/cmdline', cl).replace('[ -c /dev/watchdog ]', f'[ -f {dev} ]')
        src = src.replace('/dev/watchdog', dev)
        bs = os.path.join(self.d, 'bootstatus')
        if bootstatus is not None:
            with open(bs, 'w') as f:
                f.write(bootstatus + '\n')
        src = src.replace('/sys/class/watchdog/watchdog0/bootstatus', bs)
        stub = (f'devmem() {{ echo "devmem $*" >> {self.d}/log; '
                f'if [ $# = 2 ]; then [ {read_rc} = 0 ] && echo {en}; return {read_rc}; fi; }}\n')
        lines = src.split('\n')
        s = os.path.join(self.d, 'tf2-wdt-release')
        with open(s, 'w') as f:
            f.write('\n'.join(lines[:1] + [stub] + lines[1:]))
        r = subprocess.run(['sh', s], capture_output=True, text=True)
        log = read(os.path.join(self.d, 'log')).splitlines() if os.path.exists(os.path.join(self.d, 'log')) else []
        magic = read(dev) if driver else None
        return r, log, magic

    def test_without_tf2wdt_nothing(self):
        r, log, magic = self.run_script('console=tty0 tf2wdtx=1 rdinit=/tf2init')
        self.assertEqual((r.returncode, r.stdout, log, magic), (0, '', [], ''))

    def test_driver_stops_it(self):
        r, log, magic = self.run_script('panic=30 tf2wdt=30 rdinit=/tf2init')
        self.assertEqual(r.returncode, 0)
        self.assertEqual(magic, 'V')
        self.assertEqual(log, [EN])
        self.assertEqual(r.stdout, 'tf2wdt: watchdog stopped (qcom-wdt) at 12.34 s\n')

    def test_without_driver_clears_enable(self):
        r, log, magic = self.run_script('tf2wdt=30', driver=False, en='0x00000001')
        self.assertEqual(r.returncode, 0)
        self.assertEqual(log, [EN, EN + ' 0'])
        self.assertEqual(r.stdout, 'tf2wdt: watchdog stopped (WDT_EN cleared) at 12.34 s\n')

    def test_driver_that_did_not_stop_it(self):
        r, log, _ = self.run_script('tf2wdt=30', en='0x00000001')
        self.assertEqual(log, [EN, EN + ' 0'])
        self.assertEqual(r.stdout, 'tf2wdt: watchdog stopped (qcom-wdt did not stop it; WDT_EN cleared) at 12.34 s\n')

    def test_not_running(self):
        r, log, _ = self.run_script('tf2wdt=30', driver=False)
        self.assertEqual((r.returncode, log), (0, [EN]))
        self.assertEqual(r.stdout, 'tf2wdt: watchdog stopped (not running) at 12.34 s\n')

    def test_reports_a_bite_reset(self):
        r, _, _ = self.run_script('tf2wdt=30', bootstatus='32')
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout.splitlines()[1:], ['tf2wdt: the previous boot was reset by the watchdog'])
        r, _, _ = self.run_script('tf2wdt=30', bootstatus='0')
        self.assertEqual((r.returncode, len(r.stdout.splitlines())), (0, 1))

    def test_unreadable_register(self):
        r, log, _ = self.run_script('tf2wdt=30', driver=False, read_rc=1)
        self.assertEqual(r.returncode, 1)
        self.assertIn('could not read WDT_EN', r.stderr)


class InitCallsIt(unittest.TestCase):
    """init stops the boot watchdog on both ways out of the boot, after the rootfs search and mount."""

    def test_before_switch_root_and_before_the_rescue(self):
        lines = read(os.path.join(os.path.dirname(__file__), '..', 'init')).splitlines()
        calls = [i for i, line in enumerate(lines) if line.strip().startswith('tf2-wdt-release')]
        self.assertEqual(len(calls), 2)
        switch = next(i for i, line in enumerate(lines) if 'exec switch_root' in line)
        rescue = next(i for i, line in enumerate(lines) if '=== RESCUE' in line)
        search = next(i for i, line in enumerate(lines) if 'tf2-root find' in line)
        self.assertTrue(search < calls[0] < switch < calls[1] < rescue)
        self.assertLess(calls[0], next(i for i, line in enumerate(lines) if 'mount --move' in line))


if __name__ == '__main__':
    unittest.main()
