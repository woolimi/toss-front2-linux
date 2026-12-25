# SPDX-License-Identifier: GPL-2.0-only
"""Bluetooth on the LTS kernel: patch/apply-hci-qca.py against an excerpt of 6.18's hci_qca.c, the
build.sh check, command line and fetch step that go with it, the board DTS's WCN3988 node against the
stock bt_wcn3990 node, BT_ADDR in rootfs/config.sh, and tf2-bluetooth's hookup."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
SCRIPT = os.path.join(ROOT, 'patch', 'apply-hci-qca.py')
FIXTURE = os.path.join(ROOT, 'tests', 'fixtures', 'hci_qca-6.18-excerpt.c')
DTS = os.path.join(ROOT, 'lts', 'sm6225-toss-front2.dts')


def read(*path):
    with open(os.path.join(ROOT, *path)) as f:
        return f.read()


def run_patch(tree):
    r = subprocess.run([sys.executable, SCRIPT, tree], capture_output=True, text=True)
    if r.returncode:
        raise AssertionError(r.stderr)


def block(text, start):
    """The text of the brace block that opens at or after index start."""
    i = text.index('{', start)
    depth = 0
    for j in range(i, len(text)):
        depth += {'{': 1, '}': -1}.get(text[j], 0)
        if depth == 0:
            return text[i:j + 1]
    raise ValueError('unbalanced braces')


class ApplyHciQcaDefer(unittest.TestCase):
    def setUp(self):
        self.tree = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.tree, 'drivers/bluetooth'))
        self.c = os.path.join(self.tree, 'drivers/bluetooth/hci_qca.c')
        shutil.copy(FIXTURE, self.c)

    def tearDown(self):
        shutil.rmtree(self.tree)

    def test_probe_rejects_while_deferred(self):
        run_patch(self.tree)
        s = open(self.c).read()
        self.assertIn('static bool qca_defer;\nmodule_param(qca_defer, bool, 0644);\n', s)
        probe = s[s.index('static int qca_serdev_probe('):]   # the excerpt ends inside the function
        # the first statement, before anything is allocated or read from the device
        body = probe[probe.index('int err;\n') + len('int err;\n'):].lstrip('\n')
        self.assertTrue(body.startswith('\tif (READ_ONCE(qca_defer))\n\t\treturn -ENODEV;\n'), body[:80])

    def test_power_on_noise_is_dropped(self):
        run_patch(self.tree)
        s = open(self.c).read()
        self.assertIn('\tQCA_DEBUGFS_CREATED,\n\tQCA_POWERING_ON,', s)
        recv = s[s.index('static int qca_recv('):]
        # dropped before the H4 parser, after the registration check
        self.assertLess(recv.index('return -EUNATCH;'), recv.index('if (test_bit(QCA_POWERING_ON, &qca->flags))\n\t\treturn count;'))
        self.assertLess(recv.index('QCA_POWERING_ON'), recv.index('h4_recv_buf('))
        # set for exactly the rails, pulses and port reopen
        self.assertIn('\t\tset_bit(QCA_POWERING_ON, &qca->flags);\n\t\tret = qca_regulator_init(hu);\n'
                      '\t\tclear_bit(QCA_POWERING_ON, &qca->flags);\n', s)

    def test_wcn3988_has_a_data_path_and_keeps_its_other_quirks(self):
        run_patch(self.tree)
        s = open(self.c).read()
        chip = block(s, s.index('qca_soc_data_wcn3988'))
        self.assertIn('\t.capabilities = QCA_CAP_HFP_HW_OFFLOAD,', chip)
        self.assertIn('\t.num_vregs = 4,', chip)

    def test_build_sh_checks_match_the_patched_tree(self):
        checks = re.findall(r'grep -q "(.+)" drivers/bluetooth/hci_qca\.c', read('build.sh'))
        self.assertEqual(len(checks), 2)
        found = lambda c: subprocess.run(['grep', '-q', c, self.c]).returncode == 0
        for c in checks:
            self.assertFalse(found(c), c)
        run_patch(self.tree)
        for c in checks:
            self.assertTrue(found(c), c)

    def test_second_run_changes_nothing(self):
        run_patch(self.tree)
        once = open(self.c).read()
        run_patch(self.tree)
        self.assertEqual(open(self.c).read(), once)

    def test_refuses_unknown_source(self):
        open(self.c, 'w').write('/* not hci_qca.c */\n')
        with self.assertRaises(AssertionError):
            run_patch(self.tree)

    def test_fetch_applies_it_and_the_lts_cmdline_sets_it(self):
        self.assertIn('python3 $T/patch/apply-hci-qca.py /src/linux-$KVER\n', read('lts', 'fetch-kernel.sh'))
        cmdline = re.search(r'CMDLINE_LTS="([^"]*)"', read('build.sh')).group(1).split()
        self.assertIn('hci_uart.qca_defer=1', cmdline)


class BoardBluetooth(unittest.TestCase):
    """The board DTS against the stock bt_wcn3990 node and its regulators (the stock live_fdt.dts, STOCK_FDT)."""
    # hci_qca supply -> (stock supply, stock regulator, stock runtime voltage in uV; regulator_summary.txt)
    SUPPLIES = {'vddio': ('qcom,bt-vdd-io', 'l9', 1800000), 'vddxo': ('qcom,bt-vdd-xtal', 'l16', 1800000),
                'vddrf': ('qcom,bt-vdd-core', 'l17', 1304000), 'vddch0': ('qcom,bt-vdd-pa', 'l23', 3200000)}

    def setUp(self):
        self.dts = read('lts', 'sm6225-toss-front2.dts')
        self.uart = block(self.dts, self.dts.index('&uart3 {'))
        self.bt = block(self.uart, self.uart.index('bluetooth: bluetooth {'))

    def test_wcn3988_on_the_stock_pins(self):
        self.assertIn('compatible = "qcom,wcn3988-bt";', self.bt)
        self.assertIn('status = "okay";', self.uart)
        self.assertIn('swctrl-gpios = <&tlmm 87 GPIO_ACTIVE_HIGH>;', self.bt)
        self.assertNotIn('enable-gpios', self.bt)    # gpio87 is the chip's output; there is no BT_EN
        self.assertIn('pinctrl-0 = <&uart3_default>;', self.uart)
        pins = block(self.dts, self.dts.index('uart3_default: uart3-default-state {'))
        found = re.findall(r'pins = "(gpio\d+)";\s*function = "(\w+)";\s*drive-strength = <2>;\s*(bias-[\w-]+);', pins)
        self.assertEqual(found, [('gpio8', 'qup3', 'bias-disable'), ('gpio9', 'qup3', 'bias-pull-down'),
                                 ('gpio10', 'qup3', 'bias-pull-up'), ('gpio11', 'qup3', 'bias-disable')])

    def test_supplies_at_the_stock_voltages(self):
        regs = self.dts[self.dts.index('&rpm_requests {'):]
        for supply, (_, ldo, uv) in self.SUPPLIES.items():
            with self.subTest(supply=supply):
                self.assertIn(f'{supply}-supply = <&pm6125_{ldo}>;', self.bt)
                r = block(regs, regs.index(f'pm6125_{ldo}: {ldo} {{'))
                self.assertIn(f'regulator-min-microvolt = <{uv}>;', r)
                self.assertIn(f'regulator-max-microvolt = <{uv}>;', r)
                self.assertIn('regulator-allow-set-load;', r)
                # L9 also feeds the touch I2C pull-ups, which have no consumer: Bluetooth must not switch it off
                self.assertEqual('regulator-always-on;' in r, ldo == 'l9')

    def test_address_placeholder_at_the_path_build_sh_fills(self):
        self.assertIn('local-bd-address = [00 00 00 00 00 00];', self.bt)
        path = re.search(r'dt_addr BT_ADDR (\S+) local-bd-address lsb\n', read('build.sh')).group(1)
        self.assertEqual(path, '/soc@0/geniqup@4ac0000/serial@4a8c000/bluetooth')

    def test_stock_node_matches(self):
        stock = subprocess.run(['sh', '-c', '. rootfs/config.sh; printf %s "$STOCK_FDT"'], cwd=ROOT,
                               capture_output=True, text=True, check=True).stdout
        if not os.path.exists(stock):
            self.skipTest(f'{stock} missing')
        with open(stock) as f:
            s = f.read()
        node = block(s, s.index('bluetooth: bt_wcn3990 {'))
        self.assertIn('qcom,bt-sw-ctrl-gpio = <0x82 0x57 0x00>;', node)   # tlmm, 87
        for supply, (prop, ldo, _) in self.SUPPLIES.items():
            ph = re.search(prop + r'-supply = <(0x[0-9a-f]+)>;', node).group(1)
            self.assertRegex(s, rf'pm6125_{ldo}: regulator-{ldo} \{{[^}}]*phandle = <{ph}>;', supply)

    def test_kconfig(self):
        with open(os.path.join(ROOT, 'lts', 'kconfig-required.txt')) as f:
            req = dict(re.findall(r'^(CONFIG_\w+)=(\w+)', f.read(), re.M))
        for opt in ('BT', 'BT_BREDR', 'BT_LE', 'BT_HCIUART', 'BT_HCIUART_SERDEV', 'BT_HCIUART_QCA', 'BT_QCA',
                    'SERIAL_QCOM_GENI', 'SERIAL_DEV_BUS', 'FW_LOADER_COMPRESS_ZSTD'):
            self.assertEqual(req.get('CONFIG_' + opt), 'y', opt)


class RootfsBluetooth(unittest.TestCase):
    def config(self, *names):
        return subprocess.run(['sh', '-c', '. rootfs/config.sh; echo ' + ' '.join(f'"${n}"' for n in names)],
                              cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()

    def test_bt_addr_is_a_fixed_local_unicast_address(self):
        addr, host, dev = self.config('BT_ADDR', 'USB_HOST_ADDR', 'USB_DEV_ADDR')
        self.assertRegex(addr, r'^([0-9a-f]{2}:){5}[0-9a-f]{2}$')
        self.assertEqual(int(addr[:2], 16) & 0b11, 0b10, f'{addr}: not locally administered unicast')
        self.assertNotIn(addr, (host, dev))

    def test_bluez_and_firmware_packages(self):
        packages = self.config('PACKAGES')
        self.assertIn('bluez', packages)
        self.assertIn('linux-firmware-qualcomm-wireless', packages)

    def test_unit_waits_for_the_patched_parameter(self):
        unit = read('rootfs', 'overlay', 'etc', 'systemd', 'system', 'tf2-bluetooth.service')
        self.assertIn('ConditionPathExists=/sys/module/hci_uart/parameters/qca_defer\n', unit)
        self.assertRegex(unit, r'(?m)^After=.*\blocal-fs\.target\b')   # the firmware is on the root filesystem
        # bluetoothd first, so it powers hci0 before the kernel's auto power-off (one firmware download)
        self.assertRegex(unit, r'(?m)^After=.*\bbluetooth\.service\b')
        self.assertIn('Wants=bluetooth.service\n', unit)
        self.assertIn('tf2-bluetooth.service', read('rootfs', 'scripts', 'customize.sh'))
        script = read('rootfs', 'overlay', 'usr', 'local', 'sbin', 'tf2-bluetooth')
        self.assertIn('echo 0 > /sys/module/hci_uart/parameters/qca_defer\n', script)
        self.assertTrue(os.access(os.path.join(ROOT, 'rootfs/overlay/usr/local/sbin/tf2-bluetooth'), os.X_OK))

    def test_bluetoothd_switches_the_offload_codecs_on(self):
        conf = read('rootfs', 'overlay', 'etc', 'systemd', 'system', 'bluetooth.service.d', 'tf2-offload-codecs.conf')
        # the UUID of net/bluetooth/mgmt.c's offload_codecs_uuid; no other experimental feature
        self.assertTrue(conf.endswith('[Service]\nExecStart=\nExecStart=/usr/libexec/bluetooth/bluetoothd '
                                      '--kernel=a6695ace-ee7f-4fb9-881a-5fac66c629af\n'))


if __name__ == '__main__':
    unittest.main()
