# SPDX-License-Identifier: GPL-2.0-only
"""PM6125 in leds-qcom-lpg (qcom,pm6125-lpg): the PWM that drives the panel backlight.

  python3 apply-lpg-pm6125.py <tree>     tree: the kernel source (lts/fetch-kernel.sh passes it)

The layout comes from the stock DT: one LPG channel (qcom,num-lpg-channels = <1>) at 0xb300 of the
second PMIC SID (pm6125@1, qcom,pwms@b300, compatible qcom,pwm-lpg), with no LUT and no TRILED block
listed. The driver reads the channel subtype (PWM, hi-res PWM or LPG) from the hardware, so the entry
needs nothing else, like the single-channel pm8916-pwm entry. Running it again changes nothing.
"""
from tf2patch import edit, tree

F = tree('apply-lpg-pm6125.py') + 'drivers/leds/rgb/leds-qcom-lpg.c'

DATA = '''static const struct lpg_data pm6125_lpg_data = {
	.num_channels = 1,
	.channels = (const struct lpg_channel_data[]) {
		{ .base = 0xb300 },
	},
};

'''
ENTRY = '\t{ .compatible = "qcom,pm6125-lpg", .data = &pm6125_lpg_data },\n'


edit(F, 'static const struct lpg_data pm8916_pwm_data = {\n',
     DATA + 'static const struct lpg_data pm8916_pwm_data = {\n', 'pm6125_lpg_data = {')
edit(F, '\t{ .compatible = "qcom,pm660l-lpg", .data = &pm660l_lpg_data },\n',
     ENTRY + '\t{ .compatible = "qcom,pm660l-lpg", .data = &pm660l_lpg_data },\n', '"qcom,pm6125-lpg"')
print('leds-qcom-lpg: pm6125 added')
