#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# mkvb.sh "<extra cmdline>" -> out/vendor_boot_x.img
# e.g. mkvb.sh "cpuidle.default_off=1": WFI only, every deeper idle state starts disabled
T=$(cd "$(dirname "$0")" && pwd)
CL="console=tty0 clk_ignore_unused pd_ignore_unused regulator_ignore_unused ignore_loglevel watchdog.stop_on_reboot=0 $1 rdinit=/tf2init"
docker run --rm -v "$T":/tf2 tf2-build mkbootimg --header_version 4 --pagesize 4096 --base 0x0 --kernel_offset 0x8000 --ramdisk_offset 0x01000000 \
  --tags_offset 0x100 --dtb_offset 0x01f00000 --dtb /tf2/out/${DTB:-sm6225-toss-front2.dtb} --vendor_ramdisk /tf2/out/vendor_ramdisk.gz \
  --vendor_cmdline "$CL" --vendor_boot /tf2/out/vendor_boot_x.img && echo "vb: $CL"
