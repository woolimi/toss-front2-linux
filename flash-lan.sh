#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# flash-lan.sh [--images <dir>] [--trial] [ip]: write <dir>/boot_v4.img and <dir>/vendor_boot_v4.img
# (default out/; out-lts/ for the LTS kernel, or a saved known-good build) to boot_a and vendor_boot_a
# from our running Linux over the network (micro-USB link or LAN), verify, reboot into them as an
# A/B trial, show the build that comes back and mark boot_a good (slot-mark.py).
# --trial: stop in the new kernel's rescue with boot_a left in trial (each further boot uses up one retry
# and ABL falls back to slot b, the rescue, at 0); slot-mark.py good marks it later.
# In slot b's rescue (slot-b.sh) it repairs slot a the same way: ABL's fastboot makes slot a active, which
# starts the trial, so the device must be on the micro-USB link.
# Without [ip]: 172.16.42.1, then the AX88772E MAC on the host's LANs (LAN_MAC in rootfs/config.sh, if set).
# All of it runs in the initramfs rescue environment over telnet. When the disk rootfs (Ubuntu) is
# running instead, it is sent to rescue first (ssh, sudo tf2-rescue); when a rootfs is installed, the
# new kernel also boots into rescue once (tf2-root rescue-once) for the check, then into the rootfs.
# Nothing is written unless both images arrive intact; nothing reboots unless both read back intact.
set -euo pipefail
usage() { echo "usage: flash-lan.sh [--images <dir>] [--trial] [ip]" >&2; exit 2; }
D=out; TRIAL=0
while [ $# -gt 0 ]; do
  case $1 in
    --images) [ $# -ge 2 ] || usage
              # resolved before the cd below, so a relative path is the caller's
              D=$(CDPATH= cd -- "$2" 2>/dev/null && pwd) || { echo "flash-lan: no directory $2" >&2; exit 2; }
              shift 2 ;;
    --trial) TRIAL=1; shift ;;
    -*) usage ;;
    *) break ;;
  esac
done
[ $# -le 1 ] || usage           # options come before the ip
cd "$(dirname "$0")"
IMG_FILES=("$D/boot_v4.img" "$D/vendor_boot_v4.img"); IMG_PARTS=(boot_a vendor_boot_a)
STAMP=$D/build-stamp
# before the device is touched (a running rootfs would otherwise be sent to rescue for nothing)
for f in "${IMG_FILES[@]}" "$STAMP"; do
  [ -f "$f" ] || { echo "flash-lan: $f missing; nothing done" >&2; exit 1; }
done
. lib/tf2-net.sh

die() { echo "flash-lan: $*" >&2; exit 1; }

IP=${1:-}
[ -n "$IP" ] || IP=$(find_device) || die "device not found (USB $USB_IP${LAN_MAC:+ or MAC $LAN_MAC})"
alive "$IP" || die "$IP does not answer"
to_rescue "$IP"
echo "device $IP: $(tcmd "$IP" 'uname -v; cat /etc/build-stamp 2>/dev/null; cat /run/tf2-rescue-reason 2>/dev/null' | tr '\n' ' ')"

ACTIVE=$(python3 slot-mark.py active "$IP") || die "could not read the active slot; nothing written"
[ "$ACTIVE" = a ] || [ "$IP" = "$USB_IP" ] ||
  die "slot b's rescue is running, and going back to slot a needs the micro-USB link ($USB_IP); nothing written"

install_flash_helper "$IP"
if [ "$ACTIVE" = b ]; then
  prepare_return "$IP" || die "$WHY; nothing written"
  # before slot a goes on trial: fastboot's set_active:b, one way into slot b, clears its successful bit
  python3 slot-mark.py keep-b "$IP" || die "could not mark slot b as the fallback; kernel not written (see slot-mark output above)"
fi

declare -a FILES PARTS DEVS SUMS SIZES
for i in "${!IMG_FILES[@]}"; do
  f=${IMG_FILES[$i]}; p=${IMG_PARTS[$i]}
  n=$(wc -c < "$f" | tr -d ' '); [ $((n % 4096)) = 0 ] || die "$f is not a multiple of 4096 bytes"
  part_dev "$IP" "$p"; dev=$DEV; psize=$PSIZE
  [ "$n" -le "$psize" ] || die "$f ($n bytes) is larger than $p ($psize bytes)"
  FILES+=("$f"); PARTS+=("$p"); DEVS+=("$dev"); SIZES+=("$n"); SUMS+=("$(shasum -a 256 "$f" | cut -d' ' -f1)")
  echo "$p = $dev ($psize bytes), image $n bytes"
done

# transfer into tmpfs and check every image before writing any
t0=$SECONDS
for i in "${!FILES[@]}"; do
  send_image "$IP" "${FILES[$i]}" "${PARTS[$i]}"
done
echo "transfer: $((SECONDS - t0))s"

# A disk rootfs would take over the new kernel's boot: make it stay in rescue once so the build is
# checked and marked good over telnet. Done before anything is written; a flag left behind by a later
# failure only keeps the old kernel in rescue for one boot.
set_rescue_once "$IP"

# Android A/B: mark boot_a as a trial (successful=0, retry=7) before writing, so the new kernel is
# never on disk without a countdown. ABL takes one retry per boot attempt (reset or power cycle)
# and falls back to slot b at 0; a kernel that hangs without resetting needs a power cycle per try.
# From slot b the trial starts with fastboot's set_active:a, after the write.
[ "$ACTIVE" = b ] || python3 slot-mark.py trial "$IP" || die "could not mark boot_a for a trial boot; kernel not written (see slot-mark output above)"
# from here on every failure says what state boot_a is in
die_trial() {
  [ "$ACTIVE" = a ] || [ "${SET_A:-0}" = 1 ] || die "$*
slot b, the rescue, is still active, and slot a may be incomplete: run flash-lan.sh again"
  die "$*
boot_a is in trial: ABL falls back to slot b, the rescue, after its remaining retries. Check with
slot-mark.py show ${NEW:-$IP}; once a working kernel runs on it, slot-mark.py good ${NEW:-$IP}"
}

# write, then read the partition back past the page cache
t0=$SECONDS
for i in "${!FILES[@]}"; do
  write_image "$IP" "/tmp/${PARTS[$i]}.img" "${DEVS[$i]}" "${SIZES[$i]}" "${SUMS[$i]}" "${PARTS[$i]}" ||
    die_trial "$WHY; not rebooting (the running kernel is unaffected, retry is safe)"
done
echo "write + readback: $((SECONDS - t0))s"

# reboot and wait for the device to answer again (a new boot_id proves the reboot happened)
BOOT_ID=$(tcmd "$IP" 'cat /proc/sys/kernel/random/boot_id') || die_trial "telnet failed before the reboot"
if [ "$ACTIVE" = b ]; then
  return_to_a "$IP" || die "$WHY
slot a is written and verified; once it runs, slot-mark.py good ends its trial"
else
  reboot_armed "$IP" 'rm -f /tmp/boot_a.img /tmp/vendor_boot_a.img; ' || die_trial "could not send tf2-reboot before the reboot"
fi
wait_reboot "$IP" "$BOOT_ID" telnet || die_trial "$WHY"
# slot b's rescue can carry the same build stamp
s=$(python3 slot-mark.py active "$NEW") || die_trial "could not read the active slot after the reboot"
[ "$s" = a ] || die "slot a did not come up: ABL fell back to slot b, whose rescue answers on $NEW"
if [ "$ACTIVE" = b ]; then
  python3 slot-mark.py fallback-on "$NEW" || die_trial "slot a runs, but marking slot b as the fallback failed"
fi
stamp=$(tcmd "$NEW" 'cat /etc/build-stamp') || die_trial "no build stamp on $NEW"
echo "running: $(tcmd "$NEW" 'uname -v') build $stamp"
[ "$stamp" = "$(cat "$STAMP")" ] || die_trial "running build $stamp is not $STAMP $(cat "$STAMP")"

if [ $TRIAL = 1 ]; then
  python3 slot-mark.py show "$NEW" | grep 'boot_a' || true
  echo "new build runs in rescue on $NEW; boot_a stays in trial (slot-mark.py good $NEW marks it)"
  exit 0
fi
# the new build is running: mark boot_a successful so ABL stops counting down
python3 slot-mark.py good "$NEW" || die_trial "new build runs, but marking boot_a successful failed"

[ $ROOTFS = 1 ] || exit 0
# back into the disk rootfs under the new kernel
boot_rootfs "$NEW"
b=$(sshc "$NEW" 'tr " " "\n" < /proc/cmdline | grep ^tf2.build= || true') || die "ssh to $NEW failed"
[ "${b#tf2.build=}" = "$(cat "$STAMP")" ] || die "disk rootfs runs ${b:-no tf2.build}, not $(cat "$STAMP")"
echo "disk rootfs up on $NEW: $b"
