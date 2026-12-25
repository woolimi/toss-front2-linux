#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Runs inside tf2-build: build kernel + DTB + initramfs + boot images.
#   build.sh       the 6.1 fork (volume tf2-src, /src/linux-sm6225) into /tf2/out, which flash-lan.sh sends
#   build.sh lts   the mainline LTS kernel (lts/kernel.env, volume tf2-src-next) into /tf2/out-lts;
#                  build-lts.sh prepares the volume and runs it (lts/README.md)
set -e
T=/tf2
CMDLINE_VERBOSE=ignore_loglevel   # every kernel message on the panel
case "${1:-6.1}" in
  6.1)
    K=/src/linux-sm6225; O=$T/out; DTS=$T/sm6225-toss-front2.dts; KREQ_LTS=; KOFF_LTS=; CMDLINE_LTS=; CMDLINE_LOG=$CMDLINE_VERBOSE
    CMDLINE_KEEP="clk_ignore_unused pd_ignore_unused regulator_ignore_unused" ;;
  lts)
    . $T/lts/kernel.env
    K=/src/linux-$KVER; O=$T/out-lts; DTS=$T/lts/sm6225-toss-front2.dts; KREQ_LTS=$T/lts/kconfig-required.txt; KOFF_LTS=$T/lts/kconfig-unused.txt
    # CMDLINE_LOG: the product boot keeps the panel black. loglevel=1, not 0: a panic
    # raises any level but 0 to the highest, so a panic still shows on the panel until Ubuntu sets the level to 0
    # (sysctl.d/90-tf2-console.conf);
    # the rest of the log goes to the journal. ignore_loglevel (CMDLINE_VERBOSE)
    # also tells init to write to the panel: slot b's rescue image, and the 6.1 build;
    # a panic restarts after 30 s (time to photograph the screen), so a kernel that panics on every boot
    # uses up the trial retries of boot_a and ABL falls back to slot b
    # tf2wdt=30: the APSS watchdog covers the boot until init has decided the rootfs (patch/apply-boot-wdt.py,
    # tf2-wdt-release);
    # handle_boot_enabled=0 keeps the watchdog core from petting it once qcom-wdt has probed;
    # driver_async_probe=ilitek_ts: the touch controller's probe waits 0.2 s after its reset, which would
    # otherwise hold up the display;
    # hci_uart.qca_defer=1: the Bluetooth chip binds from the rootfs, where its firmware is
    # (patch/apply-hci-qca.py, tf2-bluetooth);
    # snd_usb_audio.index: USB sound cards take card 1 and up (the first four of them). They register before
    # the onboard card, which waits for the ADSP, and would otherwise be card 0, the ALSA default;
    # ssbd=force-on: Speculative Store Bypass stays mitigated all the time. The default turns the mitigation off
    # on every entry into the kernel and on again on every exit, two firmware calls that make a system call on
    # the gold cores ten times slower (udev's scan of /sys: 2.0 s instead of 0.12 s)
    CMDLINE_LTS="panic=30 tf2wdt=30 watchdog.handle_boot_enabled=0 driver_async_probe=ilitek_ts hci_uart.qca_defer=1 snd_usb_audio.index=1,2,3,4 ssbd=force-on"
    CMDLINE_LOG="loglevel=1 vt.global_cursor_default=0"
    CMDLINE_KEEP= ;;   # the DTS names every clock, power domain and regulator in use
  *) echo "usage: build.sh [6.1|lts]" >&2; exit 2 ;;
esac
DTB=$(basename $DTS .dts).dtb
mkdir -p $O
cp $DTS $K/arch/arm64/boot/dts/qcom/
cd $K
[ -f .config ] || make -s defconfig
if [ -n "$KREQ_LTS" ]; then
  # the panel driver, the PM6125 backlight PWM, khaje's display clock, UBWC and msm fixes, its GPU
  # clock controller and Adreno changes, hci_qca's deferred binding and power-on noise filter, khaje's
  # PD mapper entry, the touch reset wait, its audio pieces, the camera's (AW95016 driver, camss sm6115 and its CSIPHY lanes,
  # gc05a2 powerdown and chip ID at probe), its offline ISP, khaje's GCC PLLs, its SLIMbus memory and Bluetooth SCO capture; lts/fetch-kernel.sh applies them; each
  # check looks for the last edit of its script in that file, and a script stops at the first edit it
  # cannot make
  cmp -s $T/patch/panel-kd070d76.c drivers/gpu/drm/panel/panel-kd070d76.c &&
    grep -q "^config DRM_PANEL_KD070D76$" drivers/gpu/drm/panel/Kconfig ||
    { echo "panel-kd070d76 missing or stale: run patch/apply-panel-kd070d76.py on this tree"; exit 1; }
  grep -q '"qcom,pm6125-lpg"' drivers/leds/rgb/leds-qcom-lpg.c ||
    { echo "pm6125 LPG patch missing: run patch/apply-lpg-pm6125.py on this tree"; exit 1; }
  grep -q "^static void ilitek_wait_ready(" drivers/input/touchscreen/ilitek_ts_i2c.c ||
    { echo "ilitek reset patch missing: run patch/apply-ilitek-reset.py on this tree"; exit 1; }
  grep -q "halt_reg = 0x5008," drivers/clk/qcom/dispcc-sm6375.c ||
    { echo "dispcc-sm6375 patch missing: run patch/apply-dispcc-sm6375.py on this tree"; exit 1; }
  grep -q '"qcom,khaje", .data = &sm6115_data' drivers/soc/qcom/ubwc_config.c ||
    { echo "ubwc_config khaje patch missing: run patch/apply-ubwc-khaje.py on this tree"; exit 1; }
  grep -q "msm_mdss_splash_done(dpu_kms->pdev->dev.parent);" drivers/gpu/drm/msm/disp/dpu1/dpu_kms.c ||
    { echo "msm display patch missing: run patch/apply-msm-display.py on this tree"; exit 1; }
  cmp -s $T/patch/gpucc-khaje.c drivers/clk/qcom/gpucc-khaje.c &&
    grep -q "^config SM_GPUCC_KHAJE$" drivers/clk/qcom/Kconfig ||
    { echo "gpucc-khaje missing or stale: run patch/apply-gpucc-khaje.py on this tree"; exit 1; }
  grep -q "recalc_rate = clk_zonda_pll_recalc_rate," drivers/clk/qcom/clk-alpha-pll.c ||
    { echo "Zonda PLL patch missing: run patch/apply-gpucc-khaje.py on this tree"; exit 1; }
  grep -q "kms_client_task != current)$" drivers/gpu/drm/msm/msm_drv.c ||
    { echo "adreno khaje patch missing: run patch/apply-adreno-khaje.py on this tree"; exit 1; }
  grep -q "set_bit(QCA_POWERING_ON, &qca->flags);" drivers/bluetooth/hci_qca.c ||
    { echo "hci_qca patch missing: run patch/apply-hci-qca.py on this tree"; exit 1; }
  grep -q "\.capabilities = QCA_CAP_HFP_HW_OFFLOAD,.*data path 1 " drivers/bluetooth/hci_qca.c ||
    { echo "hci_qca patch stale: run patch/apply-hci-qca.py on this tree"; exit 1; }
  grep -q '"qcom,khaje", .data = sm6115_domains' drivers/soc/qcom/qcom_pd_mapper.c ||
    { echo "qcom_pd_mapper khaje patch missing: run patch/apply-pd-mapper-khaje.py on this tree"; exit 1; }
  grep -q 'BUFFER_BYTES_MIN, PLAYBACK_BUFFER_BYTES_MAX);' sound/soc/qcom/qdsp6/q6apm-dai.c ||
    { echo "audio khaje patch missing: run patch/apply-audio-khaje.py on this tree"; exit 1; }
  cmp -s $T/patch/gpio-aw95016.c drivers/gpio/gpio-aw95016.c &&
    grep -q "^config GPIO_AW95016$" drivers/gpio/Kconfig ||
    { echo "gpio-aw95016 missing or stale: run patch/apply-camera-khaje.py on this tree"; exit 1; }
  grep -q '"qcom,sm6115-camss", .data = &sm6115_resources' drivers/media/platform/qcom/camss/camss.c ||
    { echo "camss sm6115 patch missing: run patch/apply-camera-khaje.py on this tree"; exit 1; }
  grep -q 'regs->lane_regs = &lane_regs_sm6115\[0\];' drivers/media/platform/qcom/camss/camss-csiphy-3ph-1-0.c ||
    { echo "camss sm6115 CSIPHY lanes missing: run patch/apply-camera-khaje.py on this tree"; exit 1; }
  grep -q 'return dev_err_probe(dev, ret, "failed to read the chip ID\\n");' drivers/media/i2c/gc05a2.c ||
    { echo "gc05a2 patch missing: run patch/apply-camera-khaje.py on this tree"; exit 1; }
  cmp -s $T/patch/ope/v4l2-isp.c drivers/media/v4l2-core/v4l2-isp.c &&
    cmp -s $T/patch/ope/split.h drivers/media/platform/qcom/camss/ope/split.h &&
    grep -q 'ret = devm_add_action_or_reset(dev, ope_disable_runtime_pm, dev);' drivers/media/platform/qcom/camss/ope/core.c &&
    grep -q "CONFIG_VIDEO_QCOM_CAMSS_OPE" drivers/media/platform/qcom/camss/Makefile ||
    { echo "camss ope missing or stale: run patch/apply-ope-khaje.py on this tree"; exit 1; }
  grep -q '{ .compatible = "qcom,khaje-gcc" },' drivers/clk/qcom/gcc-sm6115.c &&
    grep -q 'gcc_camss_ope_clk_src.freq_tbl = khaje_ftbl_gcc_camss_ope_clk_src;' drivers/clk/qcom/gcc-sm6115.c ||
    { echo "gcc khaje patch missing or stale: run patch/apply-gcc-khaje.py on this tree"; exit 1; }
  grep -q '\.egpio_func = 10,' drivers/pinctrl/qcom/pinctrl-sm6115.c ||
    { echo "tlmm khaje patch missing: run patch/apply-tlmm-khaje.py on this tree"; exit 1; }
  cmp -s $T/patch/slim-enum.c drivers/slimbus/slim-enum.c &&
    grep -q 'fifo_virt .. bdev->remote_fifo' drivers/dma/qcom/bam_dma.c &&
    grep -q '"slimbus_remote_mem"' drivers/slimbus/qcom-ngd-ctrl.c &&
    grep -q 'disable_stream = qcom_slim_ngd_disable_stream;' drivers/slimbus/qcom-ngd-ctrl.c &&
    grep -q "slim-enum.o" drivers/slimbus/Makefile ||
    { echo "slimbus khaje patch missing or stale: run patch/apply-slimbus-khaje.py on this tree"; exit 1; }
  cmp -s $T/patch/wcn3988-sco.c sound/soc/codecs/wcn3988-sco.c &&
    grep -q 'rate->min = rate->max = 8000;' sound/soc/qcom/sc8280xp.c &&
    grep -q "wcn3988-sco.o" sound/soc/codecs/Makefile ||
    { echo "bt sco patch missing or stale: run patch/apply-bt-sco-khaje.py on this tree"; exit 1; }
fi
./scripts/config -e ARCH_QCOM -e PINCTRL_SM6125 -e SM_GCC_6125 -e PINCTRL_SM6115 -e SM_GCC_6115 -e QCOM_WDT -e LEDS_GPIO -e LEDS_TRIGGER_HEARTBEAT -e FB_SIMPLE -e FRAMEBUFFER_CONSOLE -e PSTORE -e PSTORE_RAM -e PSTORE_CONSOLE -d PSTORE_COMPRESS -e GPIO_SYSFS -e EXPERT -e USB_ROLE_SWITCH -e USB_DWC3_DUAL_ROLE -e USB_XHCI_HCD -e USB_XHCI_PLATFORM -e USB_USBNET -e USB_NET_AX88179_178A -e USB_NET_CDC_NCM -e USB_NET_CDC_ETHER -e SPMI -e SPMI_MSM_PMIC_ARB -e MFD_SPMI_PMIC -e DEBUG_FS -e REGMAP_SPMI -e SCSI -e BLK_DEV_SD -e SCSI_UFSHCD -e SCSI_UFSHCD_PLATFORM -e SCSI_UFS_QCOM -e PHY_QCOM_QMP -e PHY_QCOM_QMP_UFS -e EFI_PARTITION -e PARTITION_ADVANCED -e EXT4_FS -e MFD_SYSCON -e POWER_RESET -e REBOOT_MODE -e SYSCON_REBOOT_MODE -e DEVMEM \
  -e USB_DWC3 -e USB_DWC3_QCOM -e USB_DWC3_DUAL_ROLE -e PHY_QCOM_QUSB2 -e PHY_QCOM_USB_SNPS_FEMTO_V2 -e USB_GADGET -e USB_LIBCOMPOSITE \
  -e USB_CONFIGFS -e USB_CONFIGFS_NCM -e USB_U_ETHER -e USB_F_NCM -e CONFIGFS_FS -e DEVTMPFS -e DEVTMPFS_MOUNT \
  -e BLK_DEV_INITRD -e RD_GZIP -e QCOM_SMD_RPM -e REGULATOR_QCOM_SMD_RPM -e USB_RTL8152 -e USB_NET_AX8817X -e EXTCON -e EXTCON_USB_GPIO \
  --set-str CMDLINE "" -d CMDLINE_FORCE
# what the disk rootfs (systemd, ROS 2 DDS) needs, checked against the final .config below
./scripts/config $(python3 $T/kconfig-req.py args $T/kconfig-required.txt)
# the LTS board's drivers (lts/kconfig-required.txt), checked the same way; a base option it lists again
# (one that 6.18 no longer has) is checked against its value there
[ -z "$KREQ_LTS" ] || ./scripts/config $(python3 $T/kconfig-req.py args $KREQ_LTS)
if [ -n "$KOFF_LTS" ]; then
  # what this board cannot use (--keep-case: some names have lower-case letters)
  ./scripts/config --keep-case $(python3 $T/kconfig-req.py args $KOFF_LTS)
fi
./scripts/config -d ARCH_ACTIONS -d ARCH_SUNXI -d ARCH_ALPINE -d ARCH_APPLE -d ARCH_BCM -d ARCH_BCM2835 -d ARCH_BCM_IPROC -d ARCH_BCMBCA -d ARCH_BRCMSTB -d ARCH_BERLIN -d ARCH_EXYNOS -d ARCH_K3 -d ARCH_LG1K -d ARCH_HISI -d ARCH_KEEMBAY -d ARCH_MEDIATEK -d ARCH_MESON -d ARCH_MVEBU -d ARCH_NXP -d ARCH_LAYERSCAPE -d ARCH_MXC -d ARCH_S32 -d ARCH_NPCM -d ARCH_RENESAS -d ARCH_ROCKCHIP -d ARCH_SEATTLE -d ARCH_INTEL_SOCFPGA -d ARCH_SYNQUACER -d ARCH_TEGRA -d ARCH_TESLA_FSD -d ARCH_SPRD -d ARCH_THUNDER -d ARCH_THUNDER2 -d ARCH_UNIPHIER -d ARCH_VEXPRESS -d ARCH_VISCONTI -d ARCH_XGENE -d ARCH_ZYNQMP
make -s olddefconfig
if [ -n "$KOFF_LTS" ]; then
  # nothing can load a module, so options still at m go to n (left at m, they would become y without MODULES)
  make -s mod2noconfig
  ./scripts/config -d MODULES
  make -s olddefconfig
fi
python3 $T/kconfig-req.py check $T/kconfig-required.txt $KREQ_LTS .config > $O/kconfig-check.txt || { cat $O/kconfig-check.txt; exit 1; }
tail -1 $O/kconfig-check.txt
if [ -n "$KREQ_LTS" ]; then
  python3 $T/kconfig-req.py check $KREQ_LTS .config > $O/kconfig-check-lts.txt || { cat $O/kconfig-check-lts.txt; exit 1; }
  tail -1 $O/kconfig-check-lts.txt
  python3 $T/kconfig-req.py check $KOFF_LTS .config > $O/kconfig-check-unused.txt || { cat $O/kconfig-check-unused.txt; exit 1; }
  tail -1 $O/kconfig-check-unused.txt
fi
# deep idle (the board DTS PSCI states) is on by default; cpuidle.default_off=1 on the command line
# (mkvb.sh "cpuidle.default_off=1") keeps WFI only, which needs
# patch/apply-cpuidle-default-off.py
grep -q "module_param(default_off" drivers/cpuidle/cpuidle.c ||
  { echo "cpuidle.default_off patch missing: run patch/apply-cpuidle-default-off.py on this tree"; exit 1; }
make -s -j14 Image.gz
if [ -n "$KREQ_LTS" ]; then
  # the dtc warnings of the board DTS with the kernel's W=1 checks (lts/README.md explains the ones that
  # stay); a DTC_FLAGS on the command line replaces the kernel's warning flags, so this build goes first
  rm -f arch/arm64/boot/dts/qcom/$DTB
  make -s W=1 qcom/$DTB 2> $O/dtc-warnings.txt || { cat $O/dtc-warnings.txt; exit 1; }
  echo "dtc warnings: $(grep -c "Warning" $O/dtc-warnings.txt || true) ($O/dtc-warnings.txt)"
  rm arch/arm64/boot/dts/qcom/$DTB
fi
make -s DTC_FLAGS=-@ qcom/$DTB
grep -E "^CONFIG_(USB_CONFIGFS_NCM|USB_DWC3_QCOM|FB_SIMPLE|USB_F_NCM|EXTCON_USB_GPIO)=" .config
# build stamp: shown in the init banner as /etc/build-stamp; copied to $O only once the images exist,
# flash-lan.sh compares it with the running build after the reboot
date -u +%Y%m%dT%H%M%SZ > /tmp/build-stamp
# fixed NCM MACs for the rescue gadget (init), from the same rootfs/config.sh the image uses
( . $T/rootfs/config.sh; printf 'USB_HOST_ADDR=%s\nUSB_DEV_ADDR=%s\nUSB_BCD_DEVICE=%s\n' "$USB_HOST_ADDR" "$USB_DEV_ADDR" "$USB_BCD_DEVICE" ) > /tmp/tf2-usb.conf
aarch64-linux-gnu-gcc -Os -static -nostdlib -fno-stack-protector -o /tmp/tf2-reboot-arg $T/tf2-reboot-arg.c
if [ "${1:-6.1}" = 6.1 ]; then
  # initramfs of the header v2 boot.img (bring-up experiments; slot a boots the v4 images below)
  rm -rf /tmp/ird && mkdir -p /tmp/ird/bin && cp /bin/busybox /tmp/ird/bin/busybox && cp $T/init /tmp/ird/init && cp $T/tf2-root $T/tf2-reboot $T/tf2-wdt-release /tmp/tf2-reboot-arg /tmp/ird/bin/
  mkdir -p /tmp/ird/etc && cp /tmp/build-stamp /tmp/ird/etc/
  cp /tmp/tf2-usb.conf /tmp/ird/etc/
  (cd /tmp/ird && find . | cpio -o -H newc --quiet | gzip -9) > $O/initramfs.gz
fi
cp arch/arm64/boot/Image.gz arch/arm64/boot/dts/qcom/$DTB $O/
if [ -n "$KREQ_LTS" ]; then
  # the radio addresses of rootfs/config.sh into the DTB: dt_addr <config name> <node> <property> [lsb]
  # (lsb: least significant byte first). Each must be a locally administered unicast address; all
  # zeros would mean "no address" to the driver.
  dt_addr() {
    local a; a=$(. $T/rootfs/config.sh; eval echo "\$$1" | tr A-F a-f)
    echo "$a" | grep -qxE '([0-9a-f]{2}:){5}[0-9a-f]{2}' || { echo "$1 '$a' in rootfs/config.sh is not xx:xx:xx:xx:xx:xx" >&2; exit 1; }
    [ $(( 0x${a%%:*} & 3 )) = 2 ] || { echo "$1 '$a' in rootfs/config.sh is not locally administered unicast" >&2; exit 1; }
    if [ "${4:-}" = lsb ]; then a=$(echo "$a" | tr : '\n' | tac); else a=$(echo "$a" | tr : ' '); fi
    fdtput -t bx $O/$DTB "$2" "$3" $a
  }
  dt_addr BT_ADDR /soc@0/geniqup@4ac0000/serial@4a8c000/bluetooth local-bd-address lsb
  dt_addr WIFI_ADDR /soc@0/wifi@c800000 local-mac-address
fi
python3 $T/dtb-compat.py $O/$DTB $T/stock-dtbo-labels.txt
# ABL applies the stock dtbo on top of our DTB; a DTB it does not apply to would not boot
[ -f $O/stock_overlay.dtbo ] || { echo "$O/stock_overlay.dtbo missing (a copy of the stock dtbo_b_00.dtb)" >&2; exit 1; }
fdtoverlay -i $O/$DTB -o /tmp/merged.dtb $O/stock_overlay.dtbo || { echo "stock dtbo does not apply to $O/$DTB" >&2; exit 1; }
echo "OVERLAY OK"
if [ "${1:-6.1}" = 6.1 ]; then
  mkbootimg --header_version 2 --pagesize 4096 --base 0x0 --kernel_offset 0x8000 --ramdisk_offset 0x01000000 \
    --tags_offset 0x100 --dtb_offset 0x01f00000 --os_version 13.0.0 --os_patch_level 2023-02 \
    --kernel $O/Image.gz --ramdisk $O/initramfs.gz --dtb $O/$DTB \
    --cmdline "console=tty0 clk_ignore_unused pd_ignore_unused $CMDLINE_VERBOSE rdinit=/init nosmp tf2.build=$(cat /tmp/build-stamp)" -o $O/boot.img
  ls -l $O
fi

# GKI-style images for slot a: boot v4 (kernel only) + vendor_boot v4 (our DTB + ramdisk)
rm -rf /tmp/ird4 && mkdir -p /tmp/ird4/bin && cp /bin/busybox /tmp/ird4/bin/ && cp $T/init /tmp/ird4/tf2init && cp $T/tf2-root $T/tf2-reboot $T/tf2-wdt-release /tmp/tf2-reboot-arg /tmp/ird4/bin/
# busybox switch_root refuses to run unless /init is a regular file (its proof of being in an initramfs);
# on the device the generic ramdisk ABL appends after ours may replace this link with its own /init
ln -s tf2init /tmp/ird4/init
mkdir -p /tmp/ird4/etc && cp /tmp/build-stamp /tmp/ird4/etc/
cp /tmp/tf2-usb.conf /tmp/ird4/etc/
(cd /tmp/ird4 && find . | cpio -o -H newc --quiet | gzip -9) > $O/vendor_ramdisk.gz
cp arch/arm64/boot/Image $O/Image
mkbootimg --header_version 4 --os_version 13.0.0 --os_patch_level 2023-02 --kernel $O/Image -o $O/boot_v4.img
# vendor_boot <file> <log args> [args]: the vendor_boot image, with args added to the kernel command line
vendor_boot() {
  mkbootimg --header_version 4 --pagesize 4096 --base 0x0 --kernel_offset 0x8000 --ramdisk_offset 0x01000000 \
    --tags_offset 0x100 --dtb_offset 0x01f00000 --dtb $O/$DTB \
    --vendor_ramdisk $O/vendor_ramdisk.gz \
    --vendor_cmdline "console=tty0 ${CMDLINE_KEEP:+$CMDLINE_KEEP }$2 watchdog.stop_on_reboot=0 ${CMDLINE_LTS:+$CMDLINE_LTS }${3:+$3 }rdinit=/tf2init tf2.build=$(cat /tmp/build-stamp)" \
    --vendor_boot $O/$1
}
vendor_boot vendor_boot_v4.img "$CMDLINE_LOG"
# slot b's: the same kernel, which stays in the rescue (init) instead of the disk rootfs (slot-b.sh). It keeps the
# CPUs in WFI and every clock, power domain and regulator as the bootloader left it, so a fault of the product
# image's power saving does not take the fallback along
[ "${1:-6.1}" = 6.1 ] || vendor_boot vendor_boot_rescue.img "$CMDLINE_VERBOSE" \
  "tf2.rescue cpuidle.default_off=1 clk_ignore_unused pd_ignore_unused regulator_ignore_unused"
cp /tmp/build-stamp $O/build-stamp
cp .config $O/kernel.config
if [ "${1:-6.1}" = 6.1 ]; then
  # empty dtbo and the minimal overlay dtbo of the 6.1 bring-up
  python3 -c "import struct; open('$O/dtbo_empty.img','wb').write(struct.pack('>8I',0xd7b7ab1e,32,32,32,0,32,4096,0))"
  ls -l $O
  dtc -q -@ -I dts -O dtb -o /tmp/ov.dtbo $T/dtbo-min.dts
  python3 - "$O/dtbo_min.img" /tmp/ov.dtbo <<'PY'
import struct, sys
ov = open(sys.argv[2], "rb").read()
hdr = struct.pack(">8I", 0xd7b7ab1e, 32 + 32 + len(ov), 32, 32, 1, 32, 4096, 0)
ent = struct.pack(">8I", len(ov), 64, 0, 0, 0, 0, 0, 0)
open(sys.argv[1], "wb").write(hdr + ent + ov)
PY
else
  ls -l $O
fi
