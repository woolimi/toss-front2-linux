# SPDX-License-Identifier: GPL-2.0-only
"""The NCM gadget's fixed MACs in rootfs/config.sh: build.sh writes them once from config.sh into
both initramfs trees, and both are distinct locally administered unicast MACs."""
import os
import re
import subprocess
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(__file__), '..')


class UsbMacs(unittest.TestCase):
    def test_build_copies_one_conf_into_both_initramfs_trees(self):
        with open(os.path.join(ROOT, 'build.sh')) as f:
            s = f.read()
        self.assertEqual(len(re.findall(r'\. \$T/rootfs/config\.sh;.*> /tmp/tf2-usb\.conf', s)), 1)
        self.assertEqual(sorted(re.findall(r'cp /tmp/tf2-usb\.conf (\S+)', s)), ['/tmp/ird/etc/', '/tmp/ird4/etc/'])
        # the same file format as the image's /etc/tf2-usb.conf (rootfs/scripts/mkimage.sh)
        fmt = ("printf 'USB_HOST_ADDR=%s\\nUSB_DEV_ADDR=%s\\nUSB_BCD_DEVICE=%s\\n' \"$USB_HOST_ADDR\" "
               "\"$USB_DEV_ADDR\" \"$USB_BCD_DEVICE\"")
        self.assertIn(fmt, s)
        with open(os.path.join(ROOT, 'rootfs/scripts/mkimage.sh')) as f:
            self.assertIn(fmt, f.read())

    def test_config_macs(self):
        out = subprocess.run(['sh', '-c', '. rootfs/config.sh; echo "$USB_HOST_ADDR $USB_DEV_ADDR"'],
                             cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
        self.assertEqual(len(out), 2)
        self.assertNotEqual(out[0], out[1])
        for mac in out:
            self.assertRegex(mac, r'^([0-9a-f]{2}:){5}[0-9a-f]{2}$')
            self.assertEqual(int(mac[:2], 16) & 0b11, 0b10, f'{mac}: not locally administered unicast')


    def test_fixed_bcd_device_in_both_gadget_setups(self):
        out = subprocess.run(['sh', '-c', '. rootfs/config.sh; echo "$USB_BCD_DEVICE"'],
                             cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
        self.assertRegex(out, r'^0x[0-9a-f]{4}$')
        for f in ('init', 'rootfs/overlay/usr/local/sbin/tf2-usb-gadget'):
            with open(os.path.join(ROOT, f)) as h:
                src = h.read()
            self.assertIn('/etc/tf2-usb.conf', src, f)
            self.assertRegex(src, r'echo "\$USB_BCD_DEVICE" > (\$G/)?bcdDevice', f)
            # set before the gadget is bound: the Mac reads it at enumeration
            self.assertLess(src.index('bcdDevice'), src.index('> $G/UDC'), f)


    def test_gadget_script_writes_or_reports_bcd_device(self):
        with open(os.path.join(ROOT, 'rootfs/overlay/usr/local/sbin/tf2-usb-gadget')) as f:
            src = f.read()
        for conf, bcd, log in (('USB_BCD_DEVICE=0x0618\n', '0x0618\n', ''), ('USB_HOST_ADDR=\n', None, 'no USB_BCD_DEVICE')):
            with tempfile.TemporaryDirectory() as d:
                with open(os.path.join(d, 'conf'), 'w') as f:
                    f.write(conf)
                script = (src.replace('CFG=/sys/kernel/config', f'CFG={d}').replace('mountpoint -q $CFG ||', 'true ||')
                          .replace('/etc/tf2-usb.conf', f'{d}/conf').replace('/sys/class/udc', f'{d}/no-udc')
                          .replace('mkdir ', 'mkdir -p '))  # configfs creates strings/ by itself
                os.makedirs(os.path.join(d, 'usb_gadget'))
                p = subprocess.run(['sh', '-c', script], capture_output=True, text=True)
                bcd_file = os.path.join(d, 'usb_gadget/g1/bcdDevice')
                self.assertEqual(open(bcd_file).read() if os.path.exists(bcd_file) else None, bcd, p.stderr)
                self.assertIn(log, p.stderr)


if __name__ == '__main__':
    unittest.main()
