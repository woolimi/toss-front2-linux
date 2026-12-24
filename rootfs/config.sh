# SPDX-License-Identifier: GPL-2.0-only
# Settings for the Toss Front 2 root filesystem and for reaching the device (sourced by build.sh,
# build-lts.sh, mkimage.sh, check.sh, slot-mark.py, the tests and lib/tf2-net.sh, which flash-lan.sh,
# install-rootfs.sh and slot-b.sh source).
# One place for every name, version, address and size knob.

SUITE=noble
MIRROR=http://ports.ubuntu.com/ubuntu-ports
COMPONENTS="main restricted universe multiverse"

# ROS 2 apt source package (ros-infrastructure/ros-apt-source); pinned by version and sha256
ROS_DISTRO=jazzy
ROS_APT_SOURCE_VERSION=1.3.0
ROS_APT_SOURCE_URL=https://github.com/ros-infrastructure/ros-apt-source/releases/download/$ROS_APT_SOURCE_VERSION/ros2-apt-source_$ROS_APT_SOURCE_VERSION.${SUITE}_all.deb
ROS_APT_SOURCE_SHA256=f31d84adf5054c7d60ded0e82c0f776a77ea33af53d08f40b9ad7c94cca55296
ROS_PACKAGES="ros-$ROS_DISTRO-ros-base"

# AudioReach topology macros (linux-msm/audioreach-topology), pinned by commit and sha256: mkimage.sh
# builds the sound card's topology (topology/Toss-Front2.m4) with them into
# /lib/firmware/$TOPOLOGY_FIRMWARE, where q6apm loads it (qcom/<card driver>/<card model>-tplg.bin)
AUDIOREACH_TOPOLOGY_COMMIT=592149f12d1606ba905f4a70dfa4d436c3aac160
AUDIOREACH_TOPOLOGY_URL=https://codeload.github.com/linux-msm/audioreach-topology/tar.gz/$AUDIOREACH_TOPOLOGY_COMMIT
AUDIOREACH_TOPOLOGY_SHA256=75c497d5671adbd55be69602c25dd0727f697352707780100448f50c663180e0
TOPOLOGY_FIRMWARE=qcom/khaje/Toss-Front2-tplg.bin

# Files on the Mac that stay out of git: the device's own firmware and stock images, GPT backups and the
# EDL client (docs/manual.md, "Host directory")
HOST_DIR=$HOME/tossfront2
# The stock dtbo of slot b, first entry (build-lts.sh: ABL applies it on top of the board DTB, which must take it)
STOCK_DTBO=$HOST_DIR/stock/dtbo_b_00.dtb
STOCK_DTBO_SHA256=23f0223cae061f6b2c4c86a1f1ffab3d4c34f4a01bee929ce090972300889bb3
# The stock device tree as the running stock kernel shows it (dtc -I fs /proc/device-tree); tests compare the
# board DTS with it and skip those checks without it
STOCK_FDT=$HOST_DIR/stock/live_fdt.dts
# slot-mark.py dump writes the GPT areas of the boot LUN here, one directory per dump
GPT_DUMP_DIR=$HOST_DIR/gpt-backup
# The EDL client (edl/) and its Python (edl/.venv/bin/python), which has the pyusb that tools/pyfastboot.py needs
TOOLS_DIR=$HOST_DIR

TF2_HOSTNAME=tossfront2
TF2_USER=ubuntu
FS_LABEL=tf2root
DATA_LABEL=tf2data             # ext4 on the partition named super, mounted at /data (rootfs/README.md)
TARGET_PARTNAME=userdata
SSH_PUBKEY=$HOME/.ssh/id_ed25519.pub   # read on the Mac at build time, never stored in the repo

# Reaching the device from the host, a Mac or a Linux machine (lib/tf2-net.sh)
# The MAC of the device's onboard Ethernet adapter (AX88772E), as `ip link show eth0` prints it on the device,
# lowercase. With it the scripts also find the device on the host's LANs; empty: the micro-USB link only.
LAN_MAC=
USB_IP=172.16.42.1             # the device on the micro-USB NCM link (the host is 172.16.42.2)
TELNET_PORT=23                 # busybox telnetd in the rescue environment (init: telnetd -p 23)
# Fixed MACs of the NCM gadget (locally administered), the same in rescue and in the rootfs: macOS sets
# up a network interface for a MAC it has not seen before only while the Mac is unlocked, so a random
# MAC per boot loses the link whenever the Mac is locked. build.sh and mkimage.sh copy these two lines
# to /etc/tf2-usb.conf in the initramfs and the image (with USB_BCD_DEVICE below).
USB_HOST_ADDR=02:74:66:32:00:01   # the host's end of the link
USB_DEV_ADDR=02:74:66:32:00:02    # the device's usb0
# Fixed bcdDevice of the gadget (configfs defaults it to the kernel version, 0x0601 or 0x0618): macOS
# with "Ask for New Accessories" treats a device whose bcdDevice changed as a new accessory and ignores
# it while the Mac is locked. It asks once for a new device; a changed
# value makes it ask again. Written next to the MACs into /etc/tf2-usb.conf.
USB_BCD_DEVICE=0x0618
# Bluetooth public address (locally administered, fixed). The NVM file holds only a default address
# that hci_qca refuses, so without an address the controller stays unconfigured; build.sh writes this
# one into the board DTB's local-bd-address and the kernel sets it at the chip's setup. The device's
# own address stays in its persist partition, which the port does not read.
BT_ADDR=02:74:66:32:00:03
# Wi-Fi MAC (locally administered, fixed), written by build.sh into the DTB's local-mac-address the same
# way; without it ath10k takes the firmware's default address. The device's own MAC stays in persist.
WIFI_ADDR=02:74:66:32:00:04

# Base packages on top of mmdebstrap's minbase. No kernel, no modules, no initramfs-tools or
# bootloader: the kernel and its drivers live in boot_a/vendor_boot_a.
PACKAGES="apt systemd systemd-sysv systemd-resolved systemd-timesyncd udev dbus libpam-systemd libnss-systemd
  sudo openssh-server avahi-daemon libnss-mdns
  iproute2 iputils-ping netbase ca-certificates curl ethtool usbutils
  e2fsprogs procps psmisc less nano vim-tiny bash-completion htop file tzdata"
# GPU userspace: Mesa (freedreno, EGL, GLES, GBM) and the A610's SQE microcode (a630_sqe.fw.zst; the kernel
# reads zstd firmware)
GPU_PACKAGES="libgl1-mesa-dri libegl1 libegl-mesa0 libgles2 libgbm1 linux-firmware-qualcomm-graphics"
PACKAGES="$PACKAGES $GPU_PACKAGES"
# Bluetooth: BlueZ (bluetoothd, bluetoothctl, btmgmt) and the WCN3988's rampatch and NVM
# (qca/apbtfw*.tlv.zst, qca/apnv*.bin.zst of linux-firmware-qualcomm-wireless)
BT_PACKAGES="bluez linux-firmware-qualcomm-wireless"
PACKAGES="$PACKAGES $BT_PACKAGES"
# Wi-Fi: iwd (station, WPA2/WPA3; systemd-networkd does DHCP on wlan0), the modem's file services
# (rmtfs: its EFS partitions, read-only; tqftpserv: wlanmdsp.mbn).
# ath10k's firmware-5.bin comes with linux-firmware-qualcomm-wireless above (the overlay links the
# board's directory to its qrb4210 copy).
WIFI_PACKAGES="iwd rmtfs tqftpserv"
PACKAGES="$PACKAGES $WIFI_PACKAGES"
# Audio: ALSA (aplay, arecord, amixer, alsactl, which applies the card's boot routing from the
# overlay's UCM profile when the card appears) and the UCM tree that profile sits in
AUDIO_PACKAGES="alsa-utils alsa-ucm-conf"
PACKAGES="$PACKAGES $AUDIO_PACKAGES"
# Camera: media-ctl (links and formats of the CAMSS pipeline) and v4l2-ctl (raw frame capture)
CAMERA_PACKAGES="v4l-utils"
PACKAGES="$PACKAGES $CAMERA_PACKAGES"
# Board peripherals: libgpiod's tools (gpioinfo, gpioget, gpioset on the named TLMM and expander lines)
PERIPH_PACKAGES="gpiod"
PACKAGES="$PACKAGES $PERIPH_PACKAGES"
# Memory: swap in compressed RAM (systemd-zram-generator, universe; overlay's zram-generator.conf.d), no swap
# file on the disk
MEMORY_PACKAGES="systemd-zram-generator"
PACKAGES="$PACKAGES $MEMORY_PACKAGES"
# packages that must not end up in the image (glob patterns for dpkg-query); the linux-firmware
# metapackage would pull every vendor's firmware, linux-firmware-qualcomm-graphics and -wireless above
# are the GPU, Bluetooth and Wi-Fi parts
FORBIDDEN_PACKAGES="linux-image-* linux-modules-* linux-headers-* linux-firmware initramfs-tools* dracut* grub* flash-kernel u-boot* snapd"

# Local firmware: a directory on the Mac, outside the repo, laid out like /lib/firmware and copied there
# in the image. It holds what no package has, all of it the device's own: the GPU zap shader signed for
# this device (qcom/sm6225/toss-front2/a610_zap.{mdt,b00,b01,b02}, from /vendor/firmware), the modem
# image and the WLAN firmware it loads (qcom/sm6225/toss-front2/modem.{mdt,bNN}, wlanmdsp.mbn, from
# /vendor/firmware_mnt/image), the audio DSP image (qcom/sm6225/toss-front2/adsp.{mdt,bNN}, from
# /vendor/firmware_mnt/image) and the Wi-Fi board data (its bdwlan.bin packed by
# scripts/ath10k-board2.py into ath10k/WCN3990/hw1.0/toss-front2/board-2.bin). Vendor blobs never go
# into git. Without the directory the image builds without them (and the GPU, modem, Wi-Fi and audio
# do not start).
FIRMWARE_DIR=$HOST_DIR/firmware

# Image naming and sizing
BUILDER_IMAGE=tf2-rootfs-builder
BUILD_CONTAINER=tf2-rootfs-build
CHECK_CONTAINER=tf2-rootfs-check
OUT_DIR=out/rootfs                 # relative to the repo root
IMAGE_NAME=tf2root.img
FREE_PERCENT=10                    # free space left in the image above its content
INODE_RATIO=16384                  # bytes per inode unless the tree needs more inodes
INSTALL_PORT=5002                  # nc port on the device for install-rootfs.sh
