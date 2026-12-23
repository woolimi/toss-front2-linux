# SPDX-License-Identifier: GPL-2.0-only
"""dispcc-sm6375: the sleep and XO branches check their own CBCR (khaje's display clock controller).

  python3 apply-dispcc-sm6375.py <tree>     tree: the kernel source (lts/fetch-kernel.sh passes it)

disp_cc_sleep_clk (0x5004) and disp_cc_xo_clk (0x5008) have BRANCH_HALT but no halt_reg, so enabling
them polls register 0, the PLL0 mode register. With the PLL locked, as ABL leaves it for the splash
screen, its bit 31 (lock detect) reads as CLK_OFF and the probe fails with "disp_cc_sleep_clk status
stuck at 'off'" (-EBUSY). Each branch gets its own CBCR as halt_reg. Running it again changes nothing.
"""
from tf2patch import edit, tree

F = tree('apply-dispcc-sm6375.py') + 'drivers/clk/qcom/dispcc-sm6375.c'


for name, reg in (('sleep', '0x5004'), ('xo', '0x5008')):
    edit(F, f'static struct clk_branch disp_cc_{name}_clk = {{\n\t.halt_check = BRANCH_HALT,\n',
       f'static struct clk_branch disp_cc_{name}_clk = {{\n\t.halt_reg = {reg},\n\t.halt_check = BRANCH_HALT,\n',
         f'.halt_reg = {reg},')
print('dispcc-sm6375: sleep and xo halt registers set')
