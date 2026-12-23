# SPDX-License-Identifier: GPL-2.0-only
"""patch/apply-gpucc-khaje.py and apply-adreno-khaje.py against excerpts of the 6.18 files they edit, and
the LTS board DTS's GPU OPP table against the stock GPU table and the speed-bin bits the patch adds."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(__file__), '..')
FIX = os.path.join(ROOT, 'tests', 'fixtures')
GPUCC = os.path.join(ROOT, 'patch', 'apply-gpucc-khaje.py')
GPUCC_SRC = os.path.join(ROOT, 'patch', 'gpucc-khaje.c')
ADRENO = os.path.join(ROOT, 'patch', 'apply-adreno-khaje.py')
DTS = os.path.join(ROOT, 'lts', 'sm6225-toss-front2.dts')
FILES = {'drivers/clk/qcom/Kconfig': 'clk-qcom-Kconfig-6.18-excerpt',
         'drivers/clk/qcom/Makefile': 'clk-qcom-Makefile-6.18-excerpt',
         'drivers/clk/qcom/clk-alpha-pll.c': 'clk-alpha-pll-6.18-excerpt.c',
         'drivers/gpu/drm/msm/adreno/a6xx_catalog.c': 'a6xx_catalog-6.18-excerpt.c',
         'drivers/gpu/drm/msm/msm_drv.h': 'msm_drv_h-6.18-excerpt.h',
         'drivers/gpu/drm/msm/msm_kms.c': 'msm_kms-6.18-excerpt.c',
         'drivers/gpu/drm/msm/msm_drv.c': 'msm_drv-6.18-excerpt.c'}

# stock qcom,gpu-pwrlevel-bins (the stock live_fdt.dts): fuse -> {MHz: (qcom,level, qcom,bus-freq)}
STOCK_BINS = {
    0x00: {1260: (416, 7), 1114.8: (416, 7), 1025: (384, 6), 785: (256, 5), 600: (192, 4), 465: (128, 3), 320: (64, 2)},
    0xeb: {1114.8: (416, 7), 1025: (384, 6), 785: (256, 5), 600: (192, 4), 465: (128, 3), 320: (64, 2)},
    0xd8: {1025: (384, 6), 785: (256, 5), 600: (192, 4), 465: (128, 3), 320: (64, 2)},
    0x9d: {745: (256, 11), 600: (192, 8), 465: (128, 7), 320: (64, 4)},
    0x7f: {600: (192, 11), 465: (128, 7), 320: (64, 4)},
}
STOCK_DDR_KBPS = [0, 1562500, 4273437, 6000000, 7945312, 12148437, 14093750, 16343750]   # qcom,bus-table-ddr
# sm6115.dtsi rpmpd OPP labels -> RPM_SMD_LEVEL
CORNER = {'rpmpd_opp_low_svs': 64, 'rpmpd_opp_svs': 128, 'rpmpd_opp_svs_plus': 192, 'rpmpd_opp_nom': 256,
          'rpmpd_opp_nom_plus': 320, 'rpmpd_opp_turbo': 384, 'rpmpd_opp_turbo_plus': 416}
# rates the stock GPU clock controller (gpucc-khaje.c) has; 1260 needs a corner the RPM domains here lack
LEFT_OUT = {(0x00, 1260), (0x9d, 745)}


# kernel shims around the clk-alpha-pll.c excerpt: the PLL's L and alpha registers are an array
ZONDA_HARNESS_HEAD = r'''
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
typedef uint32_t u32;
typedef uint64_t u64;
#define BIT(n) (1UL << (n))
#define PLL_ALPHA_MSB BIT(15)
#define ALPHA_BITWIDTH 32
#define min(a, b) ((a) < (b) ? (a) : (b))
#define ALPHA_SHIFT(w) min(w, ALPHA_BITWIDTH)
#define do_div(n, base) ({ u64 __r = (n) % (base); (n) /= (base); __r; })
struct clk_hw { int unused; };
struct clk_alpha_pll { struct { void *regmap; } clkr; };
static u32 regs[2];
#define PLL_L_VAL(pll) 0
#define PLL_ALPHA_VAL(pll) 1
static int regmap_read(void *map, int reg, u32 *val) { *val = regs[reg]; return 0; }
#define to_clk_alpha_pll(hw) ((struct clk_alpha_pll *)(hw))
#define pll_alpha_width(pll) 16
struct clk_ops { void *enable, *disable, *is_enabled, *recalc_rate, *determine_rate, *set_rate; };
#define clk_zonda_pll_enable 0
#define clk_zonda_pll_disable 0
#define clk_trion_pll_is_enabled 0
#define clk_alpha_pll_determine_rate 0
#define clk_zonda_pll_set_rate 0
#define EXPORT_SYMBOL_GPL(sym)
'''
# what clk_zonda_pll_set_rate writes for each rate, then the rate read back: "L alpha read-back"
ZONDA_HARNESS_MAIN = r'''
int main(int argc, char **argv)
{
	const unsigned long prate = 19200000;
	struct clk_alpha_pll pll;
	for (int i = 1; i < argc; i++) {
		unsigned long rate = strtoul(argv[i], NULL, 10);
		u32 l;
		u64 a;
		alpha_pll_round_rate(rate, prate, &l, &a, 16);
		if (a & PLL_ALPHA_MSB)
			zonda_pll_adjust_l_val(rate, prate, &l);
		regs[0] = l;
		regs[1] = a;
		printf("%u %llu %lu\n", l, (unsigned long long)a,
		       clk_zonda_pll_recalc_rate((struct clk_hw *)&pll, prate));
	}
	return 0;
}
'''


def run(script, tree):
    r = subprocess.run([sys.executable, script, tree], capture_output=True, text=True)
    if r.returncode:
        raise AssertionError(r.stderr)
    return r


def read(path):
    with open(path) as f:
        return f.read()


class Tree(unittest.TestCase):
    def setUp(self):
        self.tree = tempfile.mkdtemp()
        for f, fix in FILES.items():
            os.makedirs(os.path.dirname(self.path(f)), exist_ok=True)
            shutil.copy(os.path.join(FIX, fix), self.path(f))

    def tearDown(self):
        shutil.rmtree(self.tree)

    def path(self, f):
        return os.path.join(self.tree, f)

    def snapshot(self):
        return {f: read(self.path(f)) for f in FILES}


class ApplyGpucc(Tree):
    def test_adds_driver_kconfig_and_makefile(self):
        run(GPUCC, self.tree)
        self.assertEqual(read(self.path('drivers/clk/qcom/gpucc-khaje.c')), read(GPUCC_SRC))
        k = read(self.path('drivers/clk/qcom/Kconfig'))
        self.assertIn('config SM_GPUCC_KHAJE\n\ttristate', k)
        self.assertLess(k.index('config SM_GPUCC_6115'), k.index('config SM_GPUCC_KHAJE'))
        self.assertLess(k.index('config SM_GPUCC_KHAJE'), k.index('config SM_GPUCC_6125'))
        self.assertIn('obj-$(CONFIG_SM_GPUCC_KHAJE) += gpucc-khaje.o\nobj-$(CONFIG_SM_GPUCC_6125)',
                      read(self.path('drivers/clk/qcom/Makefile')))

    def test_zonda_pll(self):
        # L = rate / parent rate + 1 when the alpha is negative, not the rate itself; the rate read
        # back takes that alpha as negative
        run(GPUCC, self.tree)
        pll = read(self.path('drivers/clk/qcom/clk-alpha-pll.c'))
        self.assertIn('\t*l = quotient + 1;\n', pll)
        self.assertNotIn('*l = rate', pll)
        ops = pll[pll.index('const struct clk_ops clk_alpha_pll_zonda_ops'):]
        self.assertIn('\t.recalc_rate = clk_zonda_pll_recalc_rate,\n', ops)
        self.assertLess(pll.index('clk_zonda_pll_recalc_rate(struct clk_hw *hw'), pll.index(ops))

    @unittest.skipUnless(shutil.which('cc'), 'needs a C compiler')
    def test_zonda_rates(self):
        """The patched 6.18 functions, compiled: each GFX3D rate's PLL rate as the hardware makes it (the
        MSB alpha negative) and as read back, against the rate asked for."""
        run(GPUCC, self.tree)
        src = os.path.join(self.tree, 'zonda.c')
        with open(src, 'w') as f:
            f.write(ZONDA_HARNESS_HEAD + read(self.path('drivers/clk/qcom/clk-alpha-pll.c')) + ZONDA_HARNESS_MAIN)
        exe = os.path.join(self.tree, 'zonda')
        subprocess.run(['cc', '-w', '-o', exe, src], check=True)
        prate = 19200000
        vcos = [2 * r for r in GpuccDriver.gfx3d_rates(self)]
        out = subprocess.run([exe] + [str(v) for v in vcos], capture_output=True, text=True, check=True).stdout
        for vco, line in zip(vcos, out.splitlines()):
            l, a, back = (int(x) for x in line.split())
            hw = prate * l + prate * (a - (1 << 16) if a & 0x8000 else a) / (1 << 16)
            self.assertLessEqual(abs(hw - vco), prate / (1 << 16), (vco, l, a))
            self.assertLessEqual(abs(back - hw), 1, (vco, l, a))
        self.assertTrue(any(int(line.split()[1]) & 0x8000 for line in out.splitlines()))

    def test_second_run_changes_nothing(self):
        run(GPUCC, self.tree)
        once = self.snapshot()
        mtime = os.stat(self.path('drivers/clk/qcom/gpucc-khaje.c')).st_mtime_ns
        run(GPUCC, self.tree)
        self.assertEqual(self.snapshot(), once)
        self.assertEqual(os.stat(self.path('drivers/clk/qcom/gpucc-khaje.c')).st_mtime_ns, mtime)

    def test_older_zonda_patch_stops(self):
        # a tree patched by the version that rounded L from the remainder
        p = self.path('drivers/clk/qcom/clk-alpha-pll.c')
        with open(p) as f:
            older = f.read().replace('*l = rate + (u32)', '*l = quotient + (u32)')
        with open(p, 'w') as f:
            f.write(older)
        r = subprocess.run([sys.executable, GPUCC, self.tree], capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('older version', r.stderr)
        self.assertEqual(read(p), older)

    def test_stale_driver_is_replaced(self):
        run(GPUCC, self.tree)
        with open(self.path('drivers/clk/qcom/gpucc-khaje.c'), 'a') as f:
            f.write('/* stale */\n')
        run(GPUCC, self.tree)
        self.assertEqual(read(self.path('drivers/clk/qcom/gpucc-khaje.c')), read(GPUCC_SRC))


class GpuccDriver(unittest.TestCase):
    """The GFX3D rates of patch/gpucc-khaje.c are the DTS OPP rates, all from the PLL's divided output."""

    def gfx3d_rates(self):
        src = read(GPUCC_SRC)
        tbl = src[src.index('ftbl_gpu_cc_gx_gfx3d_clk_src[] = {'):]
        tbl = tbl[:tbl.index('};')]
        rates = [int(r) for r in re.findall(r'F\((\d+), P_GPU_CC_PLL0_OUT_MAIN, 1, 0, 0\)', tbl)]
        assert len(rates) == tbl.count('F('), 'a GFX3D rate not from PLL0_OUT_MAIN / 1'
        return rates

    def test_pll_and_branches_set_up_by_the_common_probe(self):
        # qcom_cc_really_probe configures driver_data's PLLs and registers after the runtime resume
        src = read(GPUCC_SRC)
        self.assertRegex(src, r'static struct clk_alpha_pll gpu_cc_pll0 = \{[^;]*\.config = &gpu_cc_pll0_config,')
        self.assertRegex(src, r'gpu_cc_khaje_plls\[\] = \{\s*&gpu_cc_pll0,\s*\};')
        self.assertIn('.alpha_plls = gpu_cc_khaje_plls,', src)
        self.assertIn('.clk_regs_configure = gpu_cc_khaje_regs_configure,', src)
        desc = src[src.index('static const struct qcom_cc_desc gpu_cc_khaje_desc'):]
        desc = desc[:desc.index('};')]
        self.assertIn('.driver_data = &gpu_cc_khaje_driver_data,', desc)
        self.assertIn('.use_rpm = true,', desc)
        probe = src[src.index('static int gpu_cc_khaje_probe'):]
        probe = probe[:probe.index('\n}\n')]
        self.assertIn('return qcom_cc_probe(pdev, &gpu_cc_khaje_desc);', probe)
        self.assertNotIn('configure', probe)

    def test_gfx3d_rates_match_the_opps(self):
        src = read(GPUCC_SRC)
        rates = self.gfx3d_rates()
        self.assertEqual(sorted(rates), sorted(DtsGpu('test_gpu_node').table()))
        # a Zonda PLL at twice the GPU rate stays inside the stock VCO range
        self.assertIn('{ 595200000, 3600000000, 0 }', src)
        self.assertLessEqual(2 * max(rates), 3600000000)
        self.assertIn('.compatible = "qcom,khaje-gpucc"', src)


class ApplyAdreno(Tree):
    def test_speed_bins_and_client_open(self):
        run(ADRENO, self.tree)
        cat = read(self.path('drivers/gpu/drm/msm/adreno/a6xx_catalog.c'))
        bins = re.findall(r'\{ (\d+), +(\d+) \}', cat[cat.index('.speedbins'):])
        self.assertEqual([(int(f), int(b)) for f, b in bins],
                         [(0, 0), (206, 1), (200, 2), (157, 3), (127, 4), (235, 5), (216, 6)])
        self.assertIn('\tstruct task_struct *kms_client_task;\n', read(self.path('drivers/gpu/drm/msm/msm_drv.h')))
        kms = read(self.path('drivers/gpu/drm/msm/msm_kms.c'))
        self.assertIn('\tpriv->kms_client_task = current;\n\tdrm_client_setup(ddev, NULL);\n'
                      '\tpriv->kms_client_task = NULL;\n', kms)
        drv = read(self.path('drivers/gpu/drm/msm/msm_drv.c'))
        self.assertRegex(drv, r'if \(\(\(struct msm_drm_private \*\)dev->dev_private\)->kms_client_task != current\)\n'
                              r'\t\tload_gpu\(dev\);\n\n\treturn context_init')

    def test_second_run_changes_nothing(self):
        run(ADRENO, self.tree)
        once = self.snapshot()
        run(ADRENO, self.tree)
        self.assertEqual(self.snapshot(), once)

    def test_older_patch_stops(self):
        # a tree patched by the version that marked the fbdev client's open with a flag
        h = self.path('drivers/gpu/drm/msm/msm_drv.h')
        with open(h) as f:
            older = f.read().replace('\tbool is_a2xx;\n', '\tbool is_a2xx;\n\tbool kms_client_setup;\n')
        with open(h, 'w') as f:
            f.write(older)
        r = subprocess.run([sys.executable, ADRENO, self.tree], capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('older version', r.stderr)
        self.assertEqual(read(h), older)


class DtsGpu(unittest.TestCase):
    """The board's GPU OPP table: stock rates, corners and bandwidths, bits per stock speed bin."""
    BITS = {0x00: 0, 0x9d: 3, 0x7f: 4, 0xeb: 5, 0xd8: 6}     # the fuse -> bit map of apply-adreno-khaje.py

    def table(self):
        dts = read(DTS)
        t = dts[dts.index('&gpu_opp_table {'):]
        t = t[:t.index('\n};\n')]
        out = {}
        for m in re.finditer(r'\n\topp-(\d+) \{(.*?)\n\t\};', t, re.S):
            body = m.group(2)
            hz = int(re.search(r'opp-hz = /bits/ 64 <(\d+)>;', body).group(1))
            self.assertEqual(int(m.group(1)), hz)
            out[hz] = (CORNER[re.search(r'required-opps = <&(\w+)>;', body).group(1)],
                       int(re.search(r'opp-peak-kBps = <(\d+)>;', body).group(1)),
                       int(re.search(r'opp-supported-hw = <(0x[0-9a-f]+)>;', body).group(1), 16))
        return out

    def test_upstream_opps_deleted(self):
        dts = read(DTS)
        for mhz in (320, 465, 600, 745, 820, 900, 950, 980):
            self.assertIn(f'/delete-node/ opp-{mhz}000000;', dts)

    def test_each_bin_gets_its_stock_rates(self):
        table = self.table()
        for fuse, bit in self.BITS.items():
            got = {hz for hz, (_, _, hw) in table.items() if hw & (1 << bit)}
            want = {int(mhz * 1000000) for mhz in STOCK_BINS[fuse] if (fuse, mhz) not in LEFT_OUT}
            self.assertEqual(got, want, hex(fuse))
        used = 0
        for _, _, hw in table.values():
            used |= hw
        self.assertEqual(used, sum(1 << b for b in self.BITS.values()))

    def test_corner_and_bandwidth_are_stock(self):
        table = self.table()
        for hz, (corner, kbps, _) in table.items():
            level, bus = STOCK_BINS[0xeb][hz / 1000000 if hz % 1000000 else hz // 1000000]
            self.assertEqual(corner, level, hz)
            self.assertEqual(kbps, STOCK_DDR_KBPS[bus], hz)

    def test_gpu_node(self):
        dts = read(DTS)
        gpu = dts[dts.index('\n&gpu {'):]
        gpu = gpu[:gpu.index('\n};\n')]
        self.assertIn('status = "okay";', gpu)
        self.assertIn('firmware-name = "qcom/sm6225/toss-front2/a610_zap.mdt";', gpu)
        self.assertIn('interconnect-names = "gfx-mem";', gpu)
        cc = dts[dts.index('\n&gpucc {'):]
        cc = cc[:cc.index('\n};\n')]
        self.assertIn('compatible = "qcom,khaje-gpucc";', cc)
        self.assertIn('power-domains = <&rpmpd SM6115_VDDMX>;', cc)
        for node in ('gmu_wrapper', 'adreno_smmu'):
            self.assertNotRegex(dts, r'&' + node + r' \{\s*status = "disabled";')


if __name__ == '__main__':
    unittest.main()
