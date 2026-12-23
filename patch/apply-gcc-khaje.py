# SPDX-License-Identifier: GPL-2.0-only
"""gcc-sm6115: khaje's PLL types and the camera MCLK and OPE tables, under the compatible "qcom,khaje-gcc".

  python3 apply-gcc-khaje.py <tree>     tree: the kernel source (lts/fetch-kernel.sh passes it)

Khaje (SM6225) has SM6115's global clock controller with other PLLs: GPLL0, GPLL3 to GPLL8, GPLL10 and
GPLL11 are Lucid PLLs and GPLL9 is a Zonda PLL, where SM6115 has default and Brammo alpha PLLs. The probe
configures GPLL8 to GPLL11 with SM6115's register layout, which writes a Zonda or Lucid PLL's registers
at the wrong offsets: GPLL9 then never locks ("gpll9 failed to enable!"), so the camera MCLK, which runs
from it, cannot start. With "qcom,khaje-gcc" the probe gives these four PLLs and their outputs the Lucid
and Zonda register maps and ops and configures them with the stock kernel's values, and the camera MCLKs
take the stock table: 24 MHz is GPLL9 at 1440 MHz, divided by four on its main output and by 15 in the
MCLK source. The OPE clock (the camera's offline ISP) takes the stock table too: all its rates come from
GPLL8, where SM6115's highest one would set GPLL9 and with it the running sensors' MCLK. Configurations, flags and tables are the stock kernel's (gcc-khaje.c, compatible
"qcom,khaje-gcc").

GPLL0, GPLL3, GPLL4, GPLL6 and GPLL7 run as the boot firmware sets them up. With SM6115's register map
they read back wrong rates (GPLL0 595.2 MHz instead of 600 MHz), and SM6115's ops may set their rate: the
CSIPHY's 240 MHz, GPLL0 / 2.5, asks GPLL0 for 600 MHz, and the rate write at SM6115's offsets stops GPLL0
and the whole SoC with it (the device resets as the camera starts). They get the Lucid register map and
the fixed Lucid ops, which read the rate and vote for the PLL but never set it, and the outputs that
clocks run from the Lucid register map (GPLL0's main output, which no clock uses, has no Lucid
counterpart and stays as it is).

The UFS ICE clock does not stop when software turns it off while the UFS host runs ("status stuck at
'on'"), so it is left out of the clocks turned off as unused at the end of the boot. Running it again
changes nothing.
"""
from tf2patch import edit, tree

F = tree('apply-gcc-khaje.py') + 'drivers/clk/qcom/gcc-sm6115.c'

KHAJE = '''/*
 * SM6225 (khaje): GPLL0, GPLL3 to GPLL8, GPLL10 and GPLL11 are Lucid PLLs and GPLL9 is a Zonda PLL with a
 * divide-by-four main output. The boot firmware sets up GPLL0, GPLL3, GPLL4, GPLL6 and GPLL7, which keep
 * their rates; the kernel configures the others. The configurations and the MCLK and OPE tables are the
 * stock kernel's (gcc-khaje.c).
 */
static const struct pll_vco khaje_lucid_vco[] = {
	{ 249600000, 2000000000, 0 },
};

static const struct pll_vco khaje_zonda_vco[] = {
	{ 595200000, 3600000000, 0 },
};

/* 400 MHz, 200 MHz on the main output */
static const struct alpha_pll_config khaje_gpll8_config = {
	.l = 0x14,
	.alpha = 0xd555,
	.config_ctl_val = 0x20485699,
	.config_ctl_hi_val = 0x00002261,
	.config_ctl_hi1_val = 0x329a299c,
	.user_ctl_val = 0x00000101,
	.user_ctl_hi_val = 0x00000805,
};

/* 1440 MHz, 360 MHz on the main output */
static const struct alpha_pll_config khaje_gpll9_config = {
	.l = 0x4b,
	.config_ctl_val = 0x08200800,
	.config_ctl_hi_val = 0x05022011,
	.config_ctl_hi1_val = 0x08000000,
	.user_ctl_val = 0x00000301,
};

/* 1152 MHz */
static const struct alpha_pll_config khaje_gpll10_config = {
	.l = 0x3c,
	.config_ctl_val = 0x20485699,
	.config_ctl_hi_val = 0x00002261,
	.config_ctl_hi1_val = 0x329a299c,
	.user_ctl_val = 0x00000001,
	.user_ctl_hi_val = 0x00000805,
};

/* 600 MHz */
static const struct alpha_pll_config khaje_gpll11_config = {
	.l = 0x1f,
	.alpha = 0x4000,
	.config_ctl_val = 0x20485699,
	.config_ctl_hi_val = 0x00002261,
	.config_ctl_hi1_val = 0x329a299c,
	.user_ctl_val = 0x00000001,
	.user_ctl_hi_val = 0x00000805,
};

static const struct clk_div_table khaje_post_div_table_gpll9_out_main[] = {
	{ 0x3, 4 },
	{ }
};

static const struct freq_tbl khaje_ftbl_gcc_camss_mclk_clk_src[] = {
	F(19200000, P_BI_TCXO, 1, 0, 0),
	F(24000000, P_GPLL9_OUT_MAIN, 1, 1, 15),
	F(65454545, P_GPLL9_OUT_EARLY, 11, 1, 2),
	{ }
};

/* GPLL8's main output is half its rate; SM6115's 576 MHz runs from GPLL9, which feeds the MCLKs here */
static const struct freq_tbl khaje_ftbl_gcc_camss_ope_clk_src[] = {
	F(19200000, P_BI_TCXO, 1, 0, 0),
	F(200000000, P_GPLL8_OUT_MAIN, 1, 0, 0),
	F(266600000, P_GPLL8_OUT_MAIN, 1, 0, 0),
	F(480000000, P_GPLL8_OUT_MAIN, 1, 0, 0),
	F(580000000, P_GPLL8_OUT_MAIN, 1, 0, 0),
	{ }
};

/* the stock kernel sets it on its Lucid PLLs (SUPPORTS_FSM_LEGACY_MODE) */
#define KHAJE_PLL_FSM_LEGACY_MODE	BIT(24)

static struct clk_alpha_pll *khaje_fixed[] = { &gpll0, &gpll3, &gpll4, &gpll6, &gpll7 };
static struct clk_alpha_pll *khaje_lucid[] = { &gpll8, &gpll10, &gpll11 };
static struct clk_init_data khaje_fixed_init[ARRAY_SIZE(khaje_fixed)];
static struct clk_init_data khaje_lucid_init[ARRAY_SIZE(khaje_lucid)][2];
static struct clk_init_data khaje_gpll9_init[2];

static void khaje_pll_set_ops(struct clk_regmap *clkr, struct clk_init_data *init,
			      const struct clk_ops *ops)
{
	*init = *clkr->hw.init;
	init->ops = ops;
	clkr->hw.init = init;
}

static void gcc_khaje_configure_plls(struct regmap *regmap)
{
	struct clk_alpha_pll **fixed = khaje_fixed, **lucid = khaje_lucid;
	struct clk_alpha_pll_postdiv *fixed_out[] = {
		&gpll0_out_aux2, &gpll4_out_main, &gpll6_out_main, &gpll7_out_main,
	};
	struct clk_alpha_pll_postdiv *lucid_out[] = { &gpll8_out_main, &gpll10_out_main, &gpll11_out_main };
	const struct alpha_pll_config *lucid_config[] = {
		&khaje_gpll8_config, &khaje_gpll10_config, &khaje_gpll11_config,
	};
	struct clk_rcg2 *mclk[] = {
		&gcc_camss_mclk0_clk_src, &gcc_camss_mclk1_clk_src,
		&gcc_camss_mclk2_clk_src, &gcc_camss_mclk3_clk_src,
	};
	int i;

	for (i = 0; i < ARRAY_SIZE(khaje_fixed); i++) {
		fixed[i]->vco_table = khaje_lucid_vco;
		fixed[i]->num_vco = ARRAY_SIZE(khaje_lucid_vco);
		fixed[i]->regs = clk_alpha_pll_regs[CLK_ALPHA_PLL_TYPE_LUCID];
		khaje_pll_set_ops(&fixed[i]->clkr, &khaje_fixed_init[i], &clk_alpha_pll_fixed_lucid_ops);
	}
	for (i = 0; i < ARRAY_SIZE(fixed_out); i++)
		fixed_out[i]->regs = clk_alpha_pll_regs[CLK_ALPHA_PLL_TYPE_LUCID];

	for (i = 0; i < ARRAY_SIZE(khaje_lucid); i++) {
		lucid[i]->vco_table = khaje_lucid_vco;
		lucid[i]->num_vco = ARRAY_SIZE(khaje_lucid_vco);
		lucid[i]->regs = clk_alpha_pll_regs[CLK_ALPHA_PLL_TYPE_LUCID];
		khaje_pll_set_ops(&lucid[i]->clkr, &khaje_lucid_init[i][0], &clk_alpha_pll_lucid_ops);
		lucid_out[i]->regs = clk_alpha_pll_regs[CLK_ALPHA_PLL_TYPE_LUCID];
		khaje_pll_set_ops(&lucid_out[i]->clkr, &khaje_lucid_init[i][1],
				  &clk_alpha_pll_postdiv_lucid_ops);
		clk_lucid_pll_configure(lucid[i], regmap, lucid_config[i]);
		regmap_update_bits(regmap, lucid[i]->offset, KHAJE_PLL_FSM_LEGACY_MODE,
				   KHAJE_PLL_FSM_LEGACY_MODE);
	}

	gpll9.vco_table = khaje_zonda_vco;
	gpll9.num_vco = ARRAY_SIZE(khaje_zonda_vco);
	gpll9.regs = clk_alpha_pll_regs[CLK_ALPHA_PLL_TYPE_ZONDA];
	khaje_pll_set_ops(&gpll9.clkr, &khaje_gpll9_init[0], &clk_alpha_pll_zonda_ops);
	gpll9_out_main.regs = clk_alpha_pll_regs[CLK_ALPHA_PLL_TYPE_ZONDA];
	gpll9_out_main.post_div_table = khaje_post_div_table_gpll9_out_main;
	gpll9_out_main.num_post_div = ARRAY_SIZE(khaje_post_div_table_gpll9_out_main);
	khaje_pll_set_ops(&gpll9_out_main.clkr, &khaje_gpll9_init[1], &clk_alpha_pll_postdiv_zonda_ops);
	clk_zonda_pll_configure(&gpll9, regmap, &khaje_gpll9_config);

	for (i = 0; i < ARRAY_SIZE(mclk); i++)
		mclk[i]->freq_tbl = khaje_ftbl_gcc_camss_mclk_clk_src;
	gcc_camss_ope_clk_src.freq_tbl = khaje_ftbl_gcc_camss_ope_clk_src;
}

static int gcc_sm6115_probe(struct platform_device *pdev)
'''

edit(F, '''				&gcc_ufs_phy_ice_core_clk_src.clkr.hw,
			},
			.num_parents = 1,
			.flags = CLK_SET_RATE_PARENT,
''', '''				&gcc_ufs_phy_ice_core_clk_src.clkr.hw,
			},
			.num_parents = 1,
			.flags = CLK_SET_RATE_PARENT | CLK_IGNORE_UNUSED,
''', '''				&gcc_ufs_phy_ice_core_clk_src.clkr.hw,
			},
			.num_parents = 1,
			.flags = CLK_SET_RATE_PARENT | CLK_IGNORE_UNUSED,
''')
edit(F, 'static int gcc_sm6115_probe(struct platform_device *pdev)\n', KHAJE, 'static void gcc_khaje_configure_plls(')
edit(F, '''	clk_alpha_pll_configure(&gpll8, regmap, &gpll8_config);
	clk_alpha_pll_configure(&gpll9, regmap, &gpll9_config);
	clk_alpha_pll_configure(&gpll10, regmap, &gpll10_config);
	clk_alpha_pll_configure(&gpll11, regmap, &gpll11_config);
''', '''	if (of_device_is_compatible(pdev->dev.of_node, "qcom,khaje-gcc")) {
		gcc_khaje_configure_plls(regmap);
	} else {
		clk_alpha_pll_configure(&gpll8, regmap, &gpll8_config);
		clk_alpha_pll_configure(&gpll9, regmap, &gpll9_config);
		clk_alpha_pll_configure(&gpll10, regmap, &gpll10_config);
		clk_alpha_pll_configure(&gpll11, regmap, &gpll11_config);
	}
''', 'gcc_khaje_configure_plls(regmap);')
edit(F, '\t{ .compatible = "qcom,gcc-sm6115" },\n',
     '\t{ .compatible = "qcom,gcc-sm6115" },\n\t{ .compatible = "qcom,khaje-gcc" },\n',
     '{ .compatible = "qcom,khaje-gcc" },')
print('gcc-sm6115: khaje PLLs, MCLK and OPE tables under qcom,khaje-gcc')
