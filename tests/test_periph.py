# SPDX-License-Identifier: GPL-2.0-only
"""Board peripherals on the LTS kernel: the board DTS's keys, control lines, AW95016 expanders and UARTs
against the stock ones (the stock live_fdt.dts, STOCK_FDT), the kernel options and the rootfs tools;
patch/apply-tlmm-khaje.py against an excerpt of 6.18's pinctrl-sm6115.c."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
STOCK = subprocess.run(['sh', '-c', '. rootfs/config.sh; printf %s "$STOCK_FDT"'], cwd=ROOT,
                       capture_output=True, text=True, check=True).stdout   # the stock device tree


def read(*path):
    with open(os.path.join(ROOT, *path)) as f:
        return f.read()


def node(text, header):
    """The brace block of the DTS node whose header line contains `header`."""
    i = text.index('{', text.index(header))
    depth = 0
    for j in range(i, len(text)):
        depth += {'{': 1, '}': -1}.get(text[j], 0)
        if depth == 0:
            return text[i:j + 1]
    raise ValueError('unbalanced braces')


def config(*names):
    return subprocess.run(['sh', '-c', '. rootfs/config.sh; echo ' + ' '.join(f'"${n}"' for n in names)],
                          cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()


def line_names(block):
    """The gpio-line-names list of a node as a Python list."""
    m = re.search(r'gpio-line-names = (.*?);', block, re.S)
    return re.findall(r'"([^"]*)"', re.sub(r'/\*.*?\*/', '', m.group(1)))


class Stock:
    def stock(self):
        if not os.path.exists(STOCK):
            self.skipTest(f'{STOCK} missing')
        with open(STOCK) as f:
            return f.read()


class ApplyTlmmKhaje(unittest.TestCase):
    SCRIPT = os.path.join(ROOT, 'patch', 'apply-tlmm-khaje.py')

    def setUp(self):
        self.tree = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.tree, 'drivers/pinctrl/qcom'))
        self.c = os.path.join(self.tree, 'drivers/pinctrl/qcom/pinctrl-sm6115.c')
        shutil.copy(os.path.join(ROOT, 'tests', 'fixtures', 'pinctrl-sm6115-6.18-excerpt.c'), self.c)

    def tearDown(self):
        shutil.rmtree(self.tree)

    def run_patch(self):
        return subprocess.run([sys.executable, self.SCRIPT, self.tree], capture_output=True, text=True)

    def source(self):
        with open(self.c) as f:
            return f.read()

    def test_requested_pads_go_to_the_tlmm(self):
        self.assertEqual(self.run_patch().returncode, 0)
        s = self.source()
        pingroup = s[s.index('#define PINGROUP('):s.index('/* ... */')]
        # the stock pinctrl-khaje's bits
        self.assertRegex(pingroup, r'\.egpio_enable = 12,')
        self.assertRegex(pingroup, r'\.egpio_present = 11,')
        # pinctrl-msm hands a pad back when the function index is egpio_func: no group may have that index
        self.assertEqual(int(re.search(r'\.nfuncs = (\d+),', pingroup).group(1)),
                         int(re.search(r'\.egpio_func = (\d+),', node(s, 'sm6115_tlmm = {')).group(1)))
        # the string build.sh checks for
        self.assertIn("grep -q '\\.egpio_func = 10,' drivers/pinctrl/qcom/pinctrl-sm6115.c", read('build.sh'))

    def test_second_run_changes_nothing(self):
        self.run_patch()
        once = self.source()
        self.assertEqual(self.run_patch().returncode, 0)
        self.assertEqual(self.source(), once)

    def test_refuses_unknown_source(self):
        with open(self.c, 'w') as f:
            f.write('/* not pinctrl-sm6115.c */\n')
        r = self.run_patch()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('not the source this patch is for', r.stderr)

    def test_fetch_kernel_applies_it(self):
        self.assertIn('python3 $T/patch/apply-tlmm-khaje.py /src/linux-$KVER\n', read('lts', 'fetch-kernel.sh'))


class Keys(unittest.TestCase, Stock):
    @classmethod
    def setUpClass(cls):
        cls.dts = read('lts', 'sm6225-toss-front2.dts')

    def test_gpio_keys(self):
        keys = node(self.dts, '\tgpio-keys {')
        for name, pin, code in (('sp_alarm_ap', 0, 249), ('sp_buzz_ap', 4, 250)):
            k = keys[keys.index(f'label = "{name}";'):]
            k = k[:k.index('}')]
            self.assertIn(f'gpios = <&tlmm {pin} GPIO_ACTIVE_LOW>;', k)
            self.assertIn(f'linux,code = <{code}>;', k)
            self.assertIn('debounce-interval = <15>;', k)
            self.assertIn('wakeup-source;', k)
        pads = node(self.dts, 'sp_keys_default: ')
        self.assertIn('pins = "gpio0";\n\t\t\tfunction = "gpio";\n\t\t\tdrive-strength = <2>;\n\t\t\tbias-pull-up;', pads)
        self.assertIn('pins = "gpio4";\n\t\t\tfunction = "gpio";\n\t\t\tdrive-strength = <2>;\n\t\t\tbias-disable;', pads)

    def test_against_stock_gpio_keys(self):
        s = node(self.stock(), '\t\tgpio_keys {')
        self.assertIn('gpios = <0x82 0x00 0x01>;\n\t\t\t\tlinux,input-type = <0x01>;\n\t\t\t\tlinux,code = <0xf9>;', s)
        self.assertIn('gpios = <0x82 0x04 0x01>;\n\t\t\t\tlinux,input-type = <0x01>;\n\t\t\t\tlinux,code = <0xfa>;', s)
        self.assertEqual(s.count('debounce-interval = <0x0f>;'), 2)

    def test_pon_keys(self):
        self.assertIn('&pon_pwrkey {\n\tstatus = "okay";\n};', self.dts)
        self.assertIn('&pon_resin {\n\tlinux,code = <KEY_VOLUMEDOWN>;\n\tstatus = "okay";\n};', self.dts)

    def test_against_stock_pon(self):
        pon = node(self.stock(), 'qcom,power-on@800 {')
        self.assertIn('qcom,pon-type = <0x00>;\n\t\t\t\t\t\tqcom,pull-up = <0x01>;\n\t\t\t\t\t\tlinux,code = <0x74>;', pon)
        self.assertIn('qcom,pon-type = <0x01>;\n\t\t\t\t\t\tqcom,pull-up = <0x01>;\n\t\t\t\t\t\tlinux,code = <0x72>;', pon)
        self.assertIn('qcom,pon-dbc-delay = <0x3d09>;', pon)   # 15625 us, pm6125.dtsi's debounce


class ControlLines(unittest.TestCase, Stock):
    @classmethod
    def setUpClass(cls):
        cls.dts = read('lts', 'sm6225-toss-front2.dts')
        cls.tlmm = node(cls.dts, '\n&tlmm {')

    def test_line_names(self):
        names = line_names(self.tlmm)
        self.assertEqual(len(names), 114)
        for pin, name in ((0, 'sp_alarm_ap'), (1, 'ap-sp-rst-n'), (4, 'sp_buzz_ap'), (5, 'ap-sp-wake-n'),
                          (14, 'hub-en'), (24, 'dongleio1'), (27, 'dongleio2'), (44, 'up-vdd-en'),
                          (52, 'rs232-pwr'), (108, 'pmt-pwr-en'), (60, 'ex3-reset'), (68, 'ex2-reset'),
                          (67, 'ex3-int'), (93, 'ex2-int')):
            self.assertEqual(names[pin], name, pin)

    def test_states_as_stock_leaves_them(self):
        st = node(self.tlmm, 'board_ctrl_default: ')
        self.assertNotIn('function', st)   # the TLMM claims it before its functions exist
        self.assertIn('pinctrl-0 = <&board_ctrl_default>;', self.tlmm[:self.tlmm.index('panel_reset_active')])
        pwr = node(st, 'pwr-en-pins {')
        for prop in ('pins = "gpio1", "gpio44", "gpio52", "gpio108";', 'drive-strength = <8>;', 'bias-pull-up;',
                     'output-high;'):
            self.assertIn(prop, pwr)
        for header, pin, ds, bias in (('sp-wake-pins {', 5, 2, 'bias-disable;'), ('hub-en-pins {', 14, 2, 'bias-pull-up;')):
            b = node(st, header)
            self.assertIn(f'pins = "gpio{pin}";', b)
            self.assertIn(f'drive-strength = <{ds}>;', b)
            self.assertIn(bias, b)
            self.assertIn('output-high;', b)
        io = node(st, 'dongle-io-pins {')
        for prop in ('pins = "gpio24", "gpio27";', 'drive-strength = <16>;', 'bias-pull-up;', 'input-enable;'):
            self.assertIn(prop, io)

    def test_sp_lines_are_hogs(self):
        for name, pin in (('ap-sp-rst-n', 1), ('ap-sp-wake-n', 5), ('up-vdd-en', 44), ('hub-en', 14)):
            hog = node(self.tlmm, f'{name}-hog {{')
            self.assertIn('gpio-hog;', hog)
            self.assertIn(f'gpios = <{pin} GPIO_ACTIVE_HIGH>;', hog)
            self.assertIn('output-high;', hog)
        # the userspace lines are not hogged
        self.assertNotIn('rs232-pwr-hog', self.dts)
        self.assertNotIn('pmt-pwr-en-hog', self.dts)

    def test_against_stock(self):
        s = self.stock()
        q = node(s, '\t\tquec_gpio {')
        for prop in ('hub-en-gpios = <0x82 0x0e 0x00>;', 'pmt-pwr-en-gpios = <0x82 0x6c 0x00>;',
                     'ap-sp-rst-n = <0x82 0x01 0x00>;', 'up-vdd-en = <0x82 0x2c 0x00>;',
                     'rs232-pwr = <0x82 0x34 0x00>;', 'ap-sp-wake-n = <0x82 0x05 0x00>;'):
            self.assertIn(prop, q)
        act = node(s, 'quectel_gpio_active: quectel_gpio_active {')
        self.assertIn('pins = "gpio1", "gpio44", "gpio52", "gpio108";\n\t\t\t\t\t\tdrive-strength = <0x08>;\n'
                      '\t\t\t\t\t\tbias-pull-up;', act)
        for n, pin in (('dongleio1', 0x18), ('dongleio2', 0x1b)):
            self.assertIn(f'level-gpios = <0x82 {pin:#04x} 0x00>;', node(s, f'{n}: {n} {{'))
        dc = node(s, 'sunmi_dongle_io1_config_default: sunmi_dongle_io1_config_default {')
        self.assertIn('drive-strength = <0x10>;\n\t\t\t\t\tbias-pull-up;', dc)
        vbus = node(s, 'donglevbus: donglevbus {')
        self.assertIn('enable-gpios = <0xec 0x0b 0x00>;', vbus)   # ex3 line 11
        self.assertIn('init-active-high;', vbus)


class Expanders(unittest.TestCase, Stock):
    @classmethod
    def setUpClass(cls):
        cls.dts = read('lts', 'sm6225-toss-front2.dts')

    def test_ex2(self):
        i2c2 = node(self.dts, '\n&i2c2 {\n\tstatus')
        ex2 = node(i2c2, 'gpio@20 {')
        self.assertIn('compatible = "awinic,aw95016";', ex2)
        self.assertIn('reset-gpios = <&tlmm 68 GPIO_ACTIVE_LOW>;', ex2)
        self.assertIn('gpio-controller;', ex2)

    def test_ex3_lines(self):
        ex3 = node(self.dts, 'cam_ex3: gpio@20 {')
        names = line_names(ex3)
        self.assertEqual(len(names), 16)
        self.assertEqual({i: n for i, n in enumerate(names) if n},
                         {1: 'cam0-custom1', 8: 'cam1-custom1', 11: 'donglevbus'})
        hog = node(ex3, 'donglevbus-hog {')
        self.assertIn('gpios = <11 GPIO_ACTIVE_HIGH>;', hog)
        self.assertIn('output-high;', hog)
        ex1 = node(self.dts, 'cam_ex1: gpio@20 {')
        self.assertEqual({i: n for i, n in enumerate(line_names(ex1)) if n}, {14: 'cam0-pwdn', 15: 'cam1-pwdn'})

    def test_against_stock(self):
        s = self.stock()
        ex2 = node(s, 'aw95016_ex2: aw95016-ex2@20 {')
        self.assertIn('reset-gpio = <0x82 0x44 0x00>;', ex2)     # gpio68
        self.assertIn('irq-gpio = <0x82 0x5d 0x00>;', ex2)       # gpio93
        self.assertIn('aw95016_ex2 = "/soc/qcom,qupv3_0_geni_se@4ac0000/i2c@4a88000/aw95016-ex2@20";', s)
        ex3 = node(s, 'aw95016_ex3: aw95016-ex3@20 {')
        self.assertIn('irq-gpio = <0x82 0x43 0x00>;', ex3)       # gpio67
        # the camera lines on ex1 (phandle 0x354) and ex3 (0xec)
        self.assertIn('gpio-req-tbl-label = "CAMIF_MCLK0", "CAM_RESET0", "CAM_PWDN0", "CAM_CUSTOM1";', s)
        self.assertIn('gpios = <0x82 0x15 0x00 0x82 0x13 0x00 0x354 0x0f 0x00 0xec 0x08 0x00>;', s)


class Uarts(unittest.TestCase, Stock):
    @classmethod
    def setUpClass(cls):
        cls.dts = read('lts', 'sm6225-toss-front2.dts')

    def test_nodes(self):
        qup = node(self.dts, '\n&qupv3_id_0 {\n\tuart0')
        for n, addr, irq, pins, fn in ((0, '04a80000', 327, '"gpio2", "gpio3"', 'qup0'),
                                       (1, '04a84000', 328, '"gpio69", "gpio70"', 'qup1'),
                                       (5, '04a94000', 332, '"gpio16", "gpio17"', 'qup5')):
            u = node(qup, f'uart{n}: serial@{addr[1:]} {{')
            self.assertIn('compatible = "qcom,geni-uart";', u)
            self.assertIn(f'reg = <0x0 0x{addr} 0x0 0x4000>;', u)
            self.assertIn(f'GIC_SPI {irq} IRQ_TYPE_LEVEL_HIGH', u)
            self.assertIn(f'clocks = <&gcc GCC_QUPV3_WRAP0_S{n}_CLK>;', u)
            self.assertIn(f'pinctrl-0 = <&uart{n}_default>;', u)
            self.assertIn(f'pinctrl-1 = <&uart{n}_sleep>;', u)
            self.assertIn('pinctrl-names = "default", "sleep";', u)
            sl = node(self.dts, f'uart{n}_sleep: ')
            self.assertIn(f'pins = {pins};', sl)
            self.assertIn('function = "gpio";', sl)
            self.assertIn('bias-pull-down;', sl)
            self.assertIn('drive-strength = <2>;', sl)
            st = node(self.dts, f'uart{n}_default: ')
            self.assertIn(f'pins = {pins};', st)
            self.assertIn(f'function = "{fn}";', st)
            self.assertIn('drive-strength = <2>;', st)
            self.assertIn('bias-disable;', st)
        aliases = node(self.dts, 'aliases {')
        for a in ('serial1 = &uart3;', 'serial2 = &uart0;', 'serial3 = &uart5;', 'serial4 = &uart1;'):
            self.assertIn(a, aliases)

    def test_against_stock(self):
        s = self.stock()
        for se, addr, irq, pins, fn in ((0, '4a80000', 0x147, '"gpio2", "gpio3"', 'qup0'),
                                        (1, '4a84000', 0x148, '"gpio69", "gpio70"', 'qup1'),
                                        (5, '4a94000', 0x14c, '"gpio16", "gpio17"', 'qup5')):
            u = node(s, f'qupv3_se{se}_2uart: qcom,qup_uart@{addr} {{')
            self.assertIn(f'interrupts-extended = <0x01 0x00 {irq:#x} 0x04>;', u)
            self.assertIn('status = "ok";', u)
            act = node(s, f'qupv3_se{se}_2uart_active: qupv3_se{se}_2uart_active {{')
            self.assertIn(f'pins = {pins};\n\t\t\t\t\t\tfunction = "{fn}";', act)
            self.assertIn('drive-strength = <0x02>;\n\t\t\t\t\t\tbias-disable;', act)
            sl = node(s, f'qupv3_se{se}_2uart_sleep: qupv3_se{se}_2uart_sleep {{')
            self.assertIn(f'pins = {pins};\n\t\t\t\t\t\tfunction = "gpio";', sl)
            self.assertIn('drive-strength = <0x02>;\n\t\t\t\t\t\tbias-pull-down;', sl)


class Kernel(unittest.TestCase):
    def test_kconfig(self):
        k = read('lts', 'kconfig-required.txt')
        for opt in ('KEYBOARD_GPIO', 'POWER_RESET_QCOM_PON', 'INPUT_PM8941_PWRKEY', 'GPIO_CDEV',
                    'SERIAL_QCOM_GENI', 'GPIO_AW95016'):
            self.assertRegex(k, rf'(?m)^CONFIG_{opt}=y ')


class Rootfs(unittest.TestCase):
    def test_tools_in_the_image(self):
        self.assertEqual(config('PERIPH_PACKAGES'), ['gpiod'])
        self.assertIn('gpiod', config('PACKAGES'))
        self.assertIn('check "gpioinfo and gpioset"', read('rootfs', 'scripts', 'check-image.sh'))

    def test_power_key_is_ignored_on_a_short_press(self):
        conf = read('rootfs', 'overlay', 'etc', 'systemd', 'logind.conf.d', 'tf2-powerkey.conf')
        self.assertRegex(conf, r'(?m)^HandlePowerKey=ignore$')
        self.assertRegex(conf, r'(?m)^HandlePowerKeyLongPress=poweroff$')
        check = read('rootfs', 'scripts', 'check-image.sh')
        self.assertIn('logind ignores a short power key press', check)
        self.assertIn('HandlePowerKeyLongPress (254+)', check)


if __name__ == '__main__':
    unittest.main()
