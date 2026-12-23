# SPDX-License-Identifier: GPL-2.0-only
"""patch/apply-panel-kd070d76.py, apply-lpg-pm6125.py, apply-dispcc-sm6375.py, apply-ubwc-khaje.py and apply-msm-display.py against excerpts of the 6.18 files they edit."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(__file__), '..')
FIX = os.path.join(ROOT, 'tests', 'fixtures')
PANEL = os.path.join(ROOT, 'patch', 'apply-panel-kd070d76.py')
LPG = os.path.join(ROOT, 'patch', 'apply-lpg-pm6125.py')
DRIVER = os.path.join(ROOT, 'patch', 'panel-kd070d76.c')
DISPCC = os.path.join(ROOT, 'patch', 'apply-dispcc-sm6375.py')
UBWC = os.path.join(ROOT, 'patch', 'apply-ubwc-khaje.py')
MSM = os.path.join(ROOT, 'patch', 'apply-msm-display.py')
MSM_FILES = {'disp/dpu1/dpu_kms.c': 'dpu_kms-6.18-excerpt.c', 'dsi/phy/dsi_phy_7nm.c': 'dsi_phy_7nm-6.18-excerpt.c',
             'msm_fbdev.c': 'msm_fbdev-6.18-excerpt.c', 'msm_mdss.c': 'msm_mdss-6.18-excerpt.c',
             'msm_drv.h': 'msm_drv_h-mdss-6.18-excerpt.h'}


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
        self.panel = os.path.join(self.tree, 'drivers/gpu/drm/panel')
        self.lpg = os.path.join(self.tree, 'drivers/leds/rgb/leds-qcom-lpg.c')
        os.makedirs(self.panel)
        os.makedirs(os.path.dirname(self.lpg))
        self.dispcc = os.path.join(self.tree, 'drivers/clk/qcom/dispcc-sm6375.c')
        os.makedirs(os.path.dirname(self.dispcc))
        shutil.copy(os.path.join(FIX, 'dispcc-sm6375-6.18-excerpt.c'), self.dispcc)
        self.ubwc = os.path.join(self.tree, 'drivers/soc/qcom/ubwc_config.c')
        os.makedirs(os.path.dirname(self.ubwc))
        shutil.copy(os.path.join(FIX, 'ubwc_config-6.18-excerpt.c'), self.ubwc)
        self.msm = os.path.join(self.tree, 'drivers/gpu/drm/msm')
        for f, fix in MSM_FILES.items():
            os.makedirs(os.path.dirname(os.path.join(self.msm, f)), exist_ok=True)
            shutil.copy(os.path.join(FIX, fix), os.path.join(self.msm, f))
        shutil.copy(os.path.join(FIX, 'panel-Kconfig-6.18-excerpt'), os.path.join(self.panel, 'Kconfig'))
        shutil.copy(os.path.join(FIX, 'panel-Makefile-6.18-excerpt'), os.path.join(self.panel, 'Makefile'))
        shutil.copy(os.path.join(FIX, 'leds-qcom-lpg-6.18-excerpt.c'), self.lpg)

    def tearDown(self):
        shutil.rmtree(self.tree)


class ApplyPanel(Tree):
    def test_adds_driver_kconfig_and_makefile(self):
        run(PANEL, self.tree)
        self.assertEqual(read(os.path.join(self.panel, 'panel-kd070d76.c')), read(DRIVER))
        k = read(os.path.join(self.panel, 'Kconfig'))
        self.assertIn('config DRM_PANEL_KD070D76\n\ttristate', k)
        self.assertLess(k.index('config DRM_PANEL_KD070D76'), k.index('config DRM_PANEL_KHADAS_TS050'))
        m = read(os.path.join(self.panel, 'Makefile'))
        self.assertIn('obj-$(CONFIG_DRM_PANEL_KD070D76) += panel-kd070d76.o\n'
                      'obj-$(CONFIG_DRM_PANEL_KHADAS_TS050)', m)

    def test_second_run_changes_nothing(self):
        run(PANEL, self.tree)
        files = ('Kconfig', 'Makefile', 'panel-kd070d76.c')
        once = {f: read(os.path.join(self.panel, f)) for f in files}
        mtime = os.stat(os.path.join(self.panel, 'panel-kd070d76.c')).st_mtime_ns
        run(PANEL, self.tree)
        self.assertEqual({f: read(os.path.join(self.panel, f)) for f in files}, once)
        # an unchanged copy keeps its timestamp, so make does not rebuild it
        self.assertEqual(os.stat(os.path.join(self.panel, 'panel-kd070d76.c')).st_mtime_ns, mtime)

    def test_stale_driver_is_replaced(self):
        run(PANEL, self.tree)
        with open(os.path.join(self.panel, 'panel-kd070d76.c'), 'w') as f:
            f.write('/* old */\n')
        run(PANEL, self.tree)
        self.assertEqual(read(os.path.join(self.panel, 'panel-kd070d76.c')), read(DRIVER))

    def test_refuses_unknown_kconfig(self):
        with open(os.path.join(self.panel, 'Kconfig'), 'w') as f:
            f.write('# no khadas entry\n')
        with self.assertRaises(AssertionError):
            run(PANEL, self.tree)

    def test_driver_matches_board_dts(self):
        """The compatible and the supply and GPIO names the board DTS gives the panel."""
        d = read(DRIVER)
        dts = read(os.path.join(ROOT, 'lts', 'sm6225-toss-front2.dts'))
        self.assertIn('{ .compatible = "toss,kd070d76" }', d)
        self.assertIn('compatible = "toss,kd070d76";', dts)
        for supply in ('vddio', 'vdd'):
            self.assertIn(f'{{ .supply = "{supply}" }}', d)
            self.assertIn(f'{supply}-supply = <', dts)
        for gpio in ('reset', 'boost'):
            self.assertIn(f'devm_gpiod_get(dev, "{gpio}"', d)
            self.assertIn(f'{gpio}-gpios = <&tlmm', dts)


class ApplyLpg(Tree):
    def test_adds_pm6125_entry(self):
        run(LPG, self.tree)
        s = read(self.lpg)
        self.assertIn('static const struct lpg_data pm6125_lpg_data = {\n\t.num_channels = 1,\n'
                      '\t.channels = (const struct lpg_channel_data[]) {\n\t\t{ .base = 0xb300 },', s)
        self.assertLess(s.index('pm6125_lpg_data = {'), s.index('lpg_of_table[]'))
        self.assertIn('{ .compatible = "qcom,pm6125-lpg", .data = &pm6125_lpg_data },', s)

    def test_second_run_changes_nothing(self):
        run(LPG, self.tree)
        once = read(self.lpg)
        run(LPG, self.tree)
        self.assertEqual(read(self.lpg), once)

    def test_refuses_unknown_source(self):
        with open(self.lpg, 'w') as f:
            f.write('/* not leds-qcom-lpg.c */\n')
        with self.assertRaises(AssertionError) as e:
            run(LPG, self.tree)
        self.assertIn('found 0 times instead of once', str(e.exception))

    def test_refuses_a_tree_patched_by_an_older_version(self):
        # an older script inserted other data: a second insertion would define pm6125_lpg_data twice
        run(LPG, self.tree)
        older = read(self.lpg).replace('{ .base = 0xb300 }', '{ .base = 0xb200 }')
        with open(self.lpg, 'w') as f:
            f.write(older)
        with self.assertRaises(AssertionError) as e:
            run(LPG, self.tree)
        self.assertIn('patched by an older version', str(e.exception))
        self.assertEqual(read(self.lpg), older)

    def test_scripts_need_a_tree(self):
        for script in (PANEL, LPG, DISPCC, UBWC, MSM):
            r = subprocess.run([sys.executable, script], capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn('usage:', r.stderr)


class ApplyDispcc(Tree):
    def test_branches_get_their_own_halt_register(self):
        run(DISPCC, self.tree)
        s = read(self.dispcc)
        for name, reg in (('sleep', '0x5004'), ('xo', '0x5008')):
            self.assertIn(f'static struct clk_branch disp_cc_{name}_clk = {{\n\t.halt_reg = {reg},\n'
                          f'\t.halt_check = BRANCH_HALT,\n\t.clkr = {{\n\t\t.enable_reg = {reg},', s)

    def test_second_run_changes_nothing(self):
        run(DISPCC, self.tree)
        once = read(self.dispcc)
        run(DISPCC, self.tree)
        self.assertEqual(read(self.dispcc), once)

    def test_refuses_unknown_source(self):
        with open(self.dispcc, 'w') as f:
            f.write('/* not dispcc-sm6375.c */\n')
        with self.assertRaises(AssertionError):
            run(DISPCC, self.tree)


class ApplyUbwc(Tree):
    def test_khaje_maps_to_sm6115(self):
        run(UBWC, self.tree)
        s = read(self.ubwc)
        self.assertIn('\t{ .compatible = "qcom,khaje", .data = &sm6115_data, },\n'
                      '\t{ .compatible = "qcom,sm4250", .data = &sm6115_data, },', s)

    def test_second_run_changes_nothing(self):
        run(UBWC, self.tree)
        once = read(self.ubwc)
        run(UBWC, self.tree)
        self.assertEqual(read(self.ubwc), once)

    def test_refuses_unknown_source(self):
        with open(self.ubwc, 'w') as f:
            f.write('/* not ubwc_config.c */\n')
        with self.assertRaises(AssertionError):
            run(UBWC, self.tree)


class ApplyMsm(Tree):
    def test_timing_engines_stop_before_the_iommu_attach(self):
        run(MSM, self.tree)
        s = read(os.path.join(self.msm, 'disp/dpu1/dpu_kms.c'))
        self.assertIn('#include <linux/debugfs.h>\n#include <linux/delay.h>\n', s)
        stop = s.index('for (i = 0; i < dpu_kms->catalog->intf_count; i++)\n'
                       '\t\twritel(0, dpu_kms->mmio + dpu_kms->catalog->intf[i].base);\n\tmsleep(20);')
        self.assertLess(s.index('dpu_kms->catalog = of_device_get_match_data'), stop)
        self.assertLess(stop, s.index('rc = _dpu_kms_mmu_init(dpu_kms);'))

    def test_phy_dividers_allow_zero(self):
        run(MSM, self.tree)
        s = read(os.path.join(self.msm, 'dsi/phy/dsi_phy_7nm.c'))
        for shift in ('0, 4', '4, 4'):
            self.assertIn(f'\t\t\t{shift}, CLK_DIVIDER_ONE_BASED | CLK_DIVIDER_ALLOW_ZERO,\n'
                          '\t\t\t&pll_7nm->postdiv_lock);', s)
        self.assertNotIn('CLK_DIVIDER_ONE_BASED, &pll_7nm->postdiv_lock', s)

    def test_phy_state_is_saved_with_the_phy_resumed(self):
        run(MSM, self.tree)
        s = read(os.path.join(self.msm, 'dsi/phy/dsi_phy_7nm.c'))
        self.assertIn('#include <linux/iopoll.h>\n#include <linux/pm_runtime.h>\n', s)
        get = s.index('ret = pm_runtime_resume_and_get(&pdev->dev);')
        self.assertLess(get, s.index('msm_dsi_phy_pll_save_state(phy);'))
        self.assertLess(s.index('pll_7nm->vco_current_rate = pll_7nm->phy->cfg->min_pll_rate;'),
                        s.index('pm_runtime_put(&pdev->dev);'))

    def test_mdss_stays_on_from_its_probe_until_the_splash_pipe_stops(self):
        run(MSM, self.tree)
        m = read(os.path.join(self.msm, 'msm_mdss.c'))
        self.assertIn('\tstruct icc_path *reg_bus_path;\n\tbool splash_hold;\n};\n', m)
        hold = m.index('\tif (!is_mdp5) {\n\t\tret = pm_runtime_resume_and_get(dev);\n')
        # before the children (DSI PHY, DSI host) can probe and suspend the MDSS
        self.assertLess(m.index('platform_set_drvdata(pdev, mdss);'), hold)
        self.assertLess(hold, m.index('\t\tmdss->splash_hold = true;\n'))
        self.assertLess(m.index('\t\tmdss->splash_hold = true;\n'),
                        m.index('ret = of_platform_populate(dev->of_node, NULL, NULL, dev);'))
        d = read(os.path.join(self.msm, 'disp/dpu1/dpu_kms.c'))
        done = d.index('\tmsm_mdss_splash_done(dpu_kms->pdev->dev.parent);\n')
        # released only after the timing engines are stopped and the CTL paths reset
        self.assertLess(d.index('reset of the splash path timed out'), done)
        self.assertLess(done, d.index('dpu_kms->mdss = qcom_ubwc_config_get_data();'))

    def test_mdss_reference_is_dropped_once(self):
        run(MSM, self.tree)
        m = read(os.path.join(self.msm, 'msm_mdss.c'))
        f = m[m.index('void msm_mdss_splash_done(struct device *dev)\n{'):]
        f = f[:f.index('\n}\n')]
        self.assertIn('if (dev->driver != &mdss_platform_driver.driver)\n\t\treturn;', f)
        self.assertLess(f.index('if (!mdss || !mdss->splash_hold)\n\t\treturn;'), f.index('mdss->splash_hold = false;'))
        self.assertLess(f.index('mdss->splash_hold = false;'), f.index('pm_runtime_put(dev);'))
        # defined after the driver it checks against
        self.assertLess(m.index('static struct platform_driver mdss_platform_driver = {'), m.index('void msm_mdss_splash_done('))
        # a probe that fails after the hold, or a removal before the DPU released it, gives it back
        destroy = m[m.index('static void msm_mdss_destroy('):]
        self.assertLess(destroy.index('pm_runtime_put_noidle(msm_mdss->dev);'), destroy.index('pm_runtime_suspend(msm_mdss->dev);'))
        h = read(os.path.join(self.msm, 'msm_drv.h'))
        self.assertIn('void msm_mdss_unregister(void);\nvoid msm_mdss_splash_done(struct device *dev);\n#else\n', h)
        self.assertIn('static inline void msm_mdss_splash_done(struct device *dev) {}\n#endif\n', h)

    def test_fbdev_is_virtfb(self):
        run(MSM, self.tree)
        self.assertIn('\tfbi->flags |= FBINFO_VIRTFB;\n\tfbi->screen_size = bo->size;\n',
                      read(os.path.join(self.msm, 'msm_fbdev.c')))

    def test_refuses_a_tree_patched_by_an_older_version(self):
        run(MSM, self.tree)
        path = os.path.join(self.msm, 'disp/dpu1/dpu_kms.c')
        older = read(path).replace('msleep(20);', 'msleep(40);')
        with open(path, 'w') as f:
            f.write(older)
        with self.assertRaises(AssertionError) as e:
            run(MSM, self.tree)
        self.assertIn('patched by an older version', str(e.exception))
        self.assertEqual(read(path).count('void __iomem *ctl_reset'), 1)

    def test_second_run_changes_nothing(self):
        run(MSM, self.tree)
        once = {f: read(os.path.join(self.msm, f)) for f in MSM_FILES}
        run(MSM, self.tree)
        self.assertEqual({f: read(os.path.join(self.msm, f)) for f in MSM_FILES}, once)

    def test_refuses_unknown_source(self):
        with open(os.path.join(self.msm, 'msm_fbdev.c'), 'w') as f:
            f.write('/* not msm_fbdev.c */\n')
        with self.assertRaises(AssertionError):
            run(MSM, self.tree)


if __name__ == '__main__':
    unittest.main()
