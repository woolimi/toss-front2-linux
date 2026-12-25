# Mainline LTS kernel for the Toss Front 2

The board on Linux 6.18 LTS (`kernel.env`), with the DTS on upstream `sm6115.dtsi`. The 6.1 fork build
(`build.sh` without an argument, `out/`) shares the initramfs and the common kernel options; it stops when
`out/stock_overlay.dtbo` is missing or does not apply to the DTB. This one writes only to `out-lts/`.

## Build

```bash
./build-lts.sh
```

On the Mac, with Docker and the `tf2-build` image. It creates the source volume `tf2-src-next` if it is
missing, downloads the tarball of `kernel.env` and checks its SHA-256 (`fetch-kernel.sh`), applies
the `patch/apply-*.py` scripts (table below) to `/src/linux-$KVER`, and runs `build.sh lts`, which stops
when one of them is missing from the tree. A second run downloads nothing and rebuilds only what changed. `./build-lts.sh <volume>`
builds from another volume (a new one rebuilds everything; the DTB and `.config` come out byte for byte
the same). The overlay check needs the first entry of the stock dtbo `dtbo_b` at `STOCK_DTBO` of
`../rootfs/config.sh` (SHA-256 `STOCK_DTBO_SHA256` checked); the build stops if it does not apply to the DTB.

`out-lts/` then holds `Image`, `Image.gz`, `sm6225-toss-front2.dtb`, `vendor_ramdisk.gz`, `boot_v4.img`,
`vendor_boot_v4.img`, `vendor_boot_rescue.img` (the same with `tf2.rescue`, for slot b: `../slot-b.sh`), `build-stamp`, `kernel.config`, `kconfig-check.txt` (`../kconfig-required.txt`; an option `kconfig-required.txt` lists again, such as
`THERMAL_WRITABLE_TRIPS` that 6.18 no longer has, is checked against the value there),
`kconfig-check-lts.txt` (`kconfig-required.txt`), `kconfig-check-unused.txt` (`kconfig-unused.txt`) and `dtc-warnings.txt`. The initramfs and the boot
image steps are the ones of the 6.1 build; the command line adds `panic=30`,
`tf2wdt=30` and `watchdog.handle_boot_enabled=0` (boot watchdog below), `driver_async_probe=ilitek_ts`
(the touch controller's probe waits 0.2 s after its reset; asynchronous, the display does not wait for it),
`hci_uart.qca_defer=1` (Bluetooth below) and `ssbd=force-on`: the Speculative Store Bypass mitigation stays on
instead of being switched by two firmware calls around every system call, which made system calls on the gold
cores ten times slower. The `*_ignore_unused` options of the 6.1 build are left out: the kernel turns off the clocks, power
domains and regulators that no driver uses. The rescue image keeps them and adds `cpuidle.default_off=1` (WFI only), so
a fault in the product image's power saving leaves the fallback working. The DTB gets `BT_ADDR` of `rootfs/config.sh` as the
Bluetooth chip's `local-bd-address` and `WIFI_ADDR` as the Wi-Fi node's `local-mac-address`.

| File | Content |
|---|---|
| `kernel.env` | version, tarball URL, SHA-256 |
| `fetch-kernel.sh` | volume preparation (in the container) |
| `sm6225-toss-front2.dts` | board DTS |
| `kconfig-required.txt` | board drivers on top of `../kconfig-required.txt` |
| `kconfig-unused.txt` | options turned off: hardware the board does not have, test code |

| Patch (`../patch/`) | Change to 6.18 |
|---|---|
| `apply-boot-wdt.py` | early boot watchdog (`tf2wdt=`) |
| `apply-cpuidle-default-off.py` | `cpuidle.default_off` |
| `apply-panel-kd070d76.py` | adds `panel-kd070d76.c` (`DRM_PANEL_KD070D76`) |
| `apply-ilitek-reset.py` | `ilitek_ts_i2c`: the wait after a reset ends when the chip answers (0.2 s) instead of after a fixed 1 s |
| `apply-lpg-pm6125.py` | `qcom,pm6125-lpg` in `leds-qcom-lpg`: one PWM channel at `0xb300` |
| `apply-dispcc-sm6375.py` | own halt registers for the sleep and XO branches of `dispcc-sm6375` |
| `apply-ubwc-khaje.py` | UBWC data for the root compatible `qcom,khaje` |
| `apply-msm-display.py` | splash handover, MDSS kept on from its probe until the handover, DSI PHY state at probe, PHY divider read-back, fbdev flag |
| `apply-gpucc-khaje.py` | adds `gpucc-khaje.c` (`SM_GPUCC_KHAJE`, `qcom,khaje-gpucc`); Zonda PLL L value and rate read-back for a negative alpha |
| `apply-adreno-khaje.py` | khaje's A610 speed-bin fuses 235 and 216; the fbdev client's open does not start the GPU |
| `apply-hci-qca.py` | `hci_uart.qca_defer`: hci_qca rejects its devices while it is set; bytes received during the power-on sequence are dropped; the WCN3988 has an HCI data path for SCO audio (1), which `BT_CODEC` can choose |
| `apply-pd-mapper-khaje.py` | SM6115's protection domains for the root compatible `qcom,khaje` in the in-kernel PD mapper |
| `apply-audio-khaje.py` | `qcom,sm6115-lpass-rx-macro` (as mainline after 6.18); `qcom,khaje-adsp-pas`, SM6115's ADSP without the automatic start; `qcom,khaje-sndcard` (driver name `khaje`) in the AudioReach machine driver; SoundWire peripherals' status handed to the bus core after the controller's enumeration; playback buffers up to 384 KiB (the khaje DSP maps no more); a `CLSH Switch` for the WCD9370 class-H port (as wcd938x), which is a full data port on the RX half (its `DPn_HCtrl` programmed); the RX macro AUX delay-Z bit set and its high-pass filter on from probe; the stock khaje SoundWire master settings (SSP period, 3 command retries, interrupt enables); the stock AUX PDM watchdog and bandgap trim; `RX HPH Mode` names in the order of the class-H modes (index 0, `CLS_H_NORMAL`, still selects CLS_AB as upstream); the stock amplifier pulse train (5 us edges, no settle delay); class-H turned off at the end of a stream on the v3 codecs (`wcd-clsh-v2.c` skipped the POST_PA disable of the state it held); no master word length write for SoundWire ports without a DT word length, and the WCD9370 LO port's word length read-only |
| `apply-camera-khaje.py` | adds `gpio-aw95016.c` (`GPIO_AW95016`, `awinic,aw95016`); `qcom,sm6115-camss`, qcm2290's tables with khaje's CSIPHY rails and the stock CSIPHY v1.2.1 D-PHY lane settings; an optional powerdown line for `gc05a2` and its chip ID read at probe |
| `apply-gcc-khaje.py` | `qcom,khaje-gcc` in `gcc-sm6115`: khaje's PLL types (GPLL0, 3, 4, 6, 7 fixed Lucid; GPLL8, 10, 11 Lucid and GPLL9 Zonda with the stock configurations); the camera MCLK table for GPLL9 and the OPE clock table for GPLL8; the UFS ICE clock is not turned off as unused |
| `apply-ope-khaje.py` | adds the OPE driver (`ope/`: `VIDEO_QCOM_CAMSS_OPE`, linux-media series v14 by Loic Poulain) and the `v4l2-isp` helpers of 7.4 it uses; `qcom,khaje-camss-ope` with the stock bus clock rates while a stream runs; stripes that keep the scale of the frame (`ope/split.h`); the `armed` parameter, without which the driver leaves the hardware alone |
| `apply-slimbus-khaje.py` | SLIMbus message queues in LPASS memory (`bam_dma`, `qcom-ngd-ctrl`: `bam_remote_mem`, `slimbus_remote_mem`); the `armed` parameter, without which the controller's driver leaves the hardware alone; an unpowered controller or a message that times out ends in an error; a stream's channels are removed at the ADSP when it ends; adds `slim-enum.c` (`/sys/kernel/debug/slim-enum`, `slim-scan`) |
| `apply-bt-sco-khaje.py` | Bluetooth SCO capture: AudioReach's SLIMbus source module, the `SLIMBUS_7_TX` back end, its 8 kHz mono link in `sc8280xp`, one-channel capture in `q6apm-dai`, the codec driver `wcn3988-sco.c` |
| `apply-tlmm-khaje.py` | khaje's eGPIO bits in `pinctrl-sm6115`: a muxed gpio98-112 pad is given to the TLMM |

## Boot watchdog

`tf2wdt=30` starts the APSS watchdog while the kernel parses its early parameters
(`patch/apply-boot-wdt.py`, at most 31 s: 20-bit counter of the 32 kHz sleep clock). qcom-wdt restarts
it at probe with its own 30 s, and `watchdog.handle_boot_enabled=0` keeps the watchdog core from
petting it, so it runs until init has found and mounted the rootfs: `tf2-wdt-release` stops it just
before `switch_root` or the rescue (magic close of `/dev/watchdog`, or `WDT_EN` when the driver is
missing) and says when the previous boot ended in a bite. The rescue shell and systemd run without it;
systemd arms it again only for a reboot (`RebootWatchdogSec`).

| Hang before the rootfs decision | Reset after |
|---|---|
| a CPU stays busy (spinning, interrupt storm, panic loop) | about 30 s |
| every CPU in WFI (a wait that never ends) | about 94 times as long (the counter slows to ~1/94); not measured with the CPUs in deep idle |
| before `tf2wdt=` is parsed (head.S, early `setup_arch`) | not covered |

A panic restarts after `panic=30` or the bite, whichever comes first.

## Boot messages

Both images carry the same kernel; the command line decides what the panel shows.

| | Product (`vendor_boot_v4.img`) | Rescue (`vendor_boot_rescue.img`) |
|---|---|---|
| Log arguments | `loglevel=1 vt.global_cursor_default=0` | `ignore_loglevel` |
| Kernel messages | kernel log and journal | also on the panel |
| `init` | kernel log | panel |
| Decision for the rescue | takes the panel: cursor, the last 60 lines of the kernel log, then everything | verbose from the start |
| Panic before Ubuntu's sysctl settings (about 2.5 s after the kernel starts) | on the panel for 30 s, red LED | same |
| Panic later | red LED for 30 s | on the panel for 30 s, red LED |

`console=tty0` stays in both: without it the panic text and the rescue have no console. fbcon takes over the
bootloader's picture at about 0.4 s and clears it to black. A panic leaves no record: the bootloader clears the RAM on every reset, a panic's and the watchdog's
included, and puts its own code at the top of it, so there is no pstore (`PSTORE` is off). To read a later
panic, run `sudo dmesg -n 8` with nothing drawing on the panel and repeat what caused it: the text is then on the panel.

The kernel has no module support and only the drivers the board can use: `kconfig-required.txt` names those that must
be in, `kconfig-unused.txt` those that must not, and `build.sh lts` stops when the final `.config` differs from either.

## Board DTS on sm6115.dtsi

Khaje (SM6225) has no SoC description upstream. Its stock DT drives the interconnects with the bengal
(SM6115) drivers, its TLMM has bengal's 113 GPIOs + `ufs_reset` with the same pin functions, and the 6.1
port already ran it on the SM6115 GCC driver, so the board sits on `sm6115.dtsi` and overrides what the
stock DT (`live_fdt.dts`, read from a running stock system) shows to be different.

| Block | sm6115.dtsi | Board | Evidence |
|---|---|---|---|
| TLMM | `qcom,sm6115-tlmm` | kept, no `gpio-reserved-ranges`; eGPIO bits added to the driver (`apply-tlmm-khaje.py`, Audio below) | 114 lines (gpiochip 389-502), stock pin functions match SM6115 and not SM6125, stock debugfs reads every pin |
| GCC, RPM clocks, RPM power domains | SM6115 | kept, GCC as `qcom,khaje-gcc`: Lucid GPLL0, 3, 4, 6, 7, 8, 10, 11 and Zonda GPLL9 | 6.1 ran on `gcc-sm6115`; stock `gcc-khaje` (`gpll9` Zonda, the others Lucid), `rpmcc-khaje` |
| Interconnect | SM6115 NoCs | kept | stock `qcom,bengal-bimc`, `-system_noc`, `-config_noc` |
| UFS PHY | `qcom,sm6115-qmp-ufs-phy`, 1 lane | `qcom,sm8150-qmp-ufs-phy` | stock `qcom,ufs-phy-qmp-v4-khaje`, `lanes-per-direction = 2`; 6.1 ran on the SM8150 tables |
| UFS host | 1 lane, ICE clock | 2 lanes, `rx_lane1_sync_clk` (dummy fixed clock), 6.1 frequency table | stock clock list, `SCSI_UFS_CRYPTO=n` |
| USB HS PHY | QUSB2 | `qcom,usb-snps-femto-v2-phy` | stock `qcom,usb-hsphy-snps-femto` |
| USB | HS + QMP SS PHY, role switch | HS only, extcon on gpio89, no reset at probe | stock SS PHY disabled, `maximum-speed = "high-speed"` |
| Reserved memory | bengal layout | IPA, GPU at `0x556xxxxx`, video `0x55617000`, ADSP 30 MiB, no `0x51400000`; modem, WLAN MSA and rmtfs regions kept | stock `reserved-memory`; stock rmtfs buffer is 2 MiB allocated at runtime (`qcom,sharedmem-uio`, client 1) |
| Idle states | bengal values, GDHS | stock values, CCI domain, no GDHS; `cpuidle.default_off=1` on the command line turns them off | stock DT values carried by the 6.1 DTS |
| Thermal zones | bengal trips and cooling maps | the 6.1 zones (gold cores, cpuss) with their passive trips at 85/95 C on cpufreq cooling (gold `cpu6` = cpu@102, silver `cpu0`) and a critical trip at 115 C; the GPU zone (sensor 15) with a passive trip at 95 C on the GPU's devfreq cooling and a critical trip at 115 C | stock zone names; stock `gpu` zone, `gpu-trip` 95 C |
| cpu@100, cpu@101 | power domains | none | ABL marks them `fail` |
| `/memory` | `memory@80000000` | `memory` | ABL fills the node at path `/memory` |
| Display clock controller | `qcom,sm6115-dispcc` | `qcom,sm6375-dispcc`, SM6375 clock IDs in every display node | stock `qcom,khaje-dispcc`: SM6375's register offsets, PLL configuration and GDSC (`0x5f01004`); SM6115's offsets differ |
| DSI PHY | 14 nm | `qcom,sm6375-dsi-phy-7nm`, PLL at `0x5e94900`, vdds L4 0.88 V | stock `qcom,dsi-phy-v4.1`, 0.88 V supply, `REVISION_ID0` 0x14 |
| DPU | `qcom,sm6115-dpu` | kept, MDP clock 200/300 MHz | hardware reports 6.10 (`0x600a0000`); stock block layout and QoS values are bengal's |
| DSI host | 2.4.1 | kept, vdda L18 1.2 V | read at runtime |
| Apps SMMU | on | on | msm needs an IOMMU; stock stream IDs (UFS 0x100, USB 0x120, QUP 0xe3, GPI 0xf6, MDSS 0x420) |
| QUP SE2 (I2C) | off | on with GPI DMA, ILI2130 at 0x41 | stock `ilitek@41`, irq gpio80 level low, reset gpio86 |
| GPU clock controller | `qcom,sm6115-gpucc` | `qcom,khaje-gpucc` (`patch/gpucc-khaje.c`), in the MX domain at SVS | stock `qcom,khaje-gpucc`: PLL0 is a Zonda PLL behind a divide-by-two output (clock summary: PLL0 640 MHz, `gpu_cc_pll0_out_main` 320 MHz); branches and GDSCs at SM6115's offsets (stock `gpu_cx_gdsc@599106c`, `gpu_gx_gdsc@599100c`) |
| GPU | bengal OPPs 320-980 MHz | khaje OPPs 320-1114.8 MHz with their speed bins, DDR bandwidth per OPP, zap shader `firmware-name` | stock `qcom,gpu-pwrlevel-bins`, `qcom,bus-table-ddr`; fuse 235 read from qfprom `0x6006` |
| GPU SMMU, GMU wrapper | on | on | stock `kgsl-smmu@59a0000`, same interrupts |
| QUP SE3 (UART) | off | on, WCN3988 Bluetooth (`qcom,wcn3988-bt`), pins gpio8-11 | stock `bt_wcn3990` on `qupv3_se3_4uart`, SW_CTRL gpio87 |
| QUP SE0, SE1, SE5 (UART) | not described | 2-wire `qcom,geni-uart`: SE0 on gpio2/3 (`ttyHS2`, the SP), SE5 on gpio16/17 (`ttyHS3`), SE1 on gpio69/70 (`ttyHS4`) | stock `qupv3_se0/se5/se1_2uart` (`ttyHS2`, `ttyHS3`, `ttyHS1`), same interrupts; open `qup0/5/1` at 2 mA without a pull, closed gpio pulled down |
| PM6125 PON | power key off, RESIN off | power key (`KEY_POWER`) and RESIN (`KEY_VOLUMEDOWN`) | stock `qcom,power-on@800`: `pon_1` KPDPWR code 116, `pon_2` RESIN code 114, both pulled up, 15625 us debounce |
| SP keys | not described | `gpio-keys`: `sp_alarm_ap` gpio0 (code 249), `sp_buzz_ap` gpio4 (code 250), active low, wake-up | stock `gpio_keys` |
| Board control lines | not described | TLMM `gpio-line-names`; enables high from boot, the SP's lines and `hub-en` as hogs | stock `quec_gpio`, `quectel_gpio_active`, `sunmi,common-config` (below) |
| PM6125 L8, L9, L16, L17, L23 | not described | the WCN3988's rails at the stock voltages, load votes allowed; L9 always on | stock `qcom,bt-vdd-*` and icnss supplies, `regulator_summary.txt` |
| Modem | off | on, `firmware-name` of the device's modem image | stock `remoteproc-mss@6080000` (`qcom,khaje-modem-pas`): same registers, interrupts and 105 MiB region |
| Wi-Fi | off | on, WCN3988 WLAN on L8/L16/L17/L23, board data `firmware-name = "toss-front2"`, `qcom,calibration-variant = "Toss_Front2"` | stock `qcom,icnss@C800000`: same registers, interrupts, SID `0x1a0` and MSA region |
| ADSP | `qcom,sm6115-adsp-pas` with APR (q6afe, q6asm, q6adm) | `qcom,khaje-adsp-pas`, started from the rootfs; GPR with q6apm and q6prm (AudioReach), `firmware-name` of the device's ADSP image | stock `remoteproc-adsp@ab00000` (`qcom,khaje-adsp-pas`): same interrupts and SMP2P bits, GPR on glink channel `adsp_apps`, audio PD `msm/adsp/audio_pd` (`adspua.jsn`), q6apm stream SID `0x1c1` (`msm-audio-ion`) |
| LPASS LPI pins | on, clocks from q6afe | on, codec hardware vote from q6prm; SoundWire TX on gpio0-2, RX on gpio3-5 | stock `lpi_pinctrl@ac40000`: same 19 pins and slew registers, `func1`, 10 mA, slew rate 3 |
| LPASS macros, SoundWire | not described | RX `0xa600000`, TX `0xa620000`, VA `0xa730000` macros; SoundWire v1.6.0 RX `0xa610000` (SPI 297), TX `0xa740000` (SPI 296, wake SPI 79), clock-gating control through the LPASS audio CSR and TCSR resets | stock `bolero-codec` (version 2.1, no WSA macro), `rx_swr_master`, `va_swr_master` (`qcom,swr-master-version = 0x1060000`, `qcom,swrm-hctl-reg` `0xa6a9098`, `0xa7ec100`) |
| SLIMbus | not described | NGD `0xa5c0000` (SPI 283) with one satellite device, BAM `0xa584000` (SPI 284, EE 1 of 2, 31 pipes, RX pipe 3, TX pipe 4), 4 KiB of LPASS memory for each (`0xa66e000`, `0xa66f000`); the WCN3988's interface and generic device | stock `slim@a5c0000` (`qcom,slim-ngd-v1.5.0`), `bamdma@0xa584000`, `btfmslim-driver` (`slim217,221`; the chip enumerates as `217,220`) |
| Audio codec, speaker | not described | WCD9370 on SoundWire (RX slave 4, TX slave 3), reset gpio92, L14 buck, L9 I/O; one-wire pulse amplifier on AUX, mode 4 on gpio107 | stock `wcd937x-codec` and its `tx_swr_ch_map`, `qcom,msm-spk-ext-pa` and the machine driver's `Ext_Spk_Switch` (four pulses), `qcom,wsa-max-devs = 0` |
| PM6125 S6, S7 | not described | the camera PMIC's inputs at the stock 1.352 V and 2.04 V, always on | stock `pm8008-regulator` `vdd_l1_l2-supply`, `vdd_l7-supply` and their `qcom,init-voltage` |
| Camera PMIC | not described | PM8008 at 0x08 on QUP SE2 (reset gpio26, interrupt gpio25), L2 1.2 V, L4 2.8 V, L7 1.8 V | stock `qcom,pm8008@8`, `@9` and the `cam_vdig`, `cam_vana`, `cam_vio` supplies of `qcom,cam-sensor0` |
| CCI, CAMSS | not described | CCI `0x5c1b000` (SPI 206, 37.5 MHz); CAMSS `qcom,sm6115-camss`: CSIPHY 0/1, CSID 0/1, TFE 0/1 at the qcm2290 addresses, SIDs `0x400`, `0x800`, `0x820`, `0x840` | stock `qcom,cci0`, `qcom,csiphy0/1` (v1.2.1), `qcom,tfe_csid0/1` (csid530), `qcom,tfe0/1` (tfe530), `msm_cam_smmu_*` |
| AW95016 ex2 | not described | at 0x20 on QUP SE2 (RESETN gpio68), all lines inputs | stock `aw95016-ex2@20` (interrupt gpio93, no consumer) |
| Front camera 0 | not described | GC05A2 at 0x37 on CCI master 0, MCLK0 24 MHz, RESETB gpio18, STANDBY on AW95016 line 14 at 0x20 on CCI master 1 (RESETN gpio49), CAM_CUSTOM1 held high on AW95016 line 1 behind i2c-gpio on gpio83/84 (RESETN gpio60); CSIPHY 0, two lanes | stock `qcom,cam-sensor0`, `aw95016-ex1@20`, `aw95016_ex3`, `i2c_quectel`; module data `com.qti.sensormodule.gc05a2_master.bin` |
| Front camera 1 | not described | GC05A2 at 0x3f on CCI master 0, MCLK1 24 MHz, RESETB gpio19, VANA PM8008 L6 2.8 V, STANDBY on AW95016 ex1 line 15, CAM_CUSTOM1 held high on ex3 line 8; CSIPHY 1, two lanes | stock `qcom,cam-sensor1` (`slave_addr:0x7e`), `cam_sensor_mclk1_active`, `cam_sensor_rear1_reset_active`, `pm8008_l6` |

Off until their peripheral is brought up: crypto, and the PM6125 GPIOs, ADC and temperature alarm. The
CDSP is not described yet.

## Display, backlight, touch, LEDs

The built-in panel (KD070D76, 800x1280 at 60 Hz, video mode on 4 lanes) runs on msm with
`panel-kd070d76.c`. No upstream driver fits: the ones with the same two commands (exit sleep, display on)
fix another mode, lane count or sync mode and have no 5 V boost line. Timings, supplies (vddio L14
1.8 V, vdd 2.8 V from the LDO behind gpio85), reset sequence, boost (gpio65) and commands are the stock
DT's; the DSI registers after the handover equal the ones ABL programs.

| Stage | Console |
|---|---|
| kernel start to msm probe (about 1.1 s) | `simple-framebuffer` on ABL's splash buffer |
| msm probe | msm takes the framebuffer over, stops ABL's timing engine and resets its CTL paths |
| first modeset | fbcon on `msmdrmfb` (DRM fbdev) |

The MDSS stays resumed from its own probe until msm has stopped ABL's pipe and attached its IOMMU domain
(when the DPU never gets that far, it stays resumed). Its children's probes (DSI
PHY, DSI host) would otherwise suspend it in between, and a suspend gates its AXI and MDP clocks under
the pipe's fetch: when one lands during a read, the read is left unanswered, the CTL path never leaves its
reset ("reset of the splash path timed out"), the panel's commands and every vblank wait time out, and the
pipe's danger signal throttles the CPUs' DDR access for the rest of the boot (kernel start 5.9 s instead of
2.4 s, ssh after about 60 s).

A boot that stops before msm probes keeps its log on the screen. ABL's root compatible (`qcom,khaje-idp`)
replaces the board's, so msm finds its UBWC data under `qcom,khaje` (SM6115's values, as in the stock
display node).

| Part | Driver | Setting |
|---|---|---|
| Backlight | `pwm-backlight` on PM6125 LPG channel 0 | levels 0-4095, default 3072; period 79.84 us, the LPG's nearest to stock 100 us |
| Touch | `ilitek_ts_i2c` (`ilitek,ili2130`) | firmware of the chip, range 0-16384 on both axes, 10 slots |
| LED red (gpio31) | `leds-gpio` | trigger `panic` |
| LED green (gpio71) | `leds-gpio` | trigger `heartbeat` |
| LED yellow (gpio50) | `leds-gpio` | no trigger; `init` lights it when the initramfs runs (the `disk-activity` trigger follows libata only, not UFS) |
| LED camera (gpio106) | `leds-gpio` | off, no trigger (plain indicator; the camera flash is a separate CCI device) |

## GPU

The Adreno 610 v2 (stock `qcom,chipid` `0x6010001`) runs on msm as `qcom,adreno-610.0` with Mesa's
freedreno driver in the rootfs. Khaje's GPU clock controller is not SM6115's: its PLL0 is a Zonda PLL
whose main output divides by two, and the GPU clock runs from that output, so 1114.8 MHz puts the PLL
at 2229.6 MHz, past the 2 GHz of SM6115's PLL. `patch/gpucc-khaje.c` is SM6115's driver with the stock
khaje PLL configuration, post divider and rates. Three of the rates (600, 785 and 1025 MHz) put the PLL
at a negative alpha, which 6.18's Zonda code programs with a wrong L value (785 MHz ran at 660.2 MHz,
600 MHz did not lock and faulted the GPU) and reads back one parent step too high;
`patch/apply-gpucc-khaje.py` fixes both in `clk-alpha-pll.c`.

| Rate | VDD_CX corner | DDR vote (kB/s) | Speed-bin fuses |
|---|---|---|---|
| 320 MHz | LOW_SVS | 4273437 | 0, 127, 157, 216, 235 |
| 465 MHz | SVS | 6000000 | 0, 127, 157, 216, 235 |
| 600 MHz | SVS_PLUS | 7945312 | 0, 127, 157, 216, 235 |
| 785 MHz | NOM | 12148437 | 0, 216, 235 |
| 1025 MHz | TURBO | 14093750 | 0, 216, 235 |
| 1114.8 MHz | TURBO_NO_CPR | 16343750 | 0, 235 |

Rates and corners come from the stock `qcom,gpu-pwrlevel-bins` (`qcom,level`) and agree with the
stock clock controller's per-rate VDD_CX levels; the DDR vote is the `qcom,bus-table-ddr` entry of
each rate's `qcom,bus-freq` in the 235 bin. This device's fuse is 235 (0xeb). msm's A610 table knows
bengal's fuses only; `patch/apply-adreno-khaje.py` adds 235 and 216, and the OPPs carry the matching
`opp-supported-hw` bits. Left out: 1260 MHz of fuse 0, whose stock corner (super turbo) the RPM power
domains do not have, and 745 MHz of fuse 157, which the stock clock controller cannot make. The stock
clock controller also raises VDD_MX with the PLL (SVS above 1.8 GHz); here the clock controller sits in
the MX domain with an SVS vote that holds while the controller is runtime-active. Its critical AHB clock
keeps it active from boot on, as on qcm2290, so the MX vote stays at SVS when the GPU is off too.

| Firmware | Location | Source |
|---|---|---|
| `qcom/a630_sqe.fw.zst` (SQE microcode) | rootfs | Ubuntu `linux-firmware-qualcomm-graphics` (version 2.07; the device's `/vendor/firmware` copy is 2.02); the kernel reads zstd firmware (`FW_LOADER_COMPRESS_ZSTD`) |
| `qcom/sm6225/toss-front2/a610_zap.{mdt,b00,b01,b02}` (zap shader, DT `firmware-name`) | rootfs, from the local firmware directory (`FIRMWARE_DIR` in `rootfs/config.sh`) | the device's `/vendor/firmware`, signed for it; not in git |

msm loads the firmware and starts the GPU on the first open of the DRM device, so the firmware stays out
of the initramfs. The in-kernel fbdev client opens the device at probe time, from the initramfs, and
would fail three firmware loads on every boot; `patch/apply-adreno-khaje.py` keeps that open from
starting the GPU, and the first userspace open (Mesa) starts it. The GPU then runtime-suspends
when idle. Display and GPU share the msm DRM device (`card0`, `renderD128`).

GPU frequency follows msm's devfreq (`simple_ondemand`); the `gpu` thermal zone (TSENS sensor 15, stock
`gpu-trip` 95 C) caps it through the GPU's devfreq cooling device.

## dtc warnings

`make W=1 qcom/sm6225-toss-front2.dtb` (`out-lts/dtc-warnings.txt`):

| Warning | Origin | Reason it stays |
|---|---|---|
| `unit_address_vs_reg`: `/memory` has `reg` but no unit name | board | ABL writes the DDR ranges into `/memory` by path, as on 6.1 |
| `graph_child_address`: DPU `ports` with only `port@0` | `sm6115.dtsi` | upstream boards (`sm6115p-lenovo-j606f`) show it too |

## Bluetooth

The WCN39xx is a WCN3988 ("Apache"; stock HAL SoC id `0x40020150`, stock firmware `apbtfw*`/`apnv*`),
which mainline drives with hci_qca on a serdev UART: QUP SE3 at up to 3.2 Mbaud, powered by four PM6125
LDOs and hci_qca's power pulses over the UART. gpio87 (stock `qcom,bt-sw-ctrl-gpio`) is the chip's
SW_CTRL output; there is no BT_EN line.

| Supply | LDO | Voltage | Also feeds |
|---|---|---|---|
| `vddio` | L9 | 1.8 V | touch I2C pull-ups, audio codec (always on) |
| `vddxo` | L16 | 1.8 V | Wi-Fi `vdd-1.8-xo` |
| `vddrf` | L17 | 1.304 V | Wi-Fi `vdd-1.3-rfa` |
| `vddch0` | L23 | 3.2 V | Wi-Fi `vdd-3.3-ch0` |

The voltages are the stock runtime ones (the stock `regulator_summary.txt`). The Wi-Fi node takes the
same `pm6125_l16`, `pm6125_l17` and `pm6125_l23` (Wi-Fi below).

| Firmware | Location | Source |
|---|---|---|
| `qca/apbtfw11.tlv.zst` (rampatch), `qca/apnv11.bin.zst` (NVM) | rootfs | Ubuntu `linux-firmware-qualcomm-wireless` |

hci_qca downloads the firmware when the device binds. Built in, it would bind during boot, from the
initramfs, where the firmware is not, and leave hci0 without a controller.
`patch/apply-hci-qca.py` adds `hci_uart.qca_defer`, set on the command line: while it is set,
hci_qca's probe rejects the device (`-ENODEV`, a debug message only). `tf2-bluetooth.service` in the
rootfs clears it once the root filesystem is mounted and binds the device through
`/sys/bus/serial/drivers_probe`; hci0 then registers with the firmware loaded and bluetoothd powers it.
The unit runs after `bluetooth.service`: bluetoothd powers hci0 as soon as the setup is done, before the
kernel's automatic power-off, which would switch the chip off and download the firmware a second time
at bluetoothd's power-on.

The chip sends one `0x00` byte while it boots after the power-on pulse, before hci_qca reopens the port.
The H4 parser took it for a frame and logged `Frame reassembly failed (-84)` on every power-up; the same
patch drops what arrives while `qca_regulator_init` runs (rails, pulses and port reopen).

The NVM carries a default address, which hci_qca does not take as the controller's own: without
`local-bd-address` the controller stays unconfigured. `build.sh` writes `BT_ADDR` (`rootfs/config.sh`, a
fixed locally administered address) into the DTB, least significant byte first, and the kernel sets it
during setup. The device's factory address in the persist partition is not used.

Input devices over Bluetooth: classic (BR/EDR) keyboards and mice go through the kernel's HIDP. LE ones use HID
over GATT, which bluetoothd's input-hog runs in user space and hands to the kernel through `/dev/uhid` (`UHID`);
`hid-generic` then makes the input device. Logitech's LE keyboards (MX Keys S among them) are not in
`hid-logitech-hidpp`'s device table, and `hid-logitech-dj` drives only the USB receivers, so neither is built.
Without `UHID` bluetoothd logs `input-hog profile accept failed` and the keyboard connects without input. AVRCP
turns the play and pause buttons of a speaker or headset into key events through `/dev/uinput`
(`INPUT_UINPUT`; without it `AVRCP: failed to init uinput`). `HIDRAW` stays off: neither path uses it.

Headset microphones (HFP) do not work over HCI, only over SLIMbus (below): with every firmware and NVM setting tried,
the controller passes no SCO over HCI. The host asks for the HCI data path (0) and the eSCO link comes up, but the controller sends no SCO
packet and acknowledges none of those the host sends. In HCI local loopback it returns every ACL packet sent to
it and no SCO packet, so neither the headset nor the audio stack is involved. Ubuntu's rampatch (`BTFM.CHE.2.1.3-00357`)
reports an SCO MTU of 60:8 all the same; upstream linux-firmware's `qca/apbtfw11.tlv` of commit `8ee524354209`
(`BTFM.CHE.2.1.5.c5-00060`) reports 0:8 and refuses the loopback command.

The linux-firmware commit that enables SCO over UART on the WCN3991 (`3882702815e4`) changes NVM tags 44 and 154.
Here tag 44 brings no SCO to HCI with the WCN3990's value (`crnv21.bin`), the first 50 bytes of the WCN3991's
(the tag is 50 bytes long here, 64 there), or any single-bit flip of the default. The WCN3991's tag 154 was not
tried: it is 252 bytes long, against 64 here, and laid out differently.

Stock takes SCO over SLIMbus instead (`slim@a5c0000`, `btfmslim-driver`, backends `SLIM-DEV1-RX-7` and
`SLIM-DEV1-TX-7`). The ADSP runs the SLIMbus QMI service (`0x301`). Mainline has the bus controller but no SLIMbus
codec driver for the chip and no AudioReach SLIMbus module; `apply-bt-sco-khaje.py` adds both.

### SLIMbus enumeration

The ADSP is the bus manager: it owns the clocks, the pins and the data channels. The application processor is a
satellite with a message queue in each direction. It asks the ADSP over QMI for the instance and for power, takes the
ADSP's capability message as the sign that the bus runs, and asks for the logical address of a device by its
enumeration address (manufacturer `0x217`, product `0x220`, device 0 interface, device 1 generic, instance 0). The
stock device tree has product `0x221`, which the ADSP does not know.

| Need | Source |
|---|---|
| Service | QMI `0x301` version 1 over QRTR (node 5) |
| Start and restart of the ADSP | PDR `avs/audio` in `msm/adsp/audio_pd`, SSR notifier `lpass` |
| Clocks, power domains, pins | none in the stock DT: the QMI power request, and the ADSP sets its own pins |
| Message memory | 4 KiB of LPASS memory each for the BAM's FIFOs and the messages; the stock BAM has no SMMU stream |

The stock driver asks for the addresses when a Bluetooth stream starts, with the chip powered and its firmware loaded,
and retries for 100 ms; it sends no vendor command first.

The chip's two devices are absent while Bluetooth is off and enumerate within a second of its power-on, with Ubuntu's
rampatch, with nothing connected and without a vendor command. The ADSP gives them the logical addresses `0xce`
(interface) and `0xcf` (generic) and keeps those after Bluetooth goes off. The registers start at offset `0x800`: the
interface device reads `0x24` at `0x801` and `0x01` at `0x802`, the hardware revision registers of the downstream
driver, and 0 at `0x001` and `0x002`. The ADSP puts clock and data on LPI gpio14 and gpio15
(function 2) itself, as on the stock system.

The chip answers registers only while it is awake, and the UART's in-band sleep (IBS) decides that. Two seconds after
the last HCI traffic (`tx_idle_delay`) `hci_qca` lets it sleep; every register read then times out (-110), although the
ADSP still gives its address. An HCI command wakes it for the next two seconds. `tx_ibs_state` in
`/sys/kernel/debug/bluetooth/hci0/ibs/` is 2 while it is awake and 0 while it may sleep; a larger `tx_idle_delay` there
(milliseconds) keeps it awake.

The port registers (`0x800` and up) keep their values only while the bus runs: after the controller has powered down
they read 0. Whoever sets up a port holds the controller's runtime PM reference, as `wcn3988-sco` does.

The kernel's driver does not bind the controller by itself. `tf2-slimbus.service` of the rootfs arms it once the ADSP
runs: it sets the parameter `armed`, binds `a5c0000.slim-ngd` and waits for the chip's devices in
`/sys/bus/slimbus/devices`. Nothing depends on the unit. It does not arm when the ADSP does not run, and it is skipped
while `/etc/tf2-slimbus-off` exists:

```bash
sudo touch /etc/tf2-slimbus-off && sudo reboot     # without the bus; remove the file and reboot to get it back
```

An armed bus is powered down while nobody captures: the controller suspends 100 ms after its last message, and the
ADSP's capability message in the kernel log marks each start. Bluetooth may go off and on, also during a capture, and
the ADSP or the chip may come late: the chip's addresses are asked for at every start of a stream. A reboot during a
capture is safe as well. Going back without a reboot is not: unbinding either driver or stopping the ADSP while the
controller is bound makes the drivers write registers that may have lost their power, so the unit has no stop command
and a restart of it changes nothing.

```bash
echo 'module slimbus +p; module slim_qcom_ngd_ctrl +p' | sudo tee /proc/dynamic_debug/control   # raw messages
sudo cat /sys/kernel/debug/slim-enum       # each read asks again
```

`slim-enum` prints one line for each of the two devices, `217:220:0:0` and `217:220:1:0`: the logical address and the
hardware revision registers, or `not enumerated` when the ADSP does not know the address. The controller powers down
soon after a message; `echo on` into `power/control` of `qcom,slim-ngd.1` keeps the bus running, which gives a device
time to report itself. `/sys/kernel/debug/slim-scan` looks for devices at other addresses (`patch/slim-enum.c`):
`echo ea 0x217 1 0 0xffff` asks for every product code, `echo la 0 0xef` asks every logical address for its device
class, `echo rd 0xce 0x801` reads a register and `echo wr 0xce 0x850 3` writes one and reads it back; the results
are in the kernel log.

### Headset microphone for programs

An ordinary user in `audio` and `bluetooth` records a connected headset: an SCO socket brings the link up on the chip's
audio port (HCI data path 1), PCM 2 delivers the samples. No audio passes through the socket.

| Requirement | Provided by |
|---|---|
| `BT_CODEC` accepted | the kernel (`apply-hci-qca.py`) and bluetoothd's option `--kernel=a6695ace-ee7f-4fb9-881a-5fac66c629af` (`bluetooth.service.d/tf2-offload-codecs.conf`), again after each power-on of Bluetooth |
| SLIMbus controller | `tf2-slimbus.service` |
| Capture route `MultiMedia3 Mixer SLIMBUS_7_TX` | on at boot (UCM boot sequence); alsactl's stored state wins, so a rootfs that stored it as off needs `amixer -c0 cset name='MultiMedia3 Mixer SLIMBUS_7_TX' 1` once |
| Hands-free session with the headset (HFP service level connection), CVSD | a hands-free session, for example by the program itself or by PulseAudio (`module-bluez5-discover headset=native enable_msbc=false`, the card's profile left on `a2dp_sink`). Without a session the link comes up and the microphone stays silent; after mSBC was negotiated the headset refuses the link |

Order of steps:

1. Suspend playback to the headset (`pactl suspend-sink <bluez sink> 1`).
2. `socket(AF_BLUETOOTH, SOCK_SEQPACKET, BTPROTO_SCO)`.
3. `setsockopt(fd, SOL_BLUETOOTH (274), BT_CODEC (19), 01 02 00 00 00 00 01 00, 8)`: a `struct bt_codecs` with one
   codec, id 2 (CVSD), company and vendor id 0, data path 1, no capabilities. Before `connect`.
4. `connect` to the headset's address (about 0.1 s). Without a `bind` the first adapter is taken.
5. Open `hw:0,2`: S16_LE, 8000 Hz, 1 channel, period 3360 frames (420 ms, the smallest), buffer 6720 to 26880 frames
   (2 to 8 periods). The first period is there 0.5 s after the open. The link keeps the chip awake, so any time after
   `connect` will do.
6. Read, and watch the socket for `POLLHUP`: the headset or Bluetooth has ended the link, and the PCM goes on with zeros.
7. At the end read one more period, which holds the last words. Close the PCM, then the socket.
8. Wait half a second before the next `connect`. The kernel hands a link that is still closing to the new socket, and
   it ends at once.

PCM 2 has one user at a time (`EBUSY`). Within one link it can be closed and opened again without a pause.

```python
import socket, subprocess
s = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_SEQPACKET, socket.BTPROTO_SCO)
s.setsockopt(274, 19, bytes([1, 2, 0, 0, 0, 0, 1, 0]))
s.connect(b'<address of the headset>')
subprocess.run('arecord -D hw:0,2 -f S16_LE -r 8000 -c 1 -t raw -d 5 --period-size=3360 --buffer-size=26880 /dev/null'.split())
s.close()
```

| Not available | Sign |
|---|---|
| Bus not armed (`/etc/tf2-slimbus-off`, no ADSP, another kernel) | no `/sys/bus/slimbus/devices/217:220:1:0`; setting the PCM's parameters fails with `ENODEV` |
| Bluetooth off or absent | `setsockopt` fails with `EBADFD` |
| Kernel or bluetoothd without the offload codecs | `setsockopt` fails with `EOPNOTSUPP` |
| Headset away, or it refuses the link | `connect` fails; it takes up to 40 s without a send timeout (`SO_SNDTIMEO`) |
| No link when the PCM opens | setting the PCM's parameters fails with `ETIMEDOUT` after 0.3 s, or zeros come if the chip happens to be awake |
| Capture route off | setting the PCM's parameters fails with `EINVAL` |
| No hands-free session | only zeros. A headset in a quiet room also sends zeros for seconds at a time |

### Bluetooth SCO capture

The samples come at 8,000 a second as soon as the graph runs, with zeros while there is no link or no sound: the bus and
the DSP set the pace, not the chip. While the port gets a headset's microphone, the port's interrupt registers `0x836`
and `0x870` read 0; `0x870` = 4 (port closed) goes with zeros.

The smallest period comes from `q6apm-dai` (`CAPTURE_MIN_PERIOD_SIZE` 6144 bytes, rounded up to a multiple of 480
frames). The constant also holds for PCM 1, for which PulseAudio would then pick shorter periods.

A stream's channel has to be removed at the ADSP when the stream ends. Mainline's controller driver does not do that,
and most of the later streams of a boot then stayed silent at the full sample rate; `apply-slimbus-khaje.py` adds the
vendor's message.

| Piece | This kernel | Stock |
|---|---|---|
| Chip | `wcn3988-sco`: TX port 0 on (`0x900` = 1, `0x9f0` = 3, `0x850` = 3), connected to channel 159, channel activated through the ADSP | `btfm_slim_slave.c`, the same registers and values |
| SLIMbus channel | 159, 8 kHz, 16 bit | 159 (`0x9f`); playback 157 (`0x9d`) |
| ADSP endpoint | `MODULE_ID_SLIMBUS_SOURCE` (`0x0700102a`), `PARAM_ID_SLIMBUS_CONFIG` device 0, channels `9f 80 80 80 80 80 80 80` | the same: `SLIM-DEV1` is `SLIMBUS_DEVICE_1` = 0 in stock's `agm`, which overrides the 1 in the ACDB (sub-graph `0xb0000015`) |
| Start | channel active in `hw_params`, before the graph starts; graph stopped before the channel goes | port and channel, then graph |
| Media format | 8000 Hz, 16 bit, 1 channel, fixed point, frame size factor 1 | the same (`SLIM-DEV1-TX-7` of the resource manager) |
| Device sub-graph | SLIMbus source, logger | SLIMbus source, logger, splitter |
| Stream sub-graph | logger, MFC, PCM converter, PCM encoder, shared memory | MFC, logger, soft pause, PCM converter, PCM encoder, logger, shared memory |

The codec is a platform device and not a SLIMbus driver, so the card registers without the bus. Opening the PCM while
the chip is not reachable fails with a message in the kernel log that names the missing part, and the speaker is not
affected.

The topology and the kernel go together: a kernel without `apply-bt-sco-khaje.py` rejects a topology that has the
SLIMbus endpoint, and no sound card appears. This kernel takes the topology without it. Install the kernel first, then
the topology, and go back in the other order.

## Wi-Fi

The WCN3988's WLAN half sits behind the SoC's WCSS and runs ath10k_snoc (`qcom,wcn3990-wifi`). Its
firmware (`wlanmdsp.mbn`, WLAN.HL.3.2.4) runs on the modem, in the WLAN protection domain
(`msm/modem/wlan_pd`) that the modem starts after boot; ath10k talks to it over QMI and QRTR. So Wi-Fi
needs, in order:

| Piece | Where | What it does |
|---|---|---|
| Modem (`remoteproc_mpss`) | board DTS, `qcom_q6v5_pas` | boots the device's own signed modem image, `qcom/sm6225/toss-front2/modem.mdt` |
| rmtfs | rootfs (`rmtfs.service`) | serves the modem's EFS partitions (`modemst1`, `modemst2`, `fsg`) through the rmtfs buffer, then starts the modem (`-s`) |
| tqftpserv | rootfs (`tqftpserv.service`) | serves `wlanmdsp.mbn` from the modem firmware's directory when the WLAN domain asks for it |
| PD mapper | kernel (`QCOM_PD_MAPPER`, `apply-pd-mapper-khaje.py`) | tells the modem and ath10k the domains and their services |
| ath10k | kernel | downloads the board data over QMI, then runs the WLAN host side |

The EFS partitions are device-unique and stay untouched: rmtfs runs with `-r`, which reads them into
memory once and keeps the modem's writes there, and `rmtfs.service` only lets it read block devices
(`DevicePolicy=closed`, `DeviceAllow=block-sd r`). The modem has no SIM and makes no data call; it only
hosts the WLAN domain.

| Firmware | Location | Source |
|---|---|---|
| `qcom/sm6225/toss-front2/modem.mdt`, `modem.bNN`, `wlanmdsp.mbn` | rootfs, local firmware | the device's `/vendor/firmware_mnt/image` (modem partition) |
| `ath10k/WCN3990/hw1.0/toss-front2/board-2.bin` | rootfs, local firmware | the device's `bdwlan.bin` (board id `0xff`) packed by `rootfs/scripts/ath10k-board2.py` |
| `ath10k/WCN3990/hw1.0/toss-front2/firmware-5.bin.zst` | rootfs | link to the `qrb4210` copy of Ubuntu `linux-firmware-qualcomm-wireless` |

The firmware reports chip id `0x150` and board id `0xff` (not programmed), as under the stock icnss
driver. ath10k reads `<firmware-name>/board-2.bin` before the generic `board-2.bin` and takes the entry
`bus=snoc,qmi-board-id=ff,qmi-chip-id=150,variant=Toss_Front2`; the generic file's fallback entry
`bus=snoc,qmi-board-id=ff` is another board's data and is not reached. The `qrb4210` `firmware-5.bin`
has the `single-chan-info-per-channel` feature of this firmware generation; without it, every scan logs
`chan info: invalid frequency 0`.

The MAC is `WIFI_ADDR` (`rootfs/config.sh`, a fixed locally administered address) in the DTB's
`local-mac-address`; the device's factory MAC in the persist partition is not used. The regulatory
domain is cfg80211's built-in world domain: cfg80211 is built in and asks for `regulatory.db` before
the root file system is mounted (`failed to load regulatory.db` in the log), so the image carries no
regulatory database.

ath10k warns once that `vdd-3.3-ch1` uses a dummy regulator: the WCN3988 has one transmit chain, and
the stock icnss node has no second chain supply either.

iwd (`iwd.service`) runs the station; systemd-networkd runs DHCP on `wlan0` (`30-wlan0.network`).
`iwctl station wlan0 scan`, `iwctl station wlan0 get-networks`, and `iwctl station wlan0 connect <SSID>`
(asks for the passphrase and keeps it in `/var/lib/iwd`, readable by root only).

## Audio

Khaje's ADSP runs AudioReach (SPF) and talks GPR on glink channel `adsp_apps`, as qcm6490 and sc8280xp
do; `sm6115.dtsi` describes bengal's APR services instead, so the board deletes its `apr` node and
puts a `gpr` node with q6apm and q6prm in its place. The DSP owns the LPASS clocks: the macros, the
LPASS pins and the SoundWire masters take theirs from q6prm. Of the LPASS hardware votes the khaje DSP
accepts only the codec (DCODEC) one, the vote stock makes; it answers the core (macro) vote with an error.

| Piece | Where | What it does |
|---|---|---|
| ADSP (`remoteproc_adsp`) | board DTS, `qcom_q6v5_pas` | boots the device's own signed ADSP image, `qcom/sm6225/toss-front2/adsp.mdt` |
| `tf2-adsp.service` | rootfs | starts the ADSP once the root filesystem is mounted (`qcom,khaje-adsp-pas` leaves it offline at boot) |
| PD mapper | kernel (`apply-pd-mapper-khaje.py`) | `msm/adsp/audio_pd` with service `avs/audio` |
| q6apm, q6prm | board DTS | graphs from the topology; LPASS clocks and votes |
| RX, TX, VA macros | board DTS | LPASS digital codec 2.1 (the VA macro reads the version from the hardware) |
| SoundWire RX, TX | board DTS | WCD9370 RX half (HPH, CLSH, COMP, LO, DSD ports; RX port parameters from the stock machine driver's `rx_frame_params_default`, the LO port that feeds AUX at sample interval 7) and TX half (ADC1 on master port 1, ADC2-3 on port 2) |
| WCD9370 | board DTS, `wcd937x` | AUX output to the speaker amplifier, ADC1 on AMIC1 (stock `speaker-mic` path), mic biases at 1.8 V |
| Speaker amplifier | board DTS, `aw8738` | four pulses on gpio107 when the AUX path powers up (stock mode), gpio107 low otherwise |
| Sound card | board DTS, `sc8280xp` (`qcom,khaje-sndcard`) | links RX codec DMA 0 and TX codec DMA 3 to the codecs |
| Topology | rootfs, `qcom/khaje/Toss-Front2-tplg.bin` | MultiMedia1 playback to RX codec DMA 0, MultiMedia2 capture from TX codec DMA 3, MultiMedia3 capture from SLIMbus 7 TX |
| Routing | rootfs, UCM `conf.d/khaje/khaje.conf` | alsactl sets the mixer paths when the card appears |

| Firmware | Location | Source |
|---|---|---|
| `qcom/sm6225/toss-front2/adsp.mdt`, `adsp.bNN` | rootfs, local firmware | the device's `/vendor/firmware_mnt/image` (ADSP.VT.5.4.3) |
| `qcom/khaje/Toss-Front2-tplg.bin` | rootfs | `rootfs/topology/Toss-Front2.m4`, built with the pinned audioreach-topology macros |

USB microphones, speakers and headsets use the USB audio class driver, which is built in. It registers before the
onboard card does; `snd_usb_audio.index=1,2,3,4` on the kernel command line gives the first four of them the cards 1 to
4 and keeps card 0 for the onboard one.

The macros and SoundWire masters have no power domains: they wait for q6prm's clocks, which appear only
once `tf2-adsp.service` has started the DSP, and a power domain would end that wait with the deferred
probe timeout. The WCD9370's `vdd-mic-bias` takes the dummy regulator (one warning at probe): the stock
codec node has no mic bias supply either.

The SoundWire controller's interrupt handler acts on a status change only when the status register
differs from the value it read while assigning device numbers, and a peripheral that settles at its
number during the probe raises no other. The patch reads the status once more after the enumeration
and hands it to the bus core; without it the WCD9370 halves stayed unattached until the controller's
first runtime resume, and the codec probe, which waits five seconds for the TX half, could time out.

PCM 0 plays to the speaker, PCM 1 records ADC1 (AMIC1), both 48 kHz S16_LE. No microphone answers on
this board: AMIC1-3 keep the same noise with their mic bias on or off, and the LPASS DMIC lines (LPI
gpio6-9) read a constant level, so PCM 1 records only the ADC's own noise. The speaker's
level is `RX_RX2 Digital Volume` (84 = 0 dB, 1 dB steps), 50 (-34 dB) on the first boot; alsactl keeps
what is set across reboots. The amplifier is strong and has no gain control: a tone at -18 dBFS after this
gain is very loud in a room. Stock keeps the control at 78 (-6 dB) and lowers the level before it, in
Android's stream volume and the DSP's volume and limiter modules; here nothing else attenuates, so the
control is the volume. alsactl applies the UCM fixed boot sequence before the stored state, so a rootfs
that already has `/var/lib/alsa/asound.state` keeps its stored `RX_RX2 Digital Volume`, `CLSH Switch`, `RX HPH
Mode` and `AUX_HPF Switch` until that file is removed. On such a rootfs
`sudo amixer -c0 cset name='RX_RX2 Digital Volume' 50 && sudo alsactl store` sets the first-boot level.

The amplifier's enable, gpio107, is an eGPIO pad: gpio98-112 can belong to the SoC's low-power island
instead of the TLMM. On these pins bit 11 of the TLMM control register reads 1, and bit 12 gives the pad to
the TLMM. ABL leaves bit 12 clear on gpio107 (control register `0xa01`). In that state the TLMM registers
take the amplifier's pulses and read them back, debugfs `gpio` of an unpatched `pinctrl-sm6115` shows the
stock state, and the pad does not move, so the speaker is silent while every register and GPIO matches
stock. The stock `pinctrl-khaje` sets the bit when it muxes a pin; `apply-tlmm-khaje.py` gives
`pinctrl-sm6115` the same two bits. gpio106 (camera LED) is the only other line this kernel requests whose
pad ABL leaves with the island; gpio103, 104, 105 and 108 come up with bit 12 set. A pad that the TLMM
does not own shows as `egpio` in debugfs `gpio`.

A 1 kHz then 2.5 kHz tone (1.5 s each) that reaches the DAC at -42 dBFS (file at -12 dBFS, `RX_RX2 Digital
Volume` 54) stands 13 to 33 dB above the neighbouring frequencies at a microphone next to the device. With
bit 12 cleared by hand it is not detected, and with the bit set again it returns (two rounds).

The same signal chain without the DSP's samples works too: with the stream playing zeros, `RX INT2_1 MIX1
INP1` on `DEC0` and `RX_RX2 Digital Volume` gated at about 1 Hz, the ADC's noise is heard at the gate's
rhythm, on stock (14 to 21 times the median envelope line, 1.5 with the input on `ZERO`) as here (14.7).
Turning only the AUX PA off and on during a silent stream gives no click on stock either, so a missing
click says nothing about the path.

What stock's audio HAL sends the ADSP for the same playback (GPR commands of both kernels, traced) differs
from q6apm and q6prm in these points; none of them decides whether the speaker plays:

| Command | Stock | This kernel |
|---|---|---|
| LPASS clocks for playback | TX core and NPL (`0x30c`, `0x30d`), 19.2 MHz | TX, RX and VA core and NPL (`0x307`, `0x308`, `0x30c`-`0x30f`), 19.2 MHz |
| DCODEC hardware vote | with an empty `0x0800131d` (vote against island), per stream | without it, held from the macros' probe |
| Codec DMA endpoint | RX 1, 1 channel, mask `0x1`, `PARAM_ID_HW_EP_DMA_DATA_ALIGN` 0 | RX 0, 2 channels, mask `0x3`, no data alignment |
| Stream | 24 bit in 32, 4 sub-graphs with volume, limiter and tuning modules, mixed to mono | S16_LE, 2 sub-graphs with volume, stereo |

The DSP refuses `PARAM_ID_HW_EP_DMA_DATA_ALIGN` on the TX codec DMA endpoint.

The stream start follows stock's order and register values (WCD9370, RX macro INT2, SoundWire ports,
amplifier pulses), with two differences left as mainline has them: the amplifier's pulses come 1 ms after
the AUX PA is on (stock: before the codec path powers up), and the SoundWire ports are enabled at the
link's prepare (stock: in the AUX PA's PRE_PMU). Two others are patched to the stock behaviour: class-H goes off
at the end of a stream (`wcd-clsh-v2.c`), and ports without a DT word length get no word length from the
SoundWire master (`soundwire/qcom.c`), nor does the WCD9370's LO port (`DP4_BlockCtrl1`, `wcd937x-sdw.c`);
the codec's RX DP5 and TX ports still get `0xff`.

The regmap debugfs files (`/sys/kernel/debug/regmap/*/registers`) are off limits on this board: reading
the RX macro, WCD9370 and LPASS audio CSR dumps during playback reset it. Single
WCD9370 and SoundWire registers are read through the SoundWire slave debugfs
(`/sys/kernel/debug/soundwire/master-*/sdw:*/{command,start_address,num_bytes,go,read_buffer}`).

## Camera

The two front cameras are the same GC05A2 module. Camera 0 (`qcom,cam-sensor0`) streams raw Bayer
through CSIPHY 0, CSID 0 and TFE 0's RDI 0 to `/dev/video0`, camera 1 (`qcom,cam-sensor1`) through
CSIPHY 1, CSID 1 and TFE 1's RDI 0 to `/dev/video4`: 2592x1944 SGRBG10 (10 bits per pixel, packed), two
lanes at 448 MHz, 30 fps each, both at once. The sensor driver is mainline `gc05a2`; the subdevices are
`gc05a2 1-0037` and `gc05a2 1-003f`. The TFEs' pixel paths are not used: frames are raw, and turning them
into a picture is up to the host or the offline ISP (below).

| Piece | Where | What it does |
|---|---|---|
| PM8008 L2, L4, L6, L7 | board DTS | the sensors' DVDD 1.2 V (shared), AVDD 2.8 V (L4 camera 0, L6 camera 1), DOVDD 1.8 V (shared) |
| AW95016 expanders | board DTS, `gpio-aw95016` | sensor STANDBY (lines 14 and 15 at 0x20 on CCI master 1) and CAM_CUSTOM1 (lines 1 and 8 behind i2c-gpio) |
| GCC GPLL9 | `apply-gcc-khaje.py` | the 24 MHz MCLK0 and MCLK1 (GPLL9 1440 MHz, main output /4, M/N 1/15) |
| CCI | board DTS | the sensors' I2C at 0x37 and 0x3f on master 0 |
| CSIPHY 0, 1 | `apply-camera-khaje.py` | D-PHY receivers with the stock v1.2.1 lane settings |
| CSID 0, 1, TFE 0, 1 | camss, qcm2290 tables | RDI 0 of each TFE writes the frames to memory |

Two khaje differences decide whether frames arrive. Khaje's GCC PLLs are Lucid (GPLL9 Zonda), not
the types `gcc-sm6115` describes: GPLL9 did not lock, so the sensor had no clock and its probe failed,
and setting the CSIPHY clock rate wrote GPLL0 through another PLL type's register map and reset the
whole SoC. The CSIPHYs are an older revision (stock `qcom,csiphy-v1.2.1`) than qcm2290's; with
qcm2290's lane settings the PHY passed nothing and the CSID counted no packet.

Both sensors are mounted 90 degrees rolled (stock `sensor-position-roll = <90>`): a frame shows the scene
turned by a quarter. The `galaxycore,gc05a2` binding has no `rotation` property, so the DTS does not
carry it, and the sensor subdevice has no `rotation` control.

Capture (`ubuntu` may open the cameras, through the group `video`):

```bash
media=$(for m in /dev/media*; do media-ctl -d $m -p | grep -q msm_csiphy0 && echo $m; done)
media-ctl -d $media -r
media-ctl -d $media -l '"msm_csiphy0":1->"msm_csid0":0[1]'
media-ctl -d $media -l '"msm_csid0":1->"msm_vfe0_rdi0":0[1]'
for e in '"gc05a2 1-0037":0' '"msm_csiphy0":0' '"msm_csid0":0' '"msm_vfe0_rdi0":0'; do
  media-ctl -d $media -V "$e[fmt:SGRBG10_1X10/2592x1944]"
done
v4l2-ctl -d /dev/video0 --set-fmt-video=width=2592,height=1944,pixelformat=pgAA
v4l2-ctl -d /dev/video0 --stream-mmap --stream-count=10 --stream-to=frames.raw
```

Camera 1 takes the same steps with `msm_csiphy1`, `msm_csid1`, `msm_vfe1_rdi0`, `gc05a2 1-003f` and
`/dev/video4`; the two pipelines run together.

Each frame is 6298560 bytes (3240 bytes per line). Exposure, analogue gain and vertical blanking are
controls of the sensor subdevice (`v4l2-ctl -d /dev/v4l-subdevN -l`; `vertical_blanking` first, since it
sets the exposure limit); the defaults (33 ms, 1x) suit daylight, a dim room needs about 64 ms and 4x
(`vertical_blanking=2000`, `exposure=3900`, `analogue_gain=4096`, 15 fps). `test_pattern=2` sends colour
bars. A 10 s stream of both cameras at once at the defaults runs at 30.09 fps on each with no sequence
gap.

### Offline ISP (OPE)

`isp@5c42000` is the SoC's offline processing engine: it reads a packed Bayer frame from memory and writes
YUV (NV12, NV16, NV24 or grey) back, scaled down if asked. White balance with the black level, a colour
matrix, gamma curves and the RGB to YUV matrix are set per frame through a parameter buffer
(`linux/media/qcom/camss-config.h`); the demosaic has fixed settings. The driver has no lens shading
correction (the corners of the picture are darker), no noise reduction or sharpening, and no statistics output:
exposure and white balance have to be measured on the raw frame by the CPU. It is version 14 of a series under
review on linux-media, so its nodes and its parameter format can still change upstream.

At boot the driver binds without touching the hardware, so that a boot does not depend on it and
`/dev/video0`, `/dev/video4` and `/dev/media0` stay the cameras'. It starts when armed and bound again:

```bash
echo 1 | sudo tee /sys/module/qcom_camss_ope/parameters/armed
echo 'module qcom_camss_ope +p' | sudo tee /proc/dynamic_debug/control    # its debug messages, optional
echo 5c42000.isp | sudo tee /sys/bus/platform/drivers/qcom-camss-ope/unbind
echo 5c42000.isp | sudo tee /sys/bus/platform/drivers/qcom-camss-ope/bind
```

It then adds a media device, `/dev/media1`, with `ope_input`, `ope_params` and `ope_disp_output` (video nodes),
`ope_proc` and `ope_disp` (subdevices). Whatever sets the cameras' routes should pick the media device by its driver
name (`qcom-camss`) and not by number. `../tools/ope-frame.py` runs one frame through it on the device. With `--camera`
nothing else may hold the cameras open, and it sets the cameras' routes itself:

```bash
python3 ope-frame.py --camera 0 --save-raw frame.raw --out frame.png
python3 ope-frame.py --raw frame.raw --size 648x486 --out small.png
python3 ope-frame.py --raw frame.raw --cpu --out reference.png      # the same steps on the CPU, half size
python3 ope-frame.py --stream 300 --camera both --size 648x486 --out last.png
```

`--stream` runs the frames of one or both cameras through the OPE in the cameras' own buffers and prints the
frame rate, the lost frames and the time per frame. It sets exposure, gain and white balance itself, from about
10000 pixel blocks of every fourth raw frame (`auto_adjust()`). `--nv12 -` gives a live picture on another
machine (the head of `ope-frame.py` has the command).

The OPE works in vertical stripes of at most 336 input pixels. `../patch/ope/split.h` cuts them where a whole
output pixel falls on an input position the OPE can start at (every fourth pixel); 2592 to 1296, 648 or 324 has such
places for every stripe. At other widths a stripe can start up to four input pixels early, and the driver gives the
scalers that offset as their start phase.

| Clock | Rate while frames run | VDD_CX |
|---|---|---|
| OPE core (GPLL8) | 200, 266.6 or 480 MHz, from the frame size and rate the user sets (`VIDIOC_S_PARM`, 60 fps without it) | `svs`, `svs_plus`, `nom` |
| camera AXI (shared with the raw streams) | at least 150 MHz | part of the vote above |
| OPE AHB | 171.4 MHz | part of the vote above |

Time per 2592x1944 frame, NV12 at full size, from 120 frames of one camera at 30 fps without a copy:

| `--fps` (each camera's rate times the cameras) | OPE core | In the OPE, median (95 %) | Camera timestamp to result, median |
|---|---|---|---|
| up to 30 | 200 MHz | 27.4 ms (33.1 ms) | 36.6 ms |
| 31 to 40 | 266.6 MHz | 20.3 ms (23.8 ms) | 24.0 ms |
| 41 and more | 480 MHz | 11.6 ms (13.3 ms) | 16.2 ms |

Two cameras at 30 fps each need 480 MHz: 600 frames at full size and 1200 at 648x486 come out at 30 fps per camera
without a lost frame. The picture is upside down as the device stands; the OPE does not turn it.

SM6115's clock table would take the OPE's highest rate from GPLL9, whose rate change would shift the MCLK of
running sensors; khaje's stock table uses GPLL8 only.

libcamera is not in the image: Ubuntu 24.04's 0.2 has no software ISP, so it would add no processed
image over the raw stream. Not brought up: the modules' EEPROMs and the flash.

## Keys, control lines, UARTs

| Input device | Source | Keys |
|---|---|---|
| `pm8941_pwrkey` | PM6125 PON KPDPWR | `KEY_POWER` |
| `pm8941_resin` | PM6125 PON RESIN | `KEY_VOLUMEDOWN` (stock `pon_2`) |
| `gpio-keys` | the SP's `sp_alarm_ap` (gpio0) and `sp_buzz_ap` (gpio4), active low | 249, 250 (no name in `input-event-codes.h`) |

`evtest` (`sudo apt install evtest`) lists them; `sudo evtest --query /dev/input/eventN EV_KEY 249` exits 10 while the line is
asserted. The PON driver sets the PMIC's PS_HOLD reset type on the way down (hard reset for a restart,
shutdown for a power-off), as upstream boards do. The PON's own reboot-mode keeps `bootloader` and
`recovery` in a PMIC register that a hard reset keeps. ABL reads that register: a restart with the argument
`bootloader` stops in fastboot (`tf2-reboot -f bootloader` in the rescue, through `tf2-reboot-arg`). It ignores
the IMEM restart reason.

The TLMM lines carry the stock DT's names (`gpioinfo`). The control lines start in the state the stock
kernel leaves them in after boot (debugfs `gpio` of the stock system), with its drive strengths and pulls:

| Line | Pin | State | Userspace |
|---|---|---|---|
| `rs232-pwr` | gpio52 | high (RS-232 transceiver on) | free (`sudo gpioset --mode=exit gpiochip0 52=0`) |
| `pmt-pwr-en` | gpio108 | high | free |
| `dongleio1`, `dongleio2` | gpio24, gpio27 | inputs, pulled up | free |
| `hub-en` | gpio14 | high (USB2514 hub and LAN on) | hog |
| `donglevbus` | AW95016 ex3 line 11 | high | hog |
| `ap-sp-rst-n`, `ap-sp-wake-n`, `up-vdd-en` | gpio1, gpio5, gpio44 | high (SP out of reset, awake, powered) | hogs: nothing in userspace can request them |

The AW95016 at 0x20 on QUP SE2 (stock `aw95016-ex2`) has no consumer in the stock DT; its lines stay
inputs. The expanders' interrupt outputs (gpio66, 67, 93) are not used.

The three 2-wire UARTs have no role in the stock DT. SE0 (gpio2/3, `ttyHS2`) sits among the secure
processor's lines (gpio0, 1, 4, 5) and is the SP's port. One of SE5 (gpio16/17, `ttyHS3`) and SE1
(gpio69/70, `ttyHS4`) is the RS-232 port; the stock DT, its pin states and the vendor partition do not
say which, and the pads do not either: with the ports closed (gpio, pulled down) every pad of SE0, SE1
and SE5 reads high with `rs232-pwr` high and low alike (three cycles), so none of the receiver outputs
follows the transceiver's supply. With nothing attached no bytes arrive on any of the three at 9600 to
921600 baud. A loopback jumper between TX and RX (DB9 pins 2 and 3) of the RS-232 connector tells them
apart; it sends 8 bytes on both candidates:

```bash
for t in /dev/ttyHS3 /dev/ttyHS4; do stty -F $t 115200 raw -echo; (sleep 0.5; printf tf2-loop > $t) & timeout 2 head -c 8 $t | grep -q tf2-loop && echo "$t: loopback OK" || echo "$t: nothing back"; wait; done
```

## Swap

The board has 2.7 GB of RAM and no swap on the UFS. zram is built in with the zstd backend and zstd as its
default compressor (`ZRAM`, `ZRAM_BACKEND_ZSTD`, `ZRAM_DEF_COMP_ZSTD`, with zsmalloc); the rootfs's
systemd-zram-generator makes `/dev/zram0` a swap device of half the RAM at every boot (`rootfs/README.md`).
