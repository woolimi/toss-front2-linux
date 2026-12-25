#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Runs inside tf2-rootfs-builder (privileged): offline checks of /out/$IMAGE_NAME without the device.
# Mounts the image read-only and checks the units, sshd, sudo, the ROS environment and the boot setup.
set -uo pipefail
. /tf2/rootfs/config.sh
IMG=/out/$IMAGE_NAME
M=/mnt/root
fails=0
pass() { echo "PASS $1"; }
fail() { echo "FAIL $1${2:+: $2}"; fails=$((fails + 1)); }
check() { local name=$1; shift; local out; if out=$("$@" 2>&1); then pass "$name"; else fail "$name" "$(echo "$out" | tail -5)"; fi; }
inroot() { chroot "$M" "$@"; }

[ -f "$IMG" ] || { echo "FAIL no image $IMG"; exit 1; }
check "e2fsck -fn clean" e2fsck -fn "$IMG"
check "label $FS_LABEL" test "$(e2label "$IMG")" = "$FS_LABEL"
check "size multiple of 4 MiB" test $(( $(stat -c %s "$IMG") % (4 << 20) )) = 0
# features ext4 on Linux 6.1 mounts read-write (orphan_file needs 5.15, metadata_csum_seed 4.4)
ok6_1="has_journal ext_attr resize_inode dir_index filetype extent 64bit flex_bg sparse_super large_file huge_file dir_nlink extra_isize metadata_csum metadata_csum_seed orphan_file"
feat=$(dumpe2fs -h "$IMG" 2>/dev/null | sed -n 's/^Filesystem features: *//p')
bad=$(for f in $feat; do case " $ok6_1 " in *" $f "*) ;; *) echo "$f";; esac; done)
check "ext4 features within the 6.1 set ($feat)" test -z "$bad"

mkdir -p $M
mount -o loop,ro,noload "$IMG" $M || { echo "FAIL mount the image"; exit 1; }
for d in proc sys dev; do mount --rbind /$d $M/$d; done
mount -t tmpfs tmpfs $M/tmp; mount -t tmpfs tmpfs $M/run
cleanup() { umount -R $M 2>/dev/null || umount -lR $M; }
trap cleanup EXIT
pass "image mounts read-only"

# no kernel side in the image
check "no kernel modules" test -z "$(ls -A $M/lib/modules 2>/dev/null)"
inst=$(chroot $M dpkg-query -W -f='${Package} ${db:Status-Abbrev}\n' $FORBIDDEN_PACKAGES 2>/dev/null | awk '$2 ~ /^i/')
check "no kernel/initramfs/bootloader packages" test -z "$inst"

# identity, boot setup
check "hostname $TF2_HOSTNAME" test "$(cat $M/etc/hostname)" = "$TF2_HOSTNAME"
check "fstab root by label with growfs" grep -qE "^LABEL=$FS_LABEL +/ +ext4 +[^ ]*x-systemd.growfs" $M/etc/fstab
check "fstab /data by label, boots without it" grep -qE "^LABEL=$DATA_LABEL +/data +ext4 +[^ ]*nofail" $M/etc/fstab
gen=$M/tmp/gen; mkdir -p $gen
inroot env SYSTEMD_IN_INITRD=0 /usr/lib/systemd/system-generators/systemd-fstab-generator /tmp/gen /tmp/gen /tmp/gen >/dev/null 2>&1
check "fstab generator hooks up systemd-growfs-root" test -L $gen/-.mount.wants/systemd-growfs-root.service
check "fstab generator makes data.mount, not required by local-fs" sh -c "test -f $gen/data.mount && test ! -e $gen/local-fs.target.requires/data.mount"
for d in dev proc sys; do check "/$d is a directory (initramfs moves its mount there)" test -d $M/$d -a ! -L $M/$d; done
check "/sbin/init -> systemd" test "$(inroot readlink -f /sbin/init)" = /usr/lib/systemd/systemd
check "/sbin/init executable from the initramfs (relative links)" test -x $M/sbin/init
check "init's check: chroot test -x /sbin/init" inroot test -x /sbin/init
check "sudo finds tf2-rescue (secure_path)" sh -c "chroot $M sudo -u root sh -c 'command -v tf2-rescue' | grep -qx /usr/local/sbin/tf2-rescue"
check "networkd eth0 DHCP client id = MAC (as udhcpc)" grep -qx 'ClientIdentifier=mac' $M/etc/systemd/network/20-eth0.network
check "machine-id empty (generated on first boot)" test ! -s $M/etc/machine-id
check "no ssh host keys in the image" test -z "$(ls $M/etc/ssh/ssh_host_* 2>/dev/null)"
check "/etc/build-stamp -> /run/tf2-build-stamp" test "$(readlink $M/etc/build-stamp)" = /run/tf2-build-stamp
echo "console=tty0 tf2.build=20261220T010203Z quiet" > $M/tmp/cmdline
sed 's#/proc/cmdline#/tmp/cmdline#; s#/run/tf2-build-stamp#/tmp/stamp#' $M/usr/local/sbin/tf2-build-stamp > $M/tmp/bs.sh
inroot sh /tmp/bs.sh
check "tf2-build-stamp parses tf2.build=" test "$(cat $M/tmp/stamp)" = 20261220T010203Z
# tf2-cpufreq against a fake cpufreq tree: two policies booted with userspace
cf=$M/tmp/cpufreq; mkdir -p $cf/policy0 $cf/policy4
for p in policy0 policy4; do echo userspace > $cf/$p/scaling_governor; done
sed 's#/sys/devices/system/cpu/cpufreq#/tmp/cpufreq#' $M/usr/local/sbin/tf2-cpufreq > $M/tmp/cf.sh
check "tf2-cpufreq selects schedutil on every policy" sh -c "chroot $M sh /tmp/cf.sh && test \"\$(cat $cf/policy0/scaling_governor $cf/policy4/scaling_governor | tr '\n' ' ')\" = 'schedutil schedutil '"
# a policy whose write does not stick: the copy writes beside policy4's scaling_governor
echo userspace > $cf/policy4/scaling_governor
sed 's|echo schedutil > "$p/scaling_governor"|echo schedutil > "$p/scaling_governor$([ ${p##*/} = policy4 ] \&\& echo .x)"|' $M/tmp/cf.sh > $M/tmp/cf-rej.sh
check "tf2-cpufreq fails when a policy does not take schedutil" sh -c "! chroot $M sh /tmp/cf-rej.sh 2>$M/tmp/cf.err && grep -q 'policy4 did not take schedutil' $M/tmp/cf.err"
rm -rf $cf/policy*
check "tf2-cpufreq fails without a cpufreq policy" sh -c "! chroot $M sh /tmp/cf.sh"
check "/etc/tf2-usb.conf has the fixed NCM MACs and bcdDevice" test "$(cat $M/etc/tf2-usb.conf)" = "$(printf 'USB_HOST_ADDR=%s\nUSB_DEV_ADDR=%s\nUSB_BCD_DEVICE=%s' "$USB_HOST_ADDR" "$USB_DEV_ADDR" "$USB_BCD_DEVICE")"
check "RebootWatchdogSec set for systemd-shutdown" test "$(inroot systemd-analyze cat-config systemd/system.conf | sed -n 's/^RebootWatchdogSec=//p' | tail -1)" = 30s
check "logind ignores a short power key press and powers off on a long one" test "$(inroot systemd-analyze cat-config systemd/logind.conf | sed -n 's/^HandlePowerKey=//p;s/^HandlePowerKeyLongPress=/L:/p' | tail -2 | tr '\n' ' ')" = "ignore L:poweroff "
check "systemd knows HandlePowerKeyLongPress (254+)" test "$(inroot systemctl --version | sed -n '1s/^systemd \([0-9]*\).*/\1/p')" -ge 254
check "tf2-cpufreq.service skipped by /etc/tf2-cpufreq-off" grep -qx 'ConditionPathExists=!/etc/tf2-cpufreq-off' $M/etc/systemd/system/tf2-cpufreq.service
for s in $M/usr/local/sbin/tf2-*; do check "sh -n $(basename $s)" inroot sh -n /usr/local/sbin/$(basename $s); done
check "resolv.conf -> systemd-resolved stub" test "$(readlink $M/etc/resolv.conf)" = ../run/systemd/resolve/stub-resolv.conf

# systemd units
check "systemd-analyze verify tf2 units" inroot systemd-analyze verify --man=no \
  /etc/systemd/system/tf2-usb-gadget.service /etc/systemd/system/tf2-ssh-hostkeys.service \
  /etc/systemd/system/tf2-build-stamp.service /etc/systemd/system/tf2-cpufreq.service \
  /etc/systemd/system/tf2-bluetooth.service /etc/systemd/system/rmtfs.service \
  /etc/systemd/system/tqftpserv.service /etc/systemd/system/tf2-adsp.service \
  /etc/systemd/system/tf2-slimbus.service systemd-networkd-wait-online.service
for u in systemd-networkd.service systemd-resolved.service systemd-timesyncd.service avahi-daemon.service \
         tf2-usb-gadget.service tf2-ssh-hostkeys.service tf2-build-stamp.service tf2-cpufreq.service \
         tf2-bluetooth.service bluetooth.service rmtfs.service tqftpserv.service iwd.service tf2-adsp.service \
         tf2-slimbus.service; do
  check "enabled $u" test "$(inroot systemctl is-enabled $u 2>&1)" = enabled
done
for u in getty@tty1.service lttng-sessiond.service e2scrub_reap.service e2scrub_all.timer apt-daily.timer \
         apt-daily-upgrade.timer motd-news.timer; do
  check "disabled $u" test "$(inroot systemctl is-enabled $u 2>&1)" = disabled
done
# a black panel: nothing from systemd, the kernel or a getty on the console
check "systemd prints no unit status" test "$(inroot systemd-analyze cat-config systemd/system.conf | sed -n 's/^ShowStatus=//p' | tail -1)" = no
check "console log level 0 after every sysctl file" test "$(inroot /usr/lib/systemd/systemd-sysctl --cat-config | sed -n 's/^kernel.printk *= *//p' | tail -1)" = "0 4 0 7"
check "logind starts no getty" test "$(inroot systemd-analyze cat-config systemd/logind.conf | sed -n 's/^\(NAutoVTs\|ReserveVT\)=//p' | tr '\n' ' ')" = "0 0 "
check "ssh enabled (socket or service)" sh -c "chroot $M systemctl is-enabled ssh.socket | grep -qx enabled || chroot $M systemctl is-enabled ssh.service | grep -qx enabled"
check "udev rule binds the gadget on UDC add" grep -q 'SUBSYSTEM=="udc".*SYSTEMD_WANTS.*tf2-usb-gadget.service' $M/etc/udev/rules.d/90-tf2-usb-gadget.rules
# every shipped .link that renames interfaces must be masked so eth0/usb0 keep their names
for l in $M/usr/lib/systemd/network/*.link; do
  b=$(basename $l)
  if grep -qE '^(NamePolicy|Name)=' $l; then
    check "link $b masked" test "$(readlink $M/etc/systemd/network/$b)" = /dev/null
  fi
done
check "networkd usb0 static 172.16.42.1/24" grep -qx 'Address=172.16.42.1/24' $M/etc/systemd/network/10-usb0.network
check "networkd eth0 DHCP" grep -qx 'DHCP=yes' $M/etc/systemd/network/20-eth0.network
check "networkd wlan0 DHCP" grep -qx 'DHCP=yes' $M/etc/systemd/network/30-wlan0.network

# sshd: config parses, key-only
inroot ssh-keygen -q -t ed25519 -N '' -f /tmp/hostkey >/dev/null
mkdir -p $M/run/sshd
check "sshd -t" inroot /usr/sbin/sshd -t -h /tmp/hostkey
eff=$(inroot /usr/sbin/sshd -T -h /tmp/hostkey -C user=$TF2_USER,host=mac,addr=172.16.42.2 2>&1)
for kv in "passwordauthentication no" "kbdinteractiveauthentication no" "permitrootlogin no" "pubkeyauthentication yes" "authenticationmethods publickey"; do
  check "sshd $kv" grep -qx "$kv" <<<"$eff"
done
check "sshd host keys: ed25519 and ecdsa only" test "$(grep -h '^HostKey ' $M/etc/ssh/sshd_config $M/etc/ssh/sshd_config.d/*.conf | sort | tr '\n' ' ')" = "HostKey /etc/ssh/ssh_host_ecdsa_key HostKey /etc/ssh/ssh_host_ed25519_key "
# first-boot host key script, run against a scratch directory: makes both keys, keeps good ones,
# remakes an empty one
hk() { sed 's#/etc/ssh#/tmp/hk#g' $M/usr/local/sbin/tf2-ssh-hostkeys > $M/tmp/hk.sh && inroot sh /tmp/hk.sh; }
mkdir -p $M/tmp/hk
check "tf2-ssh-hostkeys runs" hk
check "tf2-ssh-hostkeys makes ed25519 and ecdsa only" test "$(ls $M/tmp/hk | tr '\n' ' ')" = "ssh_host_ecdsa_key ssh_host_ecdsa_key.pub ssh_host_ed25519_key ssh_host_ed25519_key.pub "
# a power cut mid-way: an empty key and a stale temporary file
before=$(cat $M/tmp/hk/ssh_host_ed25519_key.pub); : > $M/tmp/hk/ssh_host_ecdsa_key; echo x > $M/tmp/hk/ssh_host_ecdsa_key.tmp
check "tf2-ssh-hostkeys runs after a power cut" hk
check "tf2-ssh-hostkeys keeps a good key" test "$(cat $M/tmp/hk/ssh_host_ed25519_key.pub)" = "$before"
check "tf2-ssh-hostkeys remakes an empty key, .pub matching" test "$(inroot ssh-keygen -y -f /tmp/hk/ssh_host_ecdsa_key | cut -d" " -f1,2)" = "$(cut -d' ' -f1,2 $M/tmp/hk/ssh_host_ecdsa_key.pub)"
check "tf2-ssh-hostkeys leaves no temporary files" test "$(ls $M/tmp/hk | wc -l)" = 4
check "authorized_keys = Mac key" cmp -s $M/home/$TF2_USER/.ssh/authorized_keys /keys/authorized_keys
check "authorized_keys owner/mode" test "$(stat -c '%U %a' $M/home/$TF2_USER/.ssh $M/home/$TF2_USER/.ssh/authorized_keys | tr '\n' ' ')" = "$TF2_USER 700 $TF2_USER 600 "
check "user password not locked ('*', key login allowed)" test "$(inroot getent shadow $TF2_USER | cut -d: -f2)" = '*'

# GPU: Mesa's freedreno driver, the SQE microcode, /dev/dri access for the user, and the local
# firmware exactly as listed at build time
check "Mesa msm (freedreno) DRI driver" test -e $M/usr/lib/aarch64-linux-gnu/dri/msm_dri.so
check "a630_sqe.fw.zst (linux-firmware-qualcomm-graphics)" test -s $M/usr/lib/firmware/qcom/a630_sqe.fw.zst
check "$TF2_USER in groups video and render" sh -c "chroot $M id -nG $TF2_USER | tr ' ' '\n' | grep -qx render && chroot $M id -nG $TF2_USER | tr ' ' '\n' | grep -qx video"
if [ -s $M/etc/tf2-firmware.sha256 ]; then
  check "local firmware matches /etc/tf2-firmware.sha256" sh -c "cd $M/usr/lib/firmware && sha256sum -c --quiet $M/etc/tf2-firmware.sha256"
  # the board DTS's zap-shader, modem and ADSP firmware-name, the WLAN firmware the modem asks tqftpserv for
  for f in a610_zap.mdt a610_zap.b00 a610_zap.b01 a610_zap.b02 adsp.mdt adsp.b00 modem.mdt wlanmdsp.mbn; do
    check "local firmware has qcom/sm6225/toss-front2/$f" grep -q "  qcom/sm6225/toss-front2/$f\$" $M/etc/tf2-firmware.sha256
  done
  # the Wi-Fi board data under the DTS's firmware-name, with the entry ath10k looks for
  bd=ath10k/WCN3990/hw1.0/toss-front2/board-2.bin
  check "local firmware has $bd with the Toss_Front2 entry" sh -c "python3 /tf2/rootfs/scripts/ath10k-board2.py list $M/usr/lib/firmware/$bd | grep -qx 'bus=snoc,qmi-board-id=ff,qmi-chip-id=150,variant=Toss_Front2'"
  check "local firmware root-owned, mode 644" sh -c "cd $M/usr/lib/firmware && test -z \"\$(cut -c67- $M/etc/tf2-firmware.sha256 | xargs -d '\n' stat -c '%U %a %n' | grep -v '^root 644 ')\""
else
  echo "NOTE image built without local firmware (no GPU zap shader, modem, Wi-Fi or ADSP firmware)"
fi

# Bluetooth: BlueZ, the WCN3988's rampatch and NVM (hci_qca asks for qca/apbtfw<rom>.tlv and
# qca/apnv<rom>.bin; the kernel reads the zstd files), and tf2-bluetooth against a fake sysfs: a WCN
# serdev device, another serdev device, the parameter and drivers_probe
check "bluetoothd" test -x $M/usr/libexec/bluetooth/bluetoothd
check "bluetooth.service runs the package's bluetoothd, with the option --kernel" sh -c "grep -qx 'ExecStart=/usr/libexec/bluetooth/bluetoothd' $M/usr/lib/systemd/system/bluetooth.service && grep -q '^ExecStart=/usr/libexec/bluetooth/bluetoothd --kernel=' $M/etc/systemd/system/bluetooth.service.d/tf2-offload-codecs.conf && chroot $M /usr/libexec/bluetooth/bluetoothd --help | grep -q -- --kernel"
check "bluetoothctl and btmgmt" test -x $M/usr/bin/bluetoothctl -a -x $M/usr/bin/btmgmt
for f in apbtfw10.tlv apbtfw11.tlv apnv10.bin apnv11.bin; do
  check "qca/$f.zst (linux-firmware-qualcomm-wireless)" test -s $M/usr/lib/firmware/qca/$f.zst
done
check "$TF2_USER in group bluetooth" sh -c "chroot $M id -nG $TF2_USER | tr ' ' '\n' | grep -qx bluetooth"
check "tf2-bluetooth.service only with the deferring kernel" grep -qx 'ConditionPathExists=/sys/module/hci_uart/parameters/qca_defer' $M/etc/systemd/system/tf2-bluetooth.service
fs=$M/tmp/btsys
bt_sys() {
  rm -rf $fs; mkdir -p $fs/module/hci_uart/parameters $fs/bus/serial/drivers/hci_uart_qca \
    $fs/bus/serial/devices/serial0-0/of_node $fs/bus/serial/devices/serial1-0/of_node
  echo 1 > $fs/module/hci_uart/parameters/qca_defer
  : > $fs/bus/serial/drivers_probe
  printf 'qcom,wcn3988-bt\0' > $fs/bus/serial/devices/serial0-0/of_node/compatible
  printf 'brcm,bcm43438-bt\0' > $fs/bus/serial/devices/serial1-0/of_node/compatible
  sed 's#/sys/#/tmp/btsys/#g' $M/usr/local/sbin/tf2-bluetooth > $M/tmp/bt-nobind.sh
  # the copy that binds: the device written to drivers_probe gets its driver link, as from the kernel
  sed 's#^\( *echo .*> /tmp/btsys/bus/serial/drivers_probe\)$#\1; ln -s ../../drivers/hci_uart_qca "$d/driver"#' \
    $M/tmp/bt-nobind.sh > $M/tmp/bt.sh
}
bt_sys
check "tf2-bluetooth clears qca_defer and binds the WCN device only" sh -c "chroot $M sh /tmp/bt.sh && test \"\$(cat $fs/module/hci_uart/parameters/qca_defer) \$(cat $fs/bus/serial/drivers_probe)\" = '0 serial0-0' && test -L $fs/bus/serial/devices/serial0-0/driver -a ! -e $fs/bus/serial/devices/serial1-0/driver"
check "tf2-bluetooth leaves a bound device alone" sh -c ": > $fs/bus/serial/drivers_probe && chroot $M sh /tmp/bt.sh && test ! -s $fs/bus/serial/drivers_probe"
bt_sys
check "tf2-bluetooth fails when the device does not bind" sh -c "! chroot $M sh /tmp/bt-nobind.sh 2>$M/tmp/bt.err && grep -q 'serial0-0 did not bind' $M/tmp/bt.err"
rm -rf $fs/bus/serial/devices/serial0-0
check "tf2-bluetooth fails without a Bluetooth device" sh -c "! chroot $M sh /tmp/bt.sh 2>$M/tmp/bt.err && grep -q 'no Bluetooth serdev device' $M/tmp/bt.err"
rm -rf $fs

# Wi-Fi: iwd, the modem's file services with the read-only EFS and no qrtr-ns
# and ath10k's firmware description
check "iwd and iwctl" test -x $M/usr/libexec/iwd -a -x $M/usr/bin/iwctl
check "iwd keeps the driver's wlan0" grep -qx 'DefaultInterface=ath10k_snoc' $M/etc/iwd/main.conf
check "iwd starts when wlan0 appears, not before" sh -c "grep -qx 'ConditionPathExists=/sys/class/net/wlan0' $M/etc/systemd/system/iwd.service.d/tf2-wlan0.conf && grep -q 'KERNEL==\"wlan0\".*SYSTEMD_WANTS}+=\"iwd.service\"' $M/etc/udev/rules.d/90-tf2-wifi.rules"
check "rmtfs and tqftpserv" test -x $M/usr/bin/rmtfs -a -x $M/usr/bin/tqftpserv
check "rmtfs reads the EFS partitions only (-r)" grep -qx 'ExecStart=/usr/bin/stdbuf -oL -eL /usr/bin/rmtfs -r -P -s' $M/etc/systemd/system/rmtfs.service
check "rmtfs may only read block devices" test "$(grep -E '^Device(Policy|Allow)=' $M/etc/systemd/system/rmtfs.service | tr '\n' ' ')" = "DevicePolicy=closed DeviceAllow=block-sd r DeviceAllow=/dev/qcom_rmtfs_mem1 rw "
check "no qrtr-ns (the kernel's QRTR name service)" sh -c "! grep -hv '^#' $M/etc/systemd/system/rmtfs.service $M/etc/systemd/system/tqftpserv.service | grep -q qrtr-ns && test ! -e $M/usr/bin/qrtr-ns"
# the board's firmware-5.bin (the DTS's firmware-name directory): the package's qrb4210 one, whose
# single-chan-info-per-channel feature fits this WLAN.HL.3.2 firmware's scan reports
fw5=$M/usr/lib/firmware/ath10k/WCN3990/hw1.0/toss-front2/firmware-5.bin.zst
check "ath10k toss-front2/firmware-5.bin.zst -> the package's qrb4210 one" sh -c "test \"\$(readlink $fw5)\" = ../qrb4210/firmware-5.bin.zst && test -s $fw5"

# Audio: ALSA tools, the udev rule that runs alsactl when a card appears (it applies the UCM boot
# routing), the card's UCM profile, the AudioReach topology with the card's PCMs and mixers, and
# tf2-adsp against a fake sysfs: the modem's and the ADSP's remoteproc
check "aplay, arecord, amixer, alsactl" test -x $M/usr/bin/aplay -a -x $M/usr/bin/arecord -a -x $M/usr/bin/amixer -a -x $M/usr/sbin/alsactl
check "udev runs alsactl restore on a new card" grep -q 'alsactl.* restore' $M/usr/lib/udev/rules.d/90-alsa-restore.rules
check "$TF2_USER in group audio" sh -c "chroot $M id -nG $TF2_USER | tr ' ' '\n' | grep -qx audio"
ucm=$M/usr/share/alsa/ucm2
check "UCM profile for card driver khaje" grep -qx '	File "/Qualcomm/khaje/HiFi.conf"' $ucm/conf.d/khaje/khaje.conf
check "UCM profile's verb file and the tree's card-init" test -s $ucm/Qualcomm/khaje/HiFi.conf -a -s $ucm/lib/card-init.conf
# the profile parses with the image's alsa-lib (a copy as a virtual card, the card id set to 0)
cp -a $ucm $M/tmp/ucm2; sed -i 's/${CardId}/0/g' $M/tmp/ucm2/Qualcomm/khaje/HiFi.conf
cp $M/tmp/ucm2/conf.d/khaje/khaje.conf $M/tmp/ucm2/conf.virt.d/khaje.conf
check "UCM profile parses: verb HiFi, devices Speaker and Mic" sh -c "chroot $M env ALSA_CONFIG_UCM2=/tmp/ucm2 alsaucm -c khaje set _verb HiFi list _devices 2>/dev/null | grep -E '^ +[0-9]+: ' | tr -d ' ' | tr '\n' ' ' | grep -qx '0:Speaker 1:Mic '"
rm -rf $M/tmp/ucm2
check "UCM boot routing starts the speaker path" grep -q "cset \"name='RX_CODEC_DMA_RX_0 Audio Mixer MultiMedia1' 1\"" $ucm/conf.d/khaje/khaje.conf
check "UCM speaker gain at boot -34 dB" grep -q "cset \"name='RX_RX2 Digital Volume' 50\"" $ucm/conf.d/khaje/khaje.conf
tplg=$M/usr/lib/firmware/$TOPOLOGY_FIRMWARE
check "topology $TOPOLOGY_FIRMWARE" test -s $tplg
alsatplg -d $tplg -o /tmp/tplg-decoded.conf >/dev/null 2>&1
for n in "stream_name 'MultiMedia1 Playback'" "stream_name 'MultiMedia2 Capture'" "'RX_CODEC_DMA_RX_0 Audio Mixer' {" "'MultiMedia2 Mixer' {" "'MultiMedia3 Mixer' {"; do
  check "topology has $n" grep -q "$n" /tmp/tplg-decoded.conf
done
check "tf2-adsp.service only with the AudioReach DT" grep -qx 'ConditionPathExists=/sys/firmware/devicetree/base/soc@0/remoteproc@a400000/glink-edge/gpr' $M/etc/systemd/system/tf2-adsp.service
fs=$M/tmp/rpsys
rp_sys() {
  rm -rf $fs; mkdir -p $fs/class/remoteproc/remoteproc0 $fs/class/remoteproc/remoteproc1
  echo modem > $fs/class/remoteproc/remoteproc0/name; echo running > $fs/class/remoteproc/remoteproc0/state
  echo adsp > $fs/class/remoteproc/remoteproc1/name; echo offline > $fs/class/remoteproc/remoteproc1/state
  echo qcom/sm6225/toss-front2/adsp.mdt > $fs/class/remoteproc/remoteproc1/firmware
  # the copy that does not start: one second for the DSP to come up
  sed 's#/sys/#/tmp/rpsys/#g; s#^TIMEOUT=10 #TIMEOUT=1 #' $M/usr/local/sbin/tf2-adsp > $M/tmp/adsp-nostart.sh
  # the copy that starts: the state the write leaves is "running", as from the kernel
  sed 's#echo start > "$r/state"#echo running > "$r/state"#' $M/tmp/adsp-nostart.sh > $M/tmp/adsp.sh
}
rp_sys
check "tf2-adsp starts the ADSP only" sh -c "chroot $M sh /tmp/adsp.sh | grep -qx 'tf2-adsp: remoteproc1 (qcom/sm6225/toss-front2/adsp.mdt) running' && test \"\$(cat $fs/class/remoteproc/remoteproc0/state $fs/class/remoteproc/remoteproc1/state | tr '\n' ' ')\" = 'running running '"
check "tf2-adsp leaves a running ADSP alone" sh -c "chroot $M sh /tmp/adsp-nostart.sh && test \"\$(cat $fs/class/remoteproc/remoteproc1/state)\" = running"
rp_sys
check "tf2-adsp fails when the ADSP does not reach running" sh -c "! chroot $M sh /tmp/adsp-nostart.sh 2>$M/tmp/adsp.err && grep -q 'remoteproc1 is start, not running' $M/tmp/adsp.err"
rm -rf $fs/class/remoteproc/remoteproc1
check "tf2-slimbus.service only with the arming parameter, skipped by /etc/tf2-slimbus-off" test "$(grep -c -x -e 'ConditionPathExists=/sys/module/slim_qcom_ngd_ctrl/parameters/armed' -e 'ConditionPathExists=!/etc/tf2-slimbus-off' $M/etc/systemd/system/tf2-slimbus.service)" = 2
check "tf2-slimbus leaves a device without the controller alone" sh -c "! chroot $M /usr/local/sbin/tf2-slimbus 2>$M/tmp/slim.err && grep -q 'no SLIMbus controller' $M/tmp/slim.err"
check "tf2-adsp fails without an ADSP" sh -c "! chroot $M sh /tmp/adsp.sh 2>$M/tmp/adsp.err && grep -q 'no remoteproc named adsp' $M/tmp/adsp.err"
rm -rf $fs

# Camera: the V4L2 tools for the CAMSS pipeline (lts/README.md)
check "media-ctl and v4l2-ctl" test -x $M/usr/bin/media-ctl -a -x $M/usr/bin/v4l2-ctl
check "gpioinfo and gpioset" test -x $M/usr/bin/gpioinfo -a -x $M/usr/bin/gpioset

# Swap: zram only. The generator, run on the image's configuration with a 2.7 GB /proc/meminfo, makes
# one zram0 swap of half the RAM at priority 100; nothing swaps to the disk. As a generator it logs to
# /dev/kmsg, which a file stands in for
check "zram-generator (systemd-zram-generator)" test -x $M/usr/lib/systemd/system-generators/zram-generator
zr=$M/tmp/zr; mkdir -p $zr/proc $zr/etc/systemd $zr/usr/lib/systemd $zr/gen
# every place the generator reads its configuration from (the package's file is in /etc)
check "zram-generator configuration copied" sh -c "cp -a $M/etc/systemd/zram-generator.conf* $zr/etc/systemd/ && for f in $M/usr/lib/systemd/zram-generator.conf*; do [ ! -e \$f ] || cp -a \$f $zr/usr/lib/systemd/; done"
echo 'MemTotal:        2793472 kB' > $zr/proc/meminfo; : > $zr/proc/cmdline
: > $M/tmp/kmsg; mount --bind $M/tmp/kmsg $M/dev/kmsg
inroot env ZRAM_GENERATOR_ROOT=/tmp/zr /usr/lib/systemd/system-generators/zram-generator /tmp/zr/gen >/dev/null 2>&1
umount $M/dev/kmsg
check "zram-generator makes one swap, zram0 of half the RAM" test "$(sed -n 's/^<[0-9]>.*]: Creating unit file //p' $M/tmp/kmsg)" = 'dev-zram0.swap (/dev/zram0 with 1364MB)'
check "zram0 swap at priority 100, started with swap.target" sh -c "grep -qx 'Priority=100' $zr/gen/dev-zram0.swap && test -e $zr/gen/swap.target.wants/dev-zram0.swap"
check "zram0 compressed with zstd" test "$(cat $zr/usr/lib/systemd/zram-generator.conf $zr/etc/systemd/zram-generator.conf $zr/usr/lib/systemd/zram-generator.conf.d/*.conf $zr/etc/systemd/zram-generator.conf.d/*.conf 2>/dev/null | sed -n 's/^compression-algorithm *= *//p' | tail -1)" = zstd
rm -rf $zr
check "no swap in fstab" sh -c "! grep -v '^#' $M/etc/fstab | awk '\$3 == \"swap\"' | grep -q ."
check "no swap file on the disk" test -z "$(find $M -xdev -maxdepth 1 -name '*swap*')"
sc=$(inroot /usr/lib/systemd/systemd-sysctl --cat-config)
check "vm.swappiness 150 and vm.page-cluster 0 after every sysctl file" test "$(echo "$sc" | sed -n 's/^vm\.swappiness *= *//p' | tail -1) $(echo "$sc" | sed -n 's/^vm\.page-cluster *= *//p' | tail -1)" = "150 0"

# LEDs: systemd-tmpfiles applies the overlay's file to a stand-in for /sys/class/leds
fs=$M/tmp/leds; mkdir -p $fs/green $fs/yellow
echo heartbeat > $fs/green/trigger; echo 1 > $fs/yellow/brightness
sed 's#/sys/class/leds#/tmp/leds#' $M/etc/tmpfiles.d/tf2-led.conf > $M/tmp/led.conf
inroot systemd-tmpfiles --create /tmp/led.conf
check "tmpfiles: green LED steady on, yellow off" test "$(cat $fs/green/trigger) $(cat $fs/yellow/brightness)" = "default-on 0"
rm -rf $fs

# sudo
check "visudo -c" inroot visudo -c
check "sudo NOPASSWD ALL for $TF2_USER" sh -c "chroot $M sudo -l -U $TF2_USER | grep -q 'NOPASSWD: ALL'"

# ROS: environment through the path ssh uses (bash -c with SSH_CLIENT sources ~/.bashrc)
asuser() { inroot env -i HOME=/home/$TF2_USER USER=$TF2_USER SSH_CLIENT='172.16.42.2 50000 22' \
  PATH=/usr/local/bin:/usr/bin:/bin setpriv --reuid=$TF2_USER --regid=$TF2_USER --init-groups bash -c "$1"; }
check "ROS_DISTRO=$ROS_DISTRO for ssh commands" test "$(asuser 'echo $ROS_DISTRO')" = "$ROS_DISTRO"
check "ros2 --help" asuser 'HOME=/tmp ros2 --help'
check "ros2 pkg list has rclcpp" sh -c "chroot $M env -i HOME=/tmp bash -c 'source /opt/ros/$ROS_DISTRO/setup.bash && ros2 pkg list' | grep -qx rclcpp"

echo "---"
[ $fails = 0 ] && echo "all checks passed" || echo "$fails check(s) failed"
exit $((fails > 0))
