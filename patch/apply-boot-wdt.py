# SPDX-License-Identifier: GPL-2.0-only
"""tf2wdt=<seconds>: the APSS watchdog from the first early parameters on (init/tf2wdt.c), and the 6.1
fork's DTS fixes.

  python3 apply-boot-wdt.py [tree]     tree: the kernel source, default /src/linux-sm6225 (6.1 fork)

Works on the 6.1 fork and on the mainline LTS tree (lts/kernel.env). The sm6225.dtsi fixes apply only
to the fork, which has that file. Running it again changes nothing. A tree with init/tf2mark.c draws
boot markers on the panel, which no script takes out: it is refused and has to be unpacked anew.
"""
import os
import sys
R = (sys.argv[1].rstrip('/') + '/') if len(sys.argv) > 1 else '/src/linux-sm6225/'
if os.path.exists(R + 'init/tf2mark.c'):
    sys.exit(f'{R} still draws the boot markers of init/tf2mark.c: delete the tree and unpack it again'
             ' (LTS: rm -rf it in the volume, then ./build-lts.sh)')
def ed(p,old,new,cnt=1):
    s=open(R+p).read()
    if new in s: return
    assert old in s,(p,old); s=s.replace(old,new,cnt); open(R+p,'w').write(s)
open(R+'init/tf2wdt.c','w').write(r'''// APSS watchdog for the boot before init: tf2wdt=<seconds>
#include <linux/init.h>
#include <linux/io.h>
#include <linux/kstrtox.h>
#include <linux/printk.h>
#include <linux/types.h>
/*
 * tf2wdt=<seconds>: start the APSS watchdog (board DTS watchdog@f017000, qcom,kpss-wdt layout) while
 * the early parameters are parsed, so a boot that hangs before init has decided the rootfs (switch_root
 * or rescue) resets the SoC instead of waiting for a power cycle; with the A/B trial marking, repeated
 * resets fall back to slot b. The bite counter is 20 bits of the 32 kHz sleep clock, so at most 31 s.
 *
 * Hangs covered: the counter advances at the full rate only while a CPU is out of WFI (about 1/94 of
 * it with every CPU in WFI). A hang that keeps a CPU busy (spinning on a lock or a register, an
 * interrupt storm, a panic's delay loop) is reset after <seconds>; a hang with every CPU idle (a wait
 * that never completes, nothing else runnable) only after roughly 94 times as long. Hangs before this
 * parameter is parsed (head.S, early setup_arch) are not covered.
 *
 * Hand-over: qcom-wdt finds the watchdog running at probe and restarts it with its own timeout (30 s);
 * with watchdog.handle_boot_enabled=0 the kernel does not pet it, so the cover lasts into userspace.
 * Just before switch_root or the rescue, init stops it through the driver (tf2-wdt-release: open
 * /dev/watchdog, magic close), so the rescue shell, which pets nothing, and systemd, which leaves the
 * watchdog alone until RebootWatchdogSec arms it for a reboot, run without it. Without the driver,
 * tf2-wdt-release clears the enable register directly.
 */
#define TF2_WDT 0x0f017000UL
#define TF2_WDT_HZ 32768U
#define TF2_WDT_MAX 31U
static int __init tf2_wdt_setup(char *s)
{
	void __iomem *w;
	unsigned int sec;
	if (kstrtouint(s, 0, &sec) || !sec)
		return -EINVAL;
	if (sec > TF2_WDT_MAX)
		sec = TF2_WDT_MAX;
	w = early_ioremap(TF2_WDT, 0x1000);
	if (!w)
		return -ENOMEM;
	writel(0, w + 0x8);                  /* WDT_EN off while the times change */
	writel(sec * TF2_WDT_HZ, w + 0x10);  /* WDT_BARK_TIME */
	writel(sec * TF2_WDT_HZ, w + 0x14);  /* WDT_BITE_TIME */
	writel(1, w + 0x4);                  /* WDT_RST: counter to 0 */
	writel(1, w + 0x8);                  /* WDT_EN */
	early_iounmap(w, 0x1000);
	pr_info("tf2: APSS watchdog armed, bite after %u s\n", sec);
	return 0;
}
early_param("tf2wdt", tf2_wdt_setup);
''')
ed('init/Makefile','obj-y                          := main.o','obj-y                          := main.o tf2wdt.o')
print("patched")
# 6.1 fork only: its sm6225.dtsi (the LTS board sits on upstream sm6115.dtsi)
if os.path.exists(R + 'arch/arm64/boot/dts/qcom/sm6225.dtsi'):
    # khaje GCC is a bengal (sm6115) derivative, not sm6125
    ed('arch/arm64/boot/dts/qcom/sm6225.dtsi','#include <dt-bindings/clock/qcom,gcc-sm6125.h>','#include <dt-bindings/clock/qcom,gcc-sm6115.h>')
    ed('arch/arm64/boot/dts/qcom/sm6225.dtsi','compatible = "qcom,gcc-sm6125";','compatible = "qcom,gcc-sm6115";')
    ed('arch/arm64/boot/dts/qcom/sm6225.dtsi','power-domains = <&gcc USB30_PRIM_GDSC>;','power-domains = <&gcc GCC_USB30_PRIM_GDSC>;')
    print("gcc -> sm6115")
    # dwc3 glue must sit at the qscratch block, not share the core's unit address
    ed('arch/arm64/boot/dts/qcom/sm6225.dtsi','usb3: usb@4e00000 {\n\t\t\tcompatible = "qcom,sm6125-dwc3", "qcom,dwc3";\n\t\t\treg = <0x4e00000 0x100000>;',
       'usb3: usb@4ef8800 {\n\t\t\tcompatible = "qcom,sm6125-dwc3", "qcom,dwc3";\n\t\t\treg = <0x04ef8800 0x400>;')
    ed('arch/arm64/boot/dts/qcom/sm6225.dtsi','reg = <0x4e00000 0xe000>;','reg = <0x04e00000 0xcd00>;')
    print("usb glue fixed")
