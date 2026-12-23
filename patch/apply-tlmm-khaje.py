# SPDX-License-Identifier: GPL-2.0-only
"""pinctrl-sm6115: khaje's eGPIO bits, so that a requested gpio98-112 is driven by the TLMM.

  python3 apply-tlmm-khaje.py <tree>     tree: the kernel source (lts/fetch-kernel.sh passes it)

The pads of gpio98-112 can belong to the SoC's low-power island instead of the TLMM (eGPIO). Bit 11 of the
control register reads 1 on these pins (eGPIO present) and bit 12 gives the pad to the TLMM; with bit 12
clear the TLMM registers take every write and read it back, and the pad does not follow. The stock
pinctrl-khaje has the two bits in its pin groups and pinctrl-msm sets bit 12 when it muxes a pin;
pinctrl-sm6115 knows neither. gpio107, the speaker amplifier's enable, comes out of ABL with bit 12 clear.

egpio_func turns the handling on in pinctrl-msm. The pin groups have functions 0-9 and none of them hands
a pad back, so it is the first index past them. Running it again changes nothing.
"""
from tf2patch import edit, tree

F = tree('apply-tlmm-khaje.py') + 'drivers/pinctrl/qcom/pinctrl-sm6115.c'

edit(F, '''		.mux_bit = 2,			\\
		.pull_bit = 0,			\\
		.drv_bit = 6,			\\
		.oe_bit = 9,			\\
''', '''		.mux_bit = 2,			\\
		.pull_bit = 0,			\\
		.drv_bit = 6,			\\
		.egpio_enable = 12,		\\
		.egpio_present = 11,		\\
		.oe_bit = 9,			\\
''', '.egpio_present = 11,')
edit(F, '''	.nwakeirq_map = ARRAY_SIZE(sm6115_mpm_map),
};
''', '''	.nwakeirq_map = ARRAY_SIZE(sm6115_mpm_map),
	.egpio_func = 10,	/* past the groups' functions 0-9: a muxed pad is always the TLMM's */
};
''', '.egpio_func = 10,')
print('pinctrl-sm6115: eGPIO pads (gpio98-112) go to the TLMM when they are muxed')
