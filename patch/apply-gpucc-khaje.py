# SPDX-License-Identifier: GPL-2.0-only
"""The khaje GPU clock controller (patch/gpucc-khaje.c) in the mainline LTS tree.

  python3 apply-gpucc-khaje.py <tree>     tree: the kernel source (lts/fetch-kernel.sh passes it)

Copies the driver to drivers/clk/qcom/ and adds SM_GPUCC_KHAJE to the Kconfig and Makefile there, next
to SM_GPUCC_6115. Khaje's GPU PLL is a Zonda PLL with a divide-by-two output and runs up to 2229.6 MHz,
which SM6115's driver cannot program (patch/gpucc-khaje.c). Running it again changes nothing; an edited
driver source is copied again.

clk-alpha-pll.c: the Zonda PLL takes an alpha with the MSB set as negative, so such a rate needs L one
above the quotient rate / parent rate; 6.18's zonda_pll_adjust_l_val adds its rounding to the rate itself,
and the L register gets the rate's low bits. Three of the GPU's six rates
need it (PLL 1200, 1570 and 2050 MHz for 600, 785 and 1025 MHz): 785 MHz ran at 660.2 MHz, and 600 MHz
did not lock, which faulted the GPU. The Zonda ops read the rate back with the Trion function, which
takes the alpha as positive and reports such a rate one parent step too high (609.6 MHz for 600 MHz);
clk_zonda_pll_recalc_rate takes the MSB alpha as negative, as the stock kernel does.
"""
import os
import shutil

from tf2patch import edit, tree

R = tree('apply-gpucc-khaje.py')
SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'gpucc-khaje.c')
D = 'drivers/clk/qcom/'

KCONFIG = '''config SM_GPUCC_KHAJE
	tristate "SM6225 (khaje) Graphics Clock Controller"
	select SM_GCC_6115
	depends on ARM64 || COMPILE_TEST
	help
	  Support for the graphics clock controller on SM6225 (khaje)
	  devices, which run the Adreno 610 v2 from a Zonda PLL.

'''
MAKEFILE = 'obj-$(CONFIG_SM_GPUCC_KHAJE) += gpucc-khaje.o\n'
K_ANCHOR = 'config SM_GPUCC_6125\n'
M_ANCHOR = 'obj-$(CONFIG_SM_GPUCC_6125) += gpucc-sm6125.o\n'

edit(R + D + 'Kconfig', K_ANCHOR, KCONFIG + K_ANCHOR, 'config SM_GPUCC_KHAJE\n')
edit(R + D + 'Makefile', M_ANCHOR, MAKEFILE + M_ANCHOR, 'CONFIG_SM_GPUCC_KHAJE')
edit(R + D + 'clk-alpha-pll.c', '''	u64 remainder, quotient;

	quotient = rate;
	remainder = do_div(quotient, prate);

	*l = rate + (u32)(remainder * 2 >= prate);
''', '''	u64 quotient = rate;

	/* the alpha is negative (MSB set, rounded up from the remainder): L is one above rate / prate */
	do_div(quotient, prate);
	*l = quotient + 1;
''', '*l = quotient +')
ZONDA_OPS = '''const struct clk_ops clk_alpha_pll_zonda_ops = {
	.enable = clk_zonda_pll_enable,
	.disable = clk_zonda_pll_disable,
	.is_enabled = clk_trion_pll_is_enabled,
	.recalc_rate = clk_trion_pll_recalc_rate,
'''
ZONDA_RECALC = '''static unsigned long
clk_zonda_pll_recalc_rate(struct clk_hw *hw, unsigned long parent_rate)
{
	struct clk_alpha_pll *pll = to_clk_alpha_pll(hw);
	u32 l, frac, alpha_width = pll_alpha_width(pll);

	if (regmap_read(pll->clkr.regmap, PLL_L_VAL(pll), &l))
		return 0;

	if (regmap_read(pll->clkr.regmap, PLL_ALPHA_VAL(pll), &frac))
		return 0;

	/* an alpha with the MSB set is negative, and L is one above the quotient (zonda_pll_adjust_l_val) */
	if (frac & PLL_ALPHA_MSB)
		l--;

	return alpha_pll_calc_rate(parent_rate, l, frac, alpha_width);
}

'''
edit(R + D + 'clk-alpha-pll.c', ZONDA_OPS,
     ZONDA_RECALC + ZONDA_OPS.replace('clk_trion_pll_recalc_rate', 'clk_zonda_pll_recalc_rate'),
     'clk_zonda_pll_recalc_rate(struct clk_hw *hw')
dst = R + D + 'gpucc-khaje.c'
if not os.path.exists(dst) or open(dst, 'rb').read() != open(SRC, 'rb').read():
    shutil.copyfile(SRC, dst)    # only when it differs: an unchanged copy keeps make from rebuilding it
print('gpucc-khaje added, Zonda L value fixed')
