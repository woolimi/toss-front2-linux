# SPDX-License-Identifier: GPL-2.0-only
"""qcom_pd_mapper: khaje's root compatible gets SM6115's protection domains.

  python3 apply-pd-mapper-khaje.py <tree>     tree: the kernel source (lts/fetch-kernel.sh passes it)

The in-kernel PD mapper serves the modem's domain list (msm/modem/wlan_pd, whose ath10k needs it) by the
root node's compatible, and ABL's stock overlay replaces ours with "qcom,khaje-idp", "qcom,khaje",
"qcom,idp", none of which is in the table ("PDM: no support for the platform"). The stock modem's
service registry files (modemr.jsn, modemuw.jsn) list the same domains and instance id 180 as
sm6115_domains, so "qcom,khaje" maps to it. Running it again changes nothing.
"""
from tf2patch import edit, tree

F = tree('apply-pd-mapper-khaje.py') + 'drivers/soc/qcom/qcom_pd_mapper.c'
ANCHOR = '\t{ .compatible = "qcom,sm4250", .data = sm6115_domains, },\n'
ENTRY = '\t{ .compatible = "qcom,khaje", .data = sm6115_domains, },\n'

edit(F, ANCHOR, ENTRY + ANCHOR, '"qcom,khaje"')
print('qcom_pd_mapper: qcom,khaje added')
