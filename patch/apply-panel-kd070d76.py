# SPDX-License-Identifier: GPL-2.0-only
"""The Toss Front 2 panel driver (patch/panel-kd070d76.c) in the mainline LTS tree.

  python3 apply-panel-kd070d76.py <tree>     tree: the kernel source (lts/fetch-kernel.sh passes it)

Copies the driver to drivers/gpu/drm/panel/ and adds DRM_PANEL_KD070D76 to the panel Kconfig and
Makefile, next to the Khadas TS050 entries. No upstream driver fits the panel (lts/README.md). Running
it again changes nothing; an edited driver source is copied again.
"""
import os
import shutil

from tf2patch import edit, tree

R = tree('apply-panel-kd070d76.py')
SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'panel-kd070d76.c')
D = 'drivers/gpu/drm/panel/'

KCONFIG = '''config DRM_PANEL_KD070D76
	tristate "KD070D76 panel of the Toss Front 2"
	depends on OF
	depends on DRM_MIPI_DSI
	depends on BACKLIGHT_CLASS_DEVICE
	help
	  Say Y here to enable the 7" 800x1280 MIPI DSI video mode panel of
	  the Toss Front 2.

'''
MAKEFILE = 'obj-$(CONFIG_DRM_PANEL_KD070D76) += panel-kd070d76.o\n'
K_ANCHOR = 'config DRM_PANEL_KHADAS_TS050\n'
M_ANCHOR = 'obj-$(CONFIG_DRM_PANEL_KHADAS_TS050) += panel-khadas-ts050.o\n'

edit(R + D + 'Kconfig', K_ANCHOR, KCONFIG + K_ANCHOR, 'config DRM_PANEL_KD070D76\n')
edit(R + D + 'Makefile', M_ANCHOR, MAKEFILE + M_ANCHOR, 'CONFIG_DRM_PANEL_KD070D76')
dst = R + D + 'panel-kd070d76.c'
if not os.path.exists(dst) or open(dst, 'rb').read() != open(SRC, 'rb').read():
    shutil.copyfile(SRC, dst)    # only when it differs: an unchanged copy keeps make from rebuilding it
print('panel-kd070d76 added')
