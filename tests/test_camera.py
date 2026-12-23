# SPDX-License-Identifier: GPL-2.0-only
"""The front cameras on the LTS kernel: patch/apply-camera-khaje.py against excerpts of 6.18's gpio Kconfig
and Makefile, camss.c, camss-csiphy-3ph-1-0.c and gc05a2.c, patch/apply-gcc-khaje.py against an excerpt
of gcc-sm6115.c, the build.sh checks and fetch steps that go with them, the board DTS's camera PMIC,
expander, CCI, sensor and CAMSS nodes against the stock ones, the kernel options and the rootfs tools."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
SCRIPT = os.path.join(ROOT, 'patch', 'apply-camera-khaje.py')
FIXTURES = os.path.join(ROOT, 'tests', 'fixtures')
STOCK = subprocess.run(['sh', '-c', '. rootfs/config.sh; printf %s "$STOCK_FDT"'], cwd=ROOT,
                       capture_output=True, text=True, check=True).stdout   # the stock device tree
SOURCES = {'drivers/gpio/Kconfig': 'gpio-Kconfig-6.18-excerpt',
           'drivers/gpio/Makefile': 'gpio-Makefile-6.18-excerpt',
           'drivers/media/platform/qcom/camss/camss.c': 'camss-6.18-excerpt.c',
           'drivers/media/platform/qcom/camss/camss-csiphy-3ph-1-0.c': 'camss-csiphy-3ph-1-0-6.18-excerpt.c',
           'drivers/media/i2c/gc05a2.c': 'gc05a2-6.18-excerpt.c'}
CAMSS = 'drivers/media/platform/qcom/camss/camss.c'
CSIPHY = 'drivers/media/platform/qcom/camss/camss-csiphy-3ph-1-0.c'
GCC_SCRIPT = os.path.join(ROOT, 'patch', 'apply-gcc-khaje.py')
GCC = 'drivers/clk/qcom/gcc-sm6115.c'
GC05A2 = 'drivers/media/i2c/gc05a2.c'


def read(*path):
    with open(os.path.join(ROOT, *path)) as f:
        return f.read()


def block(text, start):
    """The text of the brace block that opens at or after index start."""
    i = text.index('{', start)
    depth = 0
    for j in range(i, len(text)):
        depth += {'{': 1, '}': -1}.get(text[j], 0)
        if depth == 0:
            return text[i:j + 1]
    raise ValueError('unbalanced braces')


def node(text, header):
    """The brace block of the DTS node whose header line contains `header`."""
    return block(text, text.index(header))


def config(*names):
    return subprocess.run(['sh', '-c', '. rootfs/config.sh; echo ' + ' '.join(f'"${n}"' for n in names)],
                          cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()


class ApplyCameraKhaje(unittest.TestCase):
    def setUp(self):
        self.tree = tempfile.mkdtemp()
        for path, fixture in SOURCES.items():
            os.makedirs(os.path.dirname(os.path.join(self.tree, path)), exist_ok=True)
            shutil.copy(os.path.join(FIXTURES, fixture), os.path.join(self.tree, path))

    def tearDown(self):
        shutil.rmtree(self.tree)

    def run_patch(self):
        return subprocess.run([sys.executable, SCRIPT, self.tree], capture_output=True, text=True)

    def src(self, path):
        with open(os.path.join(self.tree, path)) as f:
            return f.read()

    def all_sources(self):
        files = dict(SOURCES)
        files['drivers/gpio/gpio-aw95016.c'] = None
        return {p: self.src(p) for p in files}

    def test_aw95016_driver_added(self):
        self.assertEqual(self.run_patch().returncode, 0)
        k = self.src('drivers/gpio/Kconfig')
        entry = k[k.index('config GPIO_AW95016\n'):k.index('config GPIO_FXL6408\n')]
        self.assertIn('\tselect GPIO_REGMAP\n', entry)
        self.assertIn('\tselect REGMAP_I2C\n', entry)
        self.assertLess(k.index('menu "I2C GPIO expanders"'), k.index('config GPIO_AW95016\n'))
        self.assertIn('obj-$(CONFIG_GPIO_AMD8111)\t\t+= gpio-amd8111.o\n'
                      'obj-$(CONFIG_GPIO_AW95016)\t\t+= gpio-aw95016.o\n', self.src('drivers/gpio/Makefile'))
        self.assertEqual(self.src('drivers/gpio/gpio-aw95016.c'), read('patch', 'gpio-aw95016.c'))

    def test_camss_sm6115_is_qcm2290_with_khaje_csiphy_rails(self):
        self.assertEqual(self.run_patch().returncode, 0)
        s = self.src(CAMSS)
        phy2290 = block(s, s.index('csiphy_res_2290[] = {'))
        phy6115 = block(s, s.index('csiphy_res_6115[] = {'))
        self.assertEqual(phy2290.count('{ "vdd-csiphy-1p2", "vdd-csiphy-1p8" }'), 2)
        self.assertEqual(phy6115, phy2290.replace('{ "vdd-csiphy-1p2", "vdd-csiphy-1p8" }',
                                                  '{ "vdd-csiphy-0p9", "vdd-csiphy-1p2" }'))
        res2290 = block(s, s.index('qcm2290_resources = {'))
        res6115 = block(s, s.index('sm6115_resources = {'))
        self.assertEqual(res6115, res2290.replace('csiphy_res_2290', 'csiphy_res_6115'))
        self.assertIn('\t{ .compatible = "qcom,sm6115-camss", .data = &sm6115_resources },\n'
                      '\t{ .compatible = "qcom,sm8250-camss", .data = &sm8250_resources },\n', s)
        # the tables it uses are defined before it
        self.assertLess(s.index('csiphy_res_6115[] = {'), s.index('sm6115_resources = {'))

    def test_csiphy_takes_the_stock_v1_2_1_lanes_under_sm6115(self):
        self.assertEqual(self.run_patch().returncode, 0)
        s = self.src(CSIPHY)
        t = block(s, s.index('lane_regs_sm6115[] = {'))
        rows = re.findall(r'\{0x([0-9a-f]{4}), 0x([0-9a-f]{2}|10), (0x00|1000), (\w+)\}', t)
        regs = {int(a, 16): (int(v, 16), kind) for a, v, _, kind in rows}
        # stock csiphy_common_reg_1_2_1: CTRL0 3, 1 ms, then 2; it ends at 2 with 0x884 set
        self.assertEqual(rows[0], ('0800', '03', '1000', 'CSIPHY_DEFAULT_PARAMS'))
        self.assertEqual(rows[-2:], [('0800', '02', '0x00', 'CSIPHY_DEFAULT_PARAMS'),
                                     ('0884', '01', '0x00', 'CSIPHY_DEFAULT_PARAMS')])
        # four data lanes and the clock lane, each with a settle count
        for base, mode in ((0x000, 0x8d), (0x200, 0x8d), (0x400, 0x8d), (0x600, 0x8d), (0x700, 0x80)):
            with self.subTest(lane=hex(base)):
                self.assertEqual(regs[base], (mode, 'CSIPHY_DEFAULT_PARAMS'))
                self.assertEqual(regs[base + 0x08][1], 'CSIPHY_SETTLE_CNT_LOWER_BYTE')
                self.assertEqual(regs[base + 0x3c], (0xb8, 'CSIPHY_DEFAULT_PARAMS'))
        self.assertEqual(regs[0x070c], (0xa5, 'CSIPHY_DEFAULT_PARAMS'))
        self.assertEqual(len(re.findall('CSIPHY_SETTLE_CNT_LOWER_BYTE', t)), 5)
        # qcm2290 keeps its own table; sm6115 takes the new one
        init = s[s.index('static int csiphy_init('):]   # the excerpt ends inside the function
        case = init[init.index('case CAMSS_2290:'):init.index('case CAMSS_8280XP:')]
        self.assertLess(case.index('"qcom,sm6115-camss"'), case.index('lane_regs_sm6115[0]'))
        self.assertLess(case.index('lane_regs_sm6115[0]'), case.index('lane_regs_qcm2290[0]'))
        self.assertIn('#include <linux/of.h>\n', s)
        self.assertLess(s.index('lane_regs_sm6115[] = {'), s.index('lane_regs_qcm2290[] = {'))

    def test_gc05a2_powerdown_follows_the_stock_sequence(self):
        self.assertEqual(self.run_patch().returncode, 0)
        s = self.src(GC05A2)
        self.assertIn('\tstruct gpio_desc *reset_gpio;\n\tstruct gpio_desc *pwdn_gpio;\n', s)
        on = block(s, s.index('static int gc05a2_power_on('))
        # stock: RESET high, then STANDBY high and 5 ms before the first access
        self.assertLess(on.index('clk_prepare_enable'), on.index('reset_gpio, 0)'))
        self.assertLess(on.index('reset_gpio, 0)'), on.index('pwdn_gpio, 0)'))
        self.assertIn('fsleep(gc05a2->pwdn_gpio ? 5 * USEC_PER_MSEC : GC05A2_SLEEP_US);', on)
        off = block(s, s.index('static int gc05a2_power_off('))
        # stock: STANDBY low first, then RESET, then the clock and rails
        self.assertLess(off.index('pwdn_gpio, 1)'), off.index('clk_disable_unprepare'))
        self.assertLess(off.index('pwdn_gpio, 1)'), off.index('reset_gpio, 1)'))
        probe = s[s.index('static int gc05a2_probe('):]   # the excerpt ends inside the function
        # optional, powered down until the first power-on
        self.assertIn('devm_gpiod_get_optional(dev, "powerdown", GPIOD_OUT_HIGH);', probe)

    def test_gc05a2_reads_the_chip_id_at_probe(self):
        self.assertEqual(self.run_patch().returncode, 0)
        s = self.src(GC05A2)
        probe = s[s.index('static int gc05a2_probe('):]
        # after the GPIOs and the subdev's drvdata, before anything is registered; powered off again
        # also when the ID is wrong
        order = ['"powerdown", GPIOD_OUT_HIGH', 'v4l2_i2c_subdev_init(', 'ret = gc05a2_power_on(dev);',
                 'ret = gc05a2_identify_module(gc05a2);\n\tgc05a2_power_off(dev);\n\tif (ret)',
                 'gc05a2_init_controls(gc05a2)', 'v4l2_async_register_subdev_sensor(']
        pos = [probe.index(x) for x in order]
        self.assertEqual(pos, sorted(pos))

    def test_build_sh_checks_match_the_patched_tree(self):
        b = read('build.sh')
        checks = {CAMSS: re.search(r"grep -q '([^']+)' drivers/media/platform/qcom/camss/camss\.c", b),
                  CSIPHY: re.search(r"grep -q '([^']+)' drivers/media/platform/qcom/camss/camss-csiphy-3ph-1-0\.c", b),
                  GC05A2: re.search(r"grep -q '([^']+)' drivers/media/i2c/gc05a2\.c", b),
                  'drivers/gpio/Kconfig': re.search(r'grep -q "(\^config GPIO_AW95016\$)" drivers/gpio/Kconfig', b)}
        for path, m in checks.items():
            self.assertIsNotNone(m, path)
        self.assertIn('cmp -s $T/patch/gpio-aw95016.c drivers/gpio/gpio-aw95016.c', b)
        pat = {p: m.group(1).replace('\\\\', '\\') for p, m in checks.items()}
        pat[CSIPHY] = pat[CSIPHY].replace('\\[', '[').replace('\\]', ']')   # a grep pattern
        before = {p: self.src(p) for p in pat}
        self.assertEqual(self.run_patch().returncode, 0)
        for path, p in pat.items():
            with self.subTest(path=path):
                self.assertIsNone(re.search(p, before[path], re.M) if path.endswith('Kconfig') else
                                  (p in before[path] or None))
                after = self.src(path)
                self.assertTrue(re.search(p, after, re.M) if path.endswith('Kconfig') else p in after)
        # each check is the last edit its file gets
        script = read('patch', 'apply-camera-khaje.py')
        self.assertIn(pat[GC05A2], script[script.rindex('\nedit(S,'):].replace('\\\\', '\\'))
        self.assertIn(pat[CSIPHY], script[script.rindex('\nedit(P,'):])

    def test_second_run_changes_nothing(self):
        self.assertEqual(self.run_patch().returncode, 0)
        once = self.all_sources()
        self.assertEqual(self.run_patch().returncode, 0)
        self.assertEqual(self.all_sources(), once)

    def test_refuses_unknown_source(self):
        for path in SOURCES:
            with self.subTest(path=path):
                shutil.rmtree(self.tree)
                self.setUp()
                with open(os.path.join(self.tree, path), 'w') as f:
                    f.write('/* not the 6.18 source */\n')
                r = self.run_patch()
                self.assertNotEqual(r.returncode, 0)
                self.assertIn('not the source this patch is for', r.stderr)

    def test_fetch_kernel_applies_it(self):
        self.assertIn('python3 $T/patch/apply-camera-khaje.py /src/linux-$KVER\n', read('lts', 'fetch-kernel.sh'))


class ApplyGccKhaje(unittest.TestCase):
    def setUp(self):
        self.tree = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.tree, 'drivers/clk/qcom'))
        shutil.copy(os.path.join(FIXTURES, 'gcc-sm6115-6.18-excerpt.c'), os.path.join(self.tree, GCC))

    def tearDown(self):
        shutil.rmtree(self.tree)

    def run_patch(self):
        return subprocess.run([sys.executable, GCC_SCRIPT, self.tree], capture_output=True, text=True)

    def src(self):
        with open(os.path.join(self.tree, GCC)) as f:
            return f.read()

    def test_khaje_plls_under_their_own_compatible(self):
        self.assertEqual(self.run_patch().returncode, 0)
        s = self.src()
        self.assertIn('\t{ .compatible = "qcom,gcc-sm6115" },\n\t{ .compatible = "qcom,khaje-gcc" },\n', s)
        probe = block(s, s.index('static int gcc_sm6115_probe('))
        khaje = probe[probe.index('"qcom,khaje-gcc"'):probe.index('} else {')]
        sm6115 = probe[probe.index('} else {'):]
        self.assertIn('gcc_khaje_configure_plls(regmap);', khaje)
        for n in (8, 9, 10, 11):
            self.assertIn(f'clk_alpha_pll_configure(&gpll{n}, regmap, &gpll{n}_config);', sm6115)
            self.assertNotIn(f'&gpll{n}_config', khaje)
        f = block(s, s.index('static void gcc_khaje_configure_plls('))
        # the PLLs the firmware sets up are only read and voted for; the kernel configures the others
        self.assertIn('khaje_fixed[] = { &gpll0, &gpll3, &gpll4, &gpll6, &gpll7 };', s)
        self.assertIn('&clk_alpha_pll_fixed_lucid_ops', f)
        self.assertIn('khaje_lucid[] = { &gpll8, &gpll10, &gpll11 };', s)
        # each retyped clock gets its own init data, sized by its list
        self.assertIn('khaje_fixed_init[ARRAY_SIZE(khaje_fixed)];', s)
        self.assertIn('khaje_lucid_init[ARRAY_SIZE(khaje_lucid)][2];', s)
        inits = re.findall(r'khaje_pll_set_ops\([^;]*?&(khaje_\w+_init\[[^]]*\](?:\[\d\])?)', f, re.S)
        self.assertEqual(sorted(inits), sorted(['khaje_fixed_init[i]', 'khaje_lucid_init[i][0]',
                                                'khaje_lucid_init[i][1]', 'khaje_gpll9_init[0]',
                                                'khaje_gpll9_init[1]']))
        self.assertIn('clk_lucid_pll_configure(lucid[i], regmap, lucid_config[i]);', f)
        self.assertIn('gpll9.regs = clk_alpha_pll_regs[CLK_ALPHA_PLL_TYPE_ZONDA];', f)
        self.assertIn('clk_zonda_pll_configure(&gpll9, regmap, &khaje_gpll9_config);', f)
        self.assertEqual(f.count('->freq_tbl = khaje_ftbl_gcc_camss_mclk_clk_src;'), 1)
        for n in range(4):
            self.assertIn(f'&gcc_camss_mclk{n}_clk_src', f)
        self.assertEqual(f.count('gcc_camss_ope_clk_src.freq_tbl = khaje_ftbl_gcc_camss_ope_clk_src;'), 1)
        # everything it uses comes before the probe
        self.assertLess(s.index('static void gcc_khaje_configure_plls('), s.index('static int gcc_sm6115_probe('))

    def test_ufs_ice_clock_is_left_running(self):
        self.assertEqual(self.run_patch().returncode, 0)
        s = self.src()
        ice = block(s, s.index('static struct clk_branch gcc_ufs_phy_ice_core_clk = {'))
        self.assertIn('.flags = CLK_SET_RATE_PARENT | CLK_IGNORE_UNUSED,', ice)

    def test_mclk_is_24_mhz_from_gpll9(self):
        self.assertEqual(self.run_patch().returncode, 0)
        s = self.src()
        cfg = block(s, s.index('khaje_gpll9_config = {'))
        l = int(re.search(r'\.l = (0x[0-9a-f]+),', cfg).group(1), 16)
        self.assertNotIn('.alpha', cfg)
        div = re.search(r'khaje_post_div_table_gpll9_out_main\[\] = \{\n\t\{ 0x3, (\d+) \}', s)
        # user_ctl bits 9:8 select the divider the table names
        self.assertEqual(int(re.search(r'\.user_ctl_val = (0x[0-9a-f]+),', cfg).group(1), 16) >> 8 & 3, 3)
        m = re.search(r'F\(24000000, P_GPLL9_OUT_MAIN, 1, (\d+), (\d+)\)', s)
        self.assertEqual(19200000 * l // int(div.group(1)) * int(m.group(1)) // int(m.group(2)), 24000000)

    def test_ope_never_asks_for_gpll9(self):
        self.assertEqual(self.run_patch().returncode, 0)
        s = self.src()
        table = block(s, s.index('khaje_ftbl_gcc_camss_ope_clk_src[] = {'))
        rows = re.findall(r'F\((\d+), (P_\w+), (\d+), 0, 0\)', table)
        # the stock rates (gcc-khaje.c); GPLL9 feeds the MCLK of the running sensors
        self.assertEqual(rows, [('19200000', 'P_BI_TCXO', '1')] + [
            (r, 'P_GPLL8_OUT_MAIN', '1') for r in ('200000000', '266600000', '480000000', '580000000')])
        lo, hi = map(int, re.search(r'khaje_lucid_vco\[\] = \{\n\t\{ (\d+), (\d+)', s).groups())
        for r, _, _ in rows[1:]:
            self.assertTrue(lo <= 2 * int(r) <= hi, r)      # the main output is GPLL8 / 2

    def test_build_sh_check_is_the_last_edit(self):
        b = read('build.sh')
        m = re.search(r"grep -q '([^']+)' drivers/clk/qcom/gcc-sm6115\.c", b)
        self.assertIsNotNone(m)
        self.assertNotIn(m.group(1), self.src())
        self.assertEqual(self.run_patch().returncode, 0)
        self.assertIn(m.group(1), self.src())
        script = read('patch', 'apply-gcc-khaje.py')
        self.assertIn(m.group(1), script[script.rindex('\nedit(F,'):])

    def test_second_run_changes_nothing(self):
        self.assertEqual(self.run_patch().returncode, 0)
        once = self.src()
        self.assertEqual(self.run_patch().returncode, 0)
        self.assertEqual(self.src(), once)

    def test_refuses_unknown_source(self):
        with open(os.path.join(self.tree, GCC), 'w') as f:
            f.write('/* not the 6.18 source */\n')
        r = self.run_patch()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('not the source this patch is for', r.stderr)

    def test_fetch_kernel_applies_it(self):
        self.assertIn('python3 $T/patch/apply-gcc-khaje.py /src/linux-$KVER\n', read('lts', 'fetch-kernel.sh'))

    def test_board_selects_it(self):
        self.assertIn('&gcc {\n\tcompatible = "qcom,khaje-gcc", "qcom,gcc-sm6115";\n};',
                      read('lts', 'sm6225-toss-front2.dts'))


class Aw95016Driver(unittest.TestCase):
    """patch/gpio-aw95016.c against the datasheet's register map and the stock logcat's chip ID."""

    def test_register_map(self):
        s = read('patch', 'gpio-aw95016.c')
        regs = dict(re.findall(r'#define (AW95016_\w+)\s+(0x[0-9a-f]+|\d+)', s))
        # P0DI/P1DI input, P0DO/P1DO output, P0DIR/P1DIR direction (1 = output), chip ID register
        self.assertEqual({k: int(v, 0) for k, v in regs.items()},
                         {'AW95016_P0DI': 0x00, 'AW95016_P0DO': 0x02, 'AW95016_P0DIR': 0x06,
                          'AW95016_ID': 0x70, 'AW95016_ID_VALUE': 0x80, 'AW95016_NGPIO': 16})
        self.assertIn('config.reg_dat_base = GPIO_REGMAP_ADDR(AW95016_P0DI);', s)
        self.assertIn('config.reg_set_base = GPIO_REGMAP_ADDR(AW95016_P0DO);', s)
        self.assertIn('config.reg_dir_out_base = GPIO_REGMAP_ADDR(AW95016_P0DIR);', s)
        self.assertIn('config.ngpio_per_reg = 8;', s)
        self.assertIn('{ .compatible = "awinic,aw95016" }', s)

    def test_reset_is_pulsed_before_the_id_read(self):
        s = read('patch', 'gpio-aw95016.c')
        probe = block(s, s.index('static int aw95016_probe('))
        self.assertIn('devm_gpiod_get_optional(dev, "reset", GPIOD_OUT_HIGH);', probe)
        self.assertLess(probe.index('gpiod_set_value_cansleep(reset, 0);'), probe.index('AW95016_ID, &id'))
        self.assertLess(probe.index('AW95016_ID, &id'), probe.index('devm_gpio_regmap_register'))


class BoardCamera(unittest.TestCase):
    """The board DTS against the stock camera nodes (the stock live_fdt.dts, STOCK_FDT)."""

    @classmethod
    def setUpClass(cls):
        cls.dts = read('lts', 'sm6225-toss-front2.dts')
        cls.cam = cls.dts[cls.dts.index('\n * Front camera 0: GalaxyCore GC05A2'):]

    def stock(self):
        if not os.path.exists(STOCK):
            self.skipTest(f'{STOCK} missing')
        with open(STOCK) as f:
            return f.read()

    def test_sensor_node(self):
        sensor = node(self.cam, 'camera@37 {')
        self.assertIn('compatible = "galaxycore,gc05a2";', sensor)
        self.assertIn('reg = <0x37>;', sensor)          # stock slave_addr 0x6e (8-bit)
        self.assertIn('clocks = <&gcc GCC_CAMSS_MCLK0_CLK>;', sensor)
        self.assertIn('assigned-clock-rates = <24000000>;', sensor)   # stock module powerSetting MCLK
        self.assertIn('reset-gpios = <&tlmm 18 GPIO_ACTIVE_LOW>;', sensor)
        self.assertIn('powerdown-gpios = <&cam_ex1 14 GPIO_ACTIVE_LOW>;', sensor)
        for supply, ldo in (('avdd', 'pm8008_l4'), ('dvdd', 'pm8008_l2'), ('dovdd', 'pm8008_l7')):
            self.assertIn(f'{supply}-supply = <&{ldo}>;', sensor)
        self.assertIn('data-lanes = <1 2>;', sensor)
        self.assertIn('link-frequencies = /bits/ 64 <448000000>;', sensor)
        # on CCI master 0, the expander on master 1
        bus0 = node(self.cam, 'cci_i2c0: i2c-bus@0 {')
        self.assertIn('camera@37 {', bus0)
        self.assertIn('cam_ex1: gpio@20 {', node(self.cam, 'cci_i2c1: i2c-bus@1 {'))

    def test_against_stock_sensor0(self):
        s = self.stock()
        st = node(s, 'qcom,cam-sensor0 {')
        # MCLK0 gpio20, reset gpio18, PWDN ex1 line 14, CUSTOM1 ex3 line 1 (phandles 0x82 tlmm, 0x354 ex1, 0xec ex3)
        self.assertIn('gpios = <0x82 0x14 0x00 0x82 0x12 0x00 0x354 0x0e 0x00 0xec 0x01 0x00>;', st)
        self.assertIn('cci-master = <0x00>;', st)
        self.assertIn('csiphy-sd-index = <0x00>;', st)
        self.assertIn('cam_vdig-supply = <0x24a>;', st)    # L2P
        self.assertIn('cam_vana-supply = <0x24c>;', st)    # L4P
        self.assertIn('cam_vio-supply = <0x24f>;', st)     # L7P
        self.assertIn('L2P: qcom,pm8008-l2@4100 {', s)
        self.assertIn('L4P: qcom,pm8008-l4@4300 {', s)
        self.assertIn('L7P: qcom,pm8008-l7@4400 {', s)
        ex1 = node(s, 'aw95016-ex1@20 {')
        self.assertIn('cci-master = <0x01>;', ex1)
        self.assertIn('reset-gpio = <0x82 0x31 0x00>;', ex1)     # gpio49
        ex3 = node(s, 'aw95016_ex3: aw95016-ex3@20 {')
        self.assertIn('reset-gpio = <0x82 0x3c 0x00>;', ex3)     # gpio60
        self.assertIn('gpios = <0x82 0x53 0x00 0x82 0x54 0x00>;', node(s, 'i2c_quectel: i2c_gpio {'))

    def test_sensor1_node(self):
        sensor = node(self.cam, 'camera@3f {')
        self.assertIn('compatible = "galaxycore,gc05a2";', sensor)
        self.assertIn('reg = <0x3f>;', sensor)          # stock slave_addr 0x7e (8-bit)
        self.assertIn('clocks = <&gcc GCC_CAMSS_MCLK1_CLK>;', sensor)
        self.assertIn('assigned-clock-rates = <24000000>;', sensor)
        self.assertIn('pinctrl-0 = <&cam1_mclk_default &cam1_reset_default>;', sensor)
        self.assertIn('reset-gpios = <&tlmm 19 GPIO_ACTIVE_LOW>;', sensor)
        self.assertIn('powerdown-gpios = <&cam_ex1 15 GPIO_ACTIVE_LOW>;', sensor)
        for supply, ldo in (('avdd', 'pm8008_l6'), ('dvdd', 'pm8008_l2'), ('dovdd', 'pm8008_l7')):
            self.assertIn(f'{supply}-supply = <&{ldo}>;', sensor)
        self.assertIn('remote-endpoint = <&csiphy1_ep>;', sensor)
        self.assertIn('camera@3f {', node(self.cam, 'cci_i2c0: i2c-bus@0 {'))
        port = node(node(self.cam, 'camss: camss@5c11000 {'), 'port@1 {')
        self.assertIn('data-lanes = <0 1>;', port)
        self.assertIn('remote-endpoint = <&cam1_ep>;', port)
        hog = node(node(self.cam, 'cam_ex3: gpio@20 {'), 'cam1-custom1-hog {')
        self.assertIn('gpios = <8 GPIO_ACTIVE_HIGH>;', hog)
        self.assertIn('output-high;', hog)
        l6 = node(node(self.cam, 'pm8008: pmic@8 {'), 'ldo6 {')
        self.assertIn('regulator-min-microvolt = <2800000>;', l6)
        self.assertIn('regulator-max-microvolt = <2800000>;', l6)
        pins = self.dts[self.dts.index('cam1_mclk_default: '):]
        self.assertIn('pins = "gpio21";\n\t\tfunction = "cam_mclk";\n\t\tdrive-strength = <8>;', pins)
        self.assertIn('pins = "gpio19";', node(self.dts, 'cam1_reset_default: '))

    def test_against_stock_sensor1(self):
        s = self.stock()
        st = node(s, 'qcom,cam-sensor1 {')
        # MCLK1 gpio21, reset gpio19, PWDN ex1 line 15, CUSTOM1 ex3 line 8
        self.assertIn('gpios = <0x82 0x15 0x00 0x82 0x13 0x00 0x354 0x0f 0x00 0xec 0x08 0x00>;', st)
        self.assertIn('cci-master = <0x00>;', st)
        self.assertIn('csiphy-sd-index = <0x01>;', st)
        self.assertIn('clocks = <0x81 0x1a>;', st)          # GCC_CAMSS_MCLK1_CLK
        self.assertIn('cam_vdig-supply = <0x24a>;', st)    # L2P
        self.assertIn('cam_vana-supply = <0x24e>;', st)    # L6P
        self.assertIn('cam_vio-supply = <0x24f>;', st)     # L7P
        self.assertIn('regulator-name = "pm8008_l6";', node(s, 'L6P: qcom,pm8008-l6@4400 {'))
        self.assertIn('rgltr-min-voltage = <0x1b7740 0x2ab980 0x124f80 0x00>;', st)   # VANA 2.8 V

    def test_expanders(self):
        ex1 = node(self.cam, 'cam_ex1: gpio@20 {')
        self.assertIn('compatible = "awinic,aw95016";', ex1)
        self.assertIn('reset-gpios = <&tlmm 49 GPIO_ACTIVE_LOW>;', ex1)
        ex3 = node(self.cam, 'cam_ex3: gpio@20 {')
        self.assertIn('reset-gpios = <&tlmm 60 GPIO_ACTIVE_LOW>;', ex3)
        hog = node(ex3, 'cam0-custom1-hog {')
        self.assertIn('gpios = <1 GPIO_ACTIVE_HIGH>;', hog)
        self.assertIn('output-high;', hog)
        bus = node(self.cam, 'i2c-gpio {')
        self.assertIn('sda-gpios = <&tlmm 83 (GPIO_ACTIVE_HIGH | GPIO_OPEN_DRAIN)>;', bus)
        self.assertIn('scl-gpios = <&tlmm 84 (GPIO_ACTIVE_HIGH | GPIO_OPEN_DRAIN)>;', bus)
        self.assertIn('i2c-gpio,delay-us = <20>;', bus)    # stock 0x14

    def test_camera_pmic_at_the_stock_voltages(self):
        pm = node(self.cam, 'pm8008: pmic@8 {')
        self.assertIn('reset-gpios = <&tlmm 26 GPIO_ACTIVE_LOW>;', pm)     # stock pm8008_active
        self.assertIn('interrupts-extended = <&tlmm 25 IRQ_TYPE_EDGE_RISING>;', pm)   # stock <0x19 0x01>
        self.assertIn('vdd-l1-l2-supply = <&pm6125_s6>;', pm)
        self.assertIn('vdd-l7-supply = <&pm6125_s7>;', pm)
        for ldo, uv in (('ldo2', 1200000), ('ldo4', 2800000), ('ldo7', 1800000)):
            n = node(pm, f'{ldo} {{')
            self.assertIn(f'regulator-min-microvolt = <{uv}>;', n)
            self.assertIn(f'regulator-max-microvolt = <{uv}>;', n)
        self.assertIn('pm8008: pmic@8 {', node(self.dts, '&i2c2 {\n\tpm8008'))
        regs = node(self.dts, 'regulators-0 {')
        for smps, uv in (('s6', 1352000), ('s7', 2040000)):    # stock qcom,init-voltage
            n = node(regs, f'pm6125_{smps}: {smps} {{')
            self.assertIn(f'regulator-min-microvolt = <{uv}>;', n)
            self.assertIn('regulator-always-on;', n)

    def test_cci_and_camss_at_the_stock_addresses(self):
        cci = node(self.cam, 'cci: cci@5c1b000 {')
        self.assertIn('reg = <0x0 0x05c1b000 0x0 0x1000>;', cci)
        self.assertIn('interrupts = <GIC_SPI 206 IRQ_TYPE_EDGE_RISING>;', cci)
        self.assertIn('assigned-clock-rates = <37500000>;', cci)
        camss = node(self.cam, 'camss: camss@5c11000 {')
        self.assertIn('compatible = "qcom,sm6115-camss";', camss)
        regs = re.findall(r'<0x0 (0x[0-9a-f]+) 0x0 0x[0-9a-f]+>', camss[camss.index('reg = '):camss.index('reg-names')])
        names = re.findall(r'"(\w+)"', camss[camss.index('reg-names'):camss.index('clocks')])
        irqs = re.findall(r'GIC_SPI (\d+)', camss[camss.index('interrupts = '):camss.index('interrupt-names')])
        inames = re.findall(r'"(\w+)"', camss[camss.index('interrupt-names'):camss.index('interconnects')])
        self.assertEqual(dict(zip(names, (int(r, 16) for r in regs))),
                         {'top': 0x5c11000, 'csid0': 0x5c6e000, 'csid1': 0x5c75000, 'csiphy0': 0x5c52000,
                          'csiphy1': 0x5c54000, 'vfe0': 0x5c6f000, 'vfe1': 0x5c76000})
        self.assertEqual(dict(zip(inames, map(int, irqs))),
                         {'csid0': 210, 'csid1': 212, 'csiphy0': 72, 'csiphy1': 73, 'vfe0': 211, 'vfe1': 213})
        self.assertIn('vdd-csiphy-0p9-supply = <&pm6125_l4>;', camss)
        self.assertIn('vdd-csiphy-1p2-supply = <&pm6125_l18>;', camss)
        self.assertIn('data-lanes = <0 1>;', node(camss, 'port@0 {'))

    def test_against_stock_camss(self):
        s = self.stock()
        self.assertIn('reg = <0x5c1b000 0x1000>;', node(s, 'cam_cci0: qcom,cci0 {'))
        self.assertIn('interrupts = <0x00 0xce 0x01>;', node(s, 'cam_cci0: qcom,cci0 {'))
        for header, irq in (('cam_tfe_csid0: qcom,tfe_csid0@5c6e000 {', 0xd2), ('cam_tfe0: qcom,tfe0@5c6e000 {', 0xd3),
                            ('cam_tfe_csid1: qcom,tfe_csid1@5c75000 {', 0xd4), ('cam_tfe1: qcom,tfe1@5c75000 {', 0xd5),
                            ('cam_csiphy0: qcom,csiphy0 {', 0x48), ('cam_csiphy1: qcom,csiphy1 {', 0x49)):
            self.assertIn(f'interrupts = <0x00 {irq:#04x} 0x01>;', node(s, header))
        phy = node(s, 'cam_csiphy0: qcom,csiphy0 {')
        self.assertIn('reg = <0x5c52000 0x2000>;', phy)
        self.assertIn('reg = <0x5c54000 0x2000>;', node(s, 'cam_csiphy1: qcom,csiphy1 {'))
        self.assertIn('mipi-csi-vdd2-supply = <0xfb>;', phy)   # pm6125_l18
        self.assertIn('mipi-csi-vdd1-supply = <0xf8>;', phy)   # pm6125_l4
        self.assertIn('iommus = <0x7e 0x400 0x00>;', node(s, 'msm_cam_smmu_tfe {'))

    def test_kconfig(self):
        k = read('lts', 'kconfig-required.txt')
        for opt in ('MFD_QCOM_PM8008', 'REGULATOR_QCOM_PM8008', 'I2C_GPIO', 'GPIO_AW95016', 'I2C_QCOM_CCI',
                    'MEDIA_CONTROLLER', 'VIDEO_V4L2_SUBDEV_API', 'VIDEO_QCOM_CAMSS', 'VIDEO_GC05A2'):
            self.assertRegex(k, rf'(?m)^CONFIG_{opt}=y ')


class RootfsCamera(unittest.TestCase):
    def test_v4l_utils_in_the_image(self):
        self.assertIn('v4l-utils', config('CAMERA_PACKAGES'))
        self.assertIn('v4l-utils', config('PACKAGES'))
        self.assertIn('check "media-ctl and v4l2-ctl"', read('rootfs', 'scripts', 'check-image.sh'))


if __name__ == '__main__':
    unittest.main()
