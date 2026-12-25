# Linux for the Toss Front 2

The Toss Front 2 is a counter-top payment terminal: a 7" 800x1280 touch panel on a Quectel module with
the Qualcomm SM6225 ("khaje"), UFS storage, a WCN3988 Wi-Fi and Bluetooth chip, a USB hub with an
AX88772E Ethernet adapter, two front cameras, a speaker, and a separate secure processor that handles
the payments. This repository replaces its Android system with mainline Linux and Ubuntu:

- a Linux 6.18 LTS kernel from kernel.org with the board's device tree and the driver patches it
  needs (`lts/`, `patch/`), built into Android boot images for the bootloader's A/B slots;
- a small initramfs that starts Ubuntu from the `userdata` partition, or a rescue shell reachable over
  the micro-USB link or the LAN when there is nothing to start;
- slot a for Ubuntu and slot b for a rescue the bootloader falls back to when a new kernel fails;
- a base Ubuntu 24.04 arm64 image with ssh, networking, GPU and audio userspace, swap in compressed RAM (zram) and ROS 2 Jazzy `ros-base`, built
  from scratch in Docker; it shows nothing on the panel by itself;
- scripts that flash the kernel over the network with a trial boot, install the image, switch slots and
  recover.

**Unofficial.** This project is not affiliated with or endorsed by Toss or the device's manufacturer.
Flashing replaces the stock system and can leave the device unable to boot; some states are recovered
only through Qualcomm's emergency download mode (EDL). Everything here comes without any warranty
(see [LICENSE](LICENSE)): you use it at your own risk.

## Hardware support

| Part | State | Notes |
|---|---|---|
| CPU, cpufreq, idle states, thermal throttling | works | |
| UFS storage | works | |
| Panel, backlight, touch | works | |
| Status LEDs | works | green: Ubuntu up; yellow with green blinking: initramfs or rescue; red: kernel panic |
| GPU (Adreno 610, Mesa freedreno) | works | needs the device's own zap shader (firmware) |
| USB: gadget on micro-USB, host with hub and Ethernet | works | the micro-USB cable decides: in, the device is a USB network adapter; out, the hub and the LAN port run |
| Wi-Fi (WCN3988, ath10k) | works | needs the device's modem image, WLAN firmware and board data |
| Bluetooth (WCN3988, hci_qca) | works | a headset's microphone is ALSA PCM 2, 8 kHz (`lts/README.md`); no playback over the hands-free link |
| Speaker | works | needs the device's ADSP image; the amplifier has no gain control, keep the volume low |
| Microphones | not yet | no microphone answers on the analogue or digital inputs; capture records only the ADC's noise |
| USB audio devices | works | |
| Front cameras (2x GC05A2) | partly | raw Bayer frames at 2592x1944, 30 fps each; no libcamera, no image processing in the pipeline |
| Offline ISP (OPE) | partly | a driver still under review upstream, armed by hand; no lens shading, noise reduction or statistics |
| Power key, volume-down (RESIN) | works | a short press of the power key is ignored, a long press powers off |
| Board control lines, GPIO expanders | works | named lines for libgpiod |
| UARTs (RS-232 port) | partly | which of two UARTs is the RS-232 port is not known; `lts/README.md` has the loopback test |
| Modem | partly | runs only as the host of the Wi-Fi firmware; no SIM, no data |
| Watchdog, A/B fallback | works | |
| CDSP, crypto engine, PMIC GPIOs, ADC and temperature alarm, camera EEPROMs and flash | not yet | |
| Secure processor | not touched | its lines are held as the stock system leaves them |

The details, with the evidence for each block, are in [lts/README.md](lts/README.md).

## Prerequisites

- A Toss Front 2 and a micro-USB cable that carries data.
- A Mac with Apple silicon, Docker Desktop, git and Python 3; the scripts use macOS commands. Flashing a kernel
  also works from a Linux host with NetworkManager ([manual, step 1](docs/manual.md#1-host-tools)).
- A stock version the unlock works on: 1.603.10 and 1.607.1 are tested, versions from 1.609.1 on are
  reported not to work.
- An EDL client for Qualcomm devices and a firehose loader for this device, to read the stock partitions,
  to unlock and for the recoveries that need EDL. The loader is a vendor-signed binary that you obtain yourself
  ([manual, step 2](docs/manual.md#2-host-directory)).
- The device's own firmware and stock images, in a directory on the Mac. They are signed for the device and
  are not part of this repository.

## Quick path

Every step, with what it writes, what you should see and what to do when it fails, is in
[docs/manual.md](docs/manual.md).

| | Command | Writes |
|---|---|---|
| Save the partitions the install overwrites | EDL ([step 3](docs/manual.md#3-edl-and-the-files-later-steps-need)) | nothing |
| Build the kernel | `docker build -t tf2-build docker && ./build-lts.sh` | nothing |
| Build the root filesystem | `rootfs/build.sh && rootfs/check.sh` | nothing |
| Unlock | EDL ([step 7](docs/manual.md#7-unlock)) | `smraw` |
| First flash of slot a | [step 8](docs/manual.md#8-first-flash-of-slot-a) | `vbmeta_a`, `boot_a`, `vendor_boot_a`, the active slot (GPT, UFS boot LUN) |
| Save the GPT | `python3 slot-mark.py dump` | nothing |
| Install Ubuntu | `./install-rootfs.sh` | `userdata` |
| Start it, log in | `./tsh.sh 'tf2-reboot -f'`, `ssh ubuntu@172.16.42.1` | nothing |
| Rescue on slot b | `./slot-b.sh write --images out-lts` | slot b |
| Update the kernel | `./flash-lan.sh --images out-lts` | `boot_a`, `vendor_boot_a` |

## Safety rules

- **Never write** `persist`, the modem's EFS partitions (`modemst1`, `modemst2`, `fsg`, `fsc`) or the firmware
  partitions (`modem_*`, `dsp_*`, `tz_*`, `hyp_*`, `rpm_*`, `abl_*`, `devcfg_*`, `keymaster_*` and the other
  bootloader and firmware images). They
  are unique to the device or signed for it, and no build of this repository can recreate them. The
  image's `rmtfs` reads the EFS partitions into memory and never writes them back.
- **Never read** `/sys/kernel/debug/regmap/*/registers`. Reading these dumps resets the board.
- **Leave the secure processor alone.** Do not open its UART (`/dev/ttyHS2`, gpio2/3) and do not drive
  its reset, wake and power lines (`ap-sp-rst-n` gpio1, `ap-sp-wake-n` gpio5, `up-vdd-en` gpio44); the
  device tree holds them as the stock system leaves them.
- **Save what the install overwrites first** ([step 3](docs/manual.md#3-edl-and-the-files-later-steps-need)), check
  it and keep it. A full backup and the way back to the stock system are outside the manual.
- The rescue shell is a root shell **without a password** (telnet, port 23) on the micro-USB link and
  on the LAN. Keep a device in the rescue on a network you trust.

## Repository layout

| Path | Content |
|---|---|
| [`lts/`](lts/README.md) | the LTS kernel: version pin, board DTS, kernel options; its README describes every board block |
| `patch/` | the kernel patches, applied by `lts/fetch-kernel.sh` |
| `build-lts.sh`, `build.sh` | kernel, DTB, initramfs and boot images into `out-lts/` (`build.sh` without an argument builds an older 6.1 fork) |
| `docker/` | the `tf2-build` image the kernel build and the tests use |
| `init`, `tf2-root`, `tf2-reboot`, `tf2-wdt-release`, `tf2-reboot-arg.c` | the initramfs and its rescue |
| `flash-lan.sh`, `install-rootfs.sh`, `slot-b.sh`, `slot-mark.py`, `gptab.py`, `lib/` | flashing, installing, A/B slots, over the network |
| `tsh.sh` | one command to the rescue shell |
| [`rootfs/`](rootfs/README.md) | the Ubuntu image: settings (`config.sh`), build, offline checks, files copied into it |
| `tools/` | host tools the manual uses (`pyfastboot.py`, `dtbo-img.py`, `smraw-debug.py`) and `ope-frame.py`, which runs on the device |
| `tests/` | offline tests: `python3 -m unittest discover -s tests` |
| [`docs/manual.md`](docs/manual.md) | the installation manual |

## Licence

GPL-2.0-only ([LICENSE](LICENSE)); files that come from elsewhere keep their own terms, listed in
[NOTICE](NOTICE).
