# SPDX-License-Identifier: GPL-2.0-only
"""ubwc_config: khaje's root compatible gets SM6115's UBWC data.

  python3 apply-ubwc-khaje.py <tree>     tree: the kernel source (lts/fetch-kernel.sh passes it)

The msm display driver looks up the UBWC configuration by the root node's compatible, and ABL's stock
overlay replaces ours with "qcom,khaje-idp", "qcom,khaje", "qcom,idp", none of which is in the table
("Couldn't find UBWC config data for this platform!", msm-mdss probe -EINVAL). The stock display node
has bengal's values (qcom,sde-ubwc-version 1.0, qcom,sde-ubwc-swizzle 7, qcom,sde-highest-bank-bit 1,
which is bank bit 14), the same as sm6115_data, so "qcom,khaje" maps to it. Running it again changes
nothing.
"""
from tf2patch import edit, tree

F = tree('apply-ubwc-khaje.py') + 'drivers/soc/qcom/ubwc_config.c'
ANCHOR = '\t{ .compatible = "qcom,sm4250", .data = &sm6115_data, },\n'
ENTRY = '\t{ .compatible = "qcom,khaje", .data = &sm6115_data, },\n'

edit(F, ANCHOR, ENTRY + ANCHOR, '"qcom,khaje"')
print('ubwc_config: qcom,khaje added')
