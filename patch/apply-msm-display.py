# SPDX-License-Identifier: GPL-2.0-only
"""msm display fixes for khaje: splash handover, DSI PHY state at probe, MDSS kept on until the handover, fbdev
memory flag.

  python3 apply-msm-display.py <tree>     tree: the kernel source (lts/fetch-kernel.sh passes it)

dpu_kms.c: ABL leaves INTF_1 running with a pipe that scans out its splash buffer at 0x5c000000.
dpu_kms_hw_init attaches msm's own IOMMU domain, which does not map that buffer, so every frame until the
first modeset faults (arm-smmu "Unhandled context fault", SID 0x420) and the panel's first commands time
out. Resetting the MDSS core at probe instead (the dispcc BCR) also resets the DSI PHY, whose PLL then
fails to lock when the PHY's clocks are registered, and it blanks the screen while the console is still
on simplefb. The timing engines are switched off just before the domain attach, after msm took the
framebuffer over from simplefb; one frame later no pipe fetches, and a reset of the CTL paths (register
0x30, CTL_SW_RESET in dpu_hw_ctl.c) drops the splash pipe's staging, which the first modeset would
otherwise fetch for one frame after it starts the timing engine.

dsi_phy_7nm.c: the PHY's bit and pixel post-dividers (CMN_CLK_CFG0) read 0 after the PHY is powered up
and before the PLL rate is set, and the first link clock setup recomputes their rates in that window
("Zero divisor and CLK_DIVIDER_ALLOW_ZERO not set", five stack traces per boot). CLK_DIVIDER_ALLOW_ZERO
makes a 0 read as divide-by-one until the rate is programmed.

dsi_phy_7nm.c, probe: the PHY saves ABL's PLL state for the first enable, which resets the PHY and
restores that state before the link clocks are set. The save reads the registers without resuming the
PHY, so its interface clock is off and everything reads 0, while the clock registration just before
(which does resume it) read ABL's pixel clock mux as "bit clock / 2". The first enable then restores mux
0 (bit clock) under a clock tree that still believes "/ 2": the pixel clock runs at 177.5 MHz instead
of 88.7 MHz, the DPU at 120 frames a second, and the DSI video FIFO overflows. The save now runs with
the PHY resumed.

msm_mdss.c: the MDSS gets runtime PM at probe, and its children's probes resume and suspend it (the DSI
PHY's state save, the DSI host's version read) before dpu_kms_hw_init stops the splash pipe. Each suspend
gates the MDSS's AXI and MDP clocks under that pipe's fetch. A gate that lands during a read leaves the
read unanswered: the CTL path never leaves its reset (CTL_SW_RESET stays 1, "reset of the splash path
timed out"), no frame is flushed, the DSI command DMA and every vblank wait time out, and the pipe's
danger signal stays raised, which throttles the CPUs' DDR access to about 26 MB/s for the rest of the
boot. The MDSS probe takes a runtime reference before it adds the children and dpu_kms_hw_init drops it
once the splash pipe is stopped and its own IOMMU domain attached (msm_mdss_splash_done); a DPU that fails
before that leaves the MDSS resumed.

msm_fbdev.c: the fbdev buffer is a kernel mapping drawn by the sys_* helpers, which want FBINFO_VIRTFB
("framebuffer is not in virtual address space").

Running it again changes nothing.
"""
from tf2patch import edit, tree

R = tree('apply-msm-display.py') + 'drivers/gpu/drm/msm/'


def ed(f, old, new, mark):
    edit(R + f, old, new, mark)


ed('disp/dpu1/dpu_kms.c', '#include <linux/debugfs.h>\n',
   '#include <linux/debugfs.h>\n#include <linux/delay.h>\n#include <linux/iopoll.h>\n', '<linux/iopoll.h>')
ANCHOR = '''	/*
	 * Now we need to read the HW catalog and initialize resources such as
	 * clocks, regulators, GDSC/MMAGIC, ioremap the register ranges etc
	 */
	rc = _dpu_kms_mmu_init(dpu_kms);
'''
ed('disp/dpu1/dpu_kms.c', ANCHOR, '''	/*
	 * Stop the timing engines the bootloader left running for its splash screen: their pipes
	 * fetch through the IOMMU domain attached below, which does not map the splash buffer.
	 * One frame later nothing fetches. Resetting the CTL paths drops the splash pipe's staging,
	 * which would otherwise fetch again for the first frame of the first modeset.
	 */
	for (i = 0; i < dpu_kms->catalog->intf_count; i++)
		writel(0, dpu_kms->mmio + dpu_kms->catalog->intf[i].base);
	msleep(20);
	for (i = 0; i < dpu_kms->catalog->ctl_count; i++) {
		void __iomem *ctl_reset = dpu_kms->mmio + dpu_kms->catalog->ctl[i].base + 0x30;
		u32 val;

		writel(1, ctl_reset);
		if (readl_poll_timeout(ctl_reset, val, !(val & 1), 20, 20000))
			DPU_ERROR("ctl %d: reset of the splash path timed out\\n", i);
	}

''' + ANCHOR, 'void __iomem *ctl_reset')

for shift in ('0, 4', '4, 4'):
    ed('dsi/phy/dsi_phy_7nm.c',
       f'\t\t\tpll_7nm->phy->base + REG_DSI_7nm_PHY_CMN_CLK_CFG0,\n\t\t\t{shift}, CLK_DIVIDER_ONE_BASED, &pll_7nm->postdiv_lock);',
       f'\t\t\tpll_7nm->phy->base + REG_DSI_7nm_PHY_CMN_CLK_CFG0,\n\t\t\t{shift}, CLK_DIVIDER_ONE_BASED | CLK_DIVIDER_ALLOW_ZERO,\n\t\t\t&pll_7nm->postdiv_lock);',
       f'{shift}, CLK_DIVIDER_ONE_BASED | CLK_DIVIDER_ALLOW_ZERO')

SAVE = '''	/* TODO: Remove this when we have proper display handover support */
	msm_dsi_phy_pll_save_state(phy);
	/*
	 * Store also proper vco_current_rate, because its value will be used in
	 * dsi_7nm_pll_restore_state().
	 */
	if (!dsi_pll_7nm_vco_recalc_rate(&pll_7nm->clk_hw, VCO_REF_CLK_RATE))
		pll_7nm->vco_current_rate = pll_7nm->phy->cfg->min_pll_rate;
'''
ed('dsi/phy/dsi_phy_7nm.c', SAVE, '''	/*
	 * The saved state is read from the PHY's registers, which read as 0 unless its interface
	 * clock runs: resume the PHY for it as the clock core does for the clock registration.
	 */
	ret = pm_runtime_resume_and_get(&pdev->dev);
	if (ret)
		return ret;
''' + SAVE + '''	pm_runtime_put(&pdev->dev);
''', 'pm_runtime_resume_and_get(&pdev->dev)')
ed('dsi/phy/dsi_phy_7nm.c', '#include <linux/iopoll.h>\n',
   '#include <linux/iopoll.h>\n#include <linux/pm_runtime.h>\n', '<linux/pm_runtime.h>')

ed('msm_fbdev.c', '\tfbi->screen_size = bo->size;\n',
   '\tfbi->flags |= FBINFO_VIRTFB;\n\tfbi->screen_size = bo->size;\n', 'FBINFO_VIRTFB')
ed('msm_mdss.c', '\tstruct icc_path *reg_bus_path;\n};\n',
   '\tstruct icc_path *reg_bus_path;\n\tbool splash_hold;\n};\n', '\tbool splash_hold;\n')
ed('msm_mdss.c', '\tpm_runtime_suspend(msm_mdss->dev);\n', '''	if (msm_mdss->splash_hold) {
		msm_mdss->splash_hold = false;
		pm_runtime_put_noidle(msm_mdss->dev);
	}
	pm_runtime_suspend(msm_mdss->dev);
''', '\tif (msm_mdss->splash_hold) {\n')
ed('msm_mdss.c', '\tplatform_set_drvdata(pdev, mdss);\n', '''	platform_set_drvdata(pdev, mdss);

	/*
	 * The bootloader's splash pipe fetches through the MDSS clocks until dpu_kms_hw_init stops it.
	 * Without a reference, the children's probes below resume and suspend the MDSS, and a suspend
	 * that gates the AXI and MDP clocks during one of the pipe's reads leaves that read unanswered:
	 * the CTL path never leaves its reset and the pipe's danger signal throttles the CPUs' DDR access.
	 * msm_mdss_splash_done() drops the reference.
	 */
	if (!is_mdp5) {
		ret = pm_runtime_resume_and_get(dev);
		if (ret) {
			msm_mdss_destroy(mdss);
			return ret;
		}
		mdss->splash_hold = true;
	}
''', '\t\tmdss->splash_hold = true;\n')
ed('msm_mdss.c', '\nvoid __init msm_mdss_register(void)\n', '''
/* dev: the MDSS, parent of the DPU. The splash pipe is stopped: the MDSS may suspend again. */
void msm_mdss_splash_done(struct device *dev)
{
	struct msm_mdss *mdss;

	if (dev->driver != &mdss_platform_driver.driver)
		return;
	mdss = dev_get_drvdata(dev);
	if (!mdss || !mdss->splash_hold)
		return;
	mdss->splash_hold = false;
	pm_runtime_put(dev);
}

void __init msm_mdss_register(void)
''', 'void msm_mdss_splash_done(struct device *dev)\n{')
ed('msm_drv.h', '#ifdef CONFIG_DRM_MSM_MDSS\nvoid msm_mdss_register(void);\nvoid msm_mdss_unregister(void);\n#else\n'
   'static inline void msm_mdss_register(void) {}\nstatic inline void msm_mdss_unregister(void) {}\n#endif\n',
   '#ifdef CONFIG_DRM_MSM_MDSS\nvoid msm_mdss_register(void);\nvoid msm_mdss_unregister(void);\n'
   'void msm_mdss_splash_done(struct device *dev);\n#else\n'
   'static inline void msm_mdss_register(void) {}\nstatic inline void msm_mdss_unregister(void) {}\n'
   'static inline void msm_mdss_splash_done(struct device *dev) {}\n#endif\n', 'void msm_mdss_splash_done(struct device *dev);')
ed('disp/dpu1/dpu_kms.c', '\tdpu_kms->mdss = qcom_ubwc_config_get_data();\n',
   '\t/* the splash pipe is stopped above: the MDSS may suspend again */\n'
   '\tmsm_mdss_splash_done(dpu_kms->pdev->dev.parent);\n\n\tdpu_kms->mdss = qcom_ubwc_config_get_data();\n',
   'msm_mdss_splash_done(dpu_kms->pdev->dev.parent);')
print('msm: splash handover, PHY dividers and probe state, MDSS held until the handover, fbdev flag patched')
