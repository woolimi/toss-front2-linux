# SPDX-License-Identifier: GPL-2.0-only
"""Adreno 610 on khaje: its speed bins, and the GPU start at the first userspace open.

  python3 apply-adreno-khaje.py <tree>     tree: the kernel source (lts/fetch-kernel.sh passes it)

a6xx_catalog.c: the A610 entry maps the speed-bin fuse to an opp-supported-hw bit with bengal's values
(0, 206, 200, 157, 127). Khaje's stock GPU table (qcom,gpu-pwrlevel-bins) has the fuses 0, 235, 216,
157 and 127; 235 and 216 get bits 5 and 6. The device reads 235 (qfprom 0x6006, bits 5-12). 157 and 127
keep bengal's bits 3 and 4; the board DTS gives each bit its stock frequencies.

msm_kms.c, msm_drv.c: msm loads the GPU firmware and starts the GPU on the first open of the DRM device,
so the firmware can live on the root filesystem. The in-kernel fbdev client opens the device too, when
msm probes, from the initramfs: the firmware is not there yet, so every boot logged three failed
firmware loads before the first userspace open loaded it. The fbdev client submits no GPU work; its
open, made by the task that sets the client up, no longer starts the GPU. An open from userspace while
that runs (the device is registered first) still does.

Running it again changes nothing.
"""
from tf2patch import edit, tree

R = tree('apply-adreno-khaje.py') + 'drivers/gpu/drm/msm/'

BINS = '''			{ 206, 1 },
			{ 200, 2 },
			{ 157, 3 },
			{ 127, 4 },
'''
edit(R + 'adreno/a6xx_catalog.c', BINS,
     BINS + '''			/* khaje (SM6225) fuses, stock qcom,gpu-pwrlevel-bins */
			{ 235, 5 },
			{ 216, 6 },
''', '{ 235, 5 },')

edit(R + 'msm_drv.h', '''	/* gpu is only set on open(), but we need this info earlier */
	bool is_a2xx;
''', '''	/* gpu is only set on open(), but we need this info earlier */
	bool is_a2xx;
	/* the task setting up the in-kernel fbdev client: its open does not start the GPU */
	struct task_struct *kms_client_task;
''', 'kms_client_')

edit(R + 'msm_kms.c', '''	drm_kms_helper_poll_init(ddev);
	drm_client_setup(ddev, NULL);
''', '''	drm_kms_helper_poll_init(ddev);
	priv->kms_client_task = current;
	drm_client_setup(ddev, NULL);
	priv->kms_client_task = NULL;
''', 'priv->kms_client_')

edit(R + 'msm_drv.c', '''	/* For now, load gpu on open.. to avoid the requirement of having
	 * firmware in the initrd.
	 */
	load_gpu(dev);
''', '''	/* For now, load gpu on open.. to avoid the requirement of having
	 * firmware in the initrd.
	 */
	if (((struct msm_drm_private *)dev->dev_private)->kms_client_task != current)
		load_gpu(dev);
''', 'kms_client_')
print('adreno: khaje speed bins added, the fbdev client no longer starts the GPU')
