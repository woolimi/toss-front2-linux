#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# slot-b.sh write [--images <dir>] [ip] | enter [ip] | return [ip]
# Slot b holds our rescue: the kernel of slot a with tf2.rescue on its command line, so it always ends in
# the busybox rescue (telnet on the micro-USB link and the LAN) and never in the disk rootfs.
#
#   write   refresh slot b with the kernel slot a runs: boot_b, init_boot_b, dtbo_b and vbmeta_b are copied
#           from slot a on the device, vendor_boot_b is <dir>/vendor_boot_rescue.img (default out-lts/).
#           <dir> must be the build on slot a. Slot b is no fallback until everything reads back intact.
#   enter   make ABL fall back to slot b: boot_a goes on trial and the watchdog resets the rescue until
#           its retries run out (8 resets, about 3 minutes during which the device reboots over and over)
#   return  from slot b's rescue to slot a through ABL's fastboot (micro-USB link only), then mark slot a
#           good. Slot b is marked successful first, so that it is the fallback all along (fastboot's set_active:b
#           takes that mark away)
#
# write and enter send the disk rootfs to rescue first and stay in a rescue; return ends in the disk rootfs.
# Without [ip]: 172.16.42.1, then the AX88772E MAC on the host's LANs (LAN_MAC in rootfs/config.sh, if set).
set -euo pipefail
usage() { echo "usage: slot-b.sh write [--images <dir>] [ip] | enter [ip] | return [ip]" >&2; exit 2; }
die() { echo "slot-b: $*" >&2; exit 1; }
CMD=${1:-}; [ $# -ge 1 ] && shift
case $CMD in write|enter|return) ;; *) usage ;; esac
D=out-lts
if [ "$CMD" = write ] && [ "${1:-}" = --images ]; then
  [ $# -ge 2 ] || usage
  D=$(CDPATH= cd -- "$2" 2>/dev/null && pwd) || { echo "slot-b: no directory $2" >&2; exit 2; }
  shift 2
fi
case ${1:-} in -*) usage ;; esac
[ $# -le 1 ] || usage
cd "$(dirname "$0")"
if [ "$CMD" = write ]; then
  [ -f "$D/build-stamp" ] || die "$D/build-stamp missing; nothing done"
  for f in boot_v4.img vendor_boot_v4.img vendor_boot_rescue.img; do
    [ -f "$D/$f" ] || die "$D/$f missing; nothing done"
    [ $(($(wc -c < "$D/$f") % 4096)) = 0 ] || die "$D/$f is not a multiple of 4096 bytes; nothing done"
  done
fi
. lib/tf2-net.sh
MAX_BITES=10                   # enter: watchdog resets before it gives up (7 retries + 1 run out)

# what the device is left as when a later step fails; prints on every exit while set
STATE=
trap '[ -z "$STATE" ] || echo "slot-b: $STATE" >&2' EXIT

mark() { python3 slot-mark.py "$1" "$IP"; }
expect_active() {
  local s
  s=$(mark active) || die "could not read the active slot"
  [ "$s" = "$1" ] || die "slot $s is active, not slot $1${2:+: $2}"
}
sha() { shasum -a 256 "$1" | cut -d' ' -f1; }
size() { wc -c < "$1" | tr -d ' '; }
readback() { tcmd "$IP" "sh /tmp/flashlan.sh readback $1 $2" 120; }
write_b() {
  local p f got want n i
  local -a FROM=() TO=() LEN=() NAME=()
  expect_active a "slot b is refreshed from slot a"
  install_flash_helper "$IP"
  got=$(tcmd "$IP" 'cat /etc/build-stamp') || die "no build stamp on $IP; nothing written"
  [ "$got" = "$(cat "$D/build-stamp")" ] || die "slot a runs build $got, not $D's $(cat "$D/build-stamp"); nothing written"
  # the images must be the build slot a runs: it is the one known to work
  for p in boot vendor_boot; do
    f=$D/${p}_v4.img; part_dev "$IP" "${p}_a"
    got=$(readback "$DEV" "$(size "$f")") || die "${p}_a: readback failed: $got; nothing written"
    [ "$got" = "$(sha "$f")" ] || die "$f is not what ${p}_a holds; nothing written"
  done
  for p in boot init_boot dtbo vbmeta; do
    part_dev "$IP" "${p}_a"; f=$DEV; n=$PSIZE
    part_dev "$IP" "${p}_b"
    [ "$n" = "$PSIZE" ] || die "${p}_a ($n bytes) and ${p}_b ($PSIZE bytes) differ in size; nothing written"
    FROM+=("$f"); TO+=("$DEV"); LEN+=("$n"); NAME+=("${p}_b")
  done
  f=$D/vendor_boot_rescue.img; part_dev "$IP" vendor_boot_b
  [ "$(size "$f")" -le "$PSIZE" ] || die "$f is larger than vendor_boot_b; nothing written"
  send_image "$IP" "$f" vendor_boot_b
  mark fallback-off || die "could not take slot b out of the fallback; slot b not written (slot-mark.py show)"
  STATE="slot b may be incomplete and is no fallback: run slot-b.sh write again"
  for i in "${!NAME[@]}"; do
    want=$(readback "${FROM[$i]}" "${LEN[$i]}") || die "slot a's copy of ${NAME[$i]}: readback failed: $want"
    write_image "$IP" "${FROM[$i]}" "${TO[$i]}" "${LEN[$i]}" "$want" "${NAME[$i]}" || die "$WHY"
  done
  write_image "$IP" /tmp/vendor_boot_b.img "$DEV" "$(size "$f")" "$(sha "$f")" vendor_boot_b || die "$WHY"
  tcmd "$IP" 'rm -f /tmp/vendor_boot_b.img' >/dev/null || true
  mark fallback-on || die "slot b is written, but not marked as the fallback"
  STATE=
  echo "slot b is written and the fallback. $IP stays in slot a's rescue (reboot -f starts the disk rootfs)"
}

check_b() {
  expect_active b
  tcmd "$IP" 'grep -qw tf2.rescue /proc/cmdline' || die "slot b booted without tf2.rescue on its command line"
  echo "slot b's rescue answers on $IP: build $(tcmd "$IP" 'cat /etc/build-stamp')"
}

enter_b() {
  local n=0 id s
  expect_active a
  STATE="boot_a may be on trial, each boot takes a retry: slot-mark.py show, and slot-mark.py good in slot a's rescue ends it"
  mark trial || die "slot b not entered"
  echo "the device now reboots about 8 times until ABL falls back to slot b"
  while :; do
    s=$(mark active) || die "could not read the active slot after $n resets"
    [ "$s" = a ] || break
    [ $n -lt $MAX_BITES ] || die "still slot a after $n resets"
    set_rescue_once "$IP" >/dev/null       # the next slot a boot stops in rescue again, rootfs unmounted
    id=$(tcmd "$IP" 'cat /proc/sys/kernel/random/boot_id') || die "telnet failed"
    # a watchdog bite after 1 ms (the registers of tf2-reboot)
    tcmd "$IP" '(sleep 1; devmem 0xf017014 32 0x20; devmem 0xf017008 32 1) </dev/null >/dev/null 2>&1 &' >/dev/null || die "could not start the watchdog"
    n=$((n + 1))
    wait_reboot "$IP" "$id" telnet || die "$WHY"
    IP=$NEW
  done
  STATE=
  check_b
}

return_a() {
  local id
  check_b
  install_flash_helper "$IP"
  prepare_return "$IP" || die "$WHY; nothing done"
  mark keep-b || die "could not mark slot b as the fallback; still in slot b (see slot-mark output above)"
  id=$(tcmd "$IP" 'cat /proc/sys/kernel/random/boot_id') || die "telnet failed; still in slot b"
  set_rescue_once "$IP"        # slot a's rescue is where boot_a is marked good
  STATE="once slot a is active it is on trial, each boot takes a retry: slot-mark.py good in its rescue ends it"
  return_to_a "$IP" || die "$WHY"
  wait_reboot "$IP" "$id" telnet || die "slot a: $WHY; ABL falls back to slot b when its retries run out"
  IP=$NEW
  expect_active a
  mark fallback-on || die "slot a runs, but marking slot b as the fallback failed"
  mark good || die "slot a runs, but marking boot_a good failed"
  STATE=
  [ $ROOTFS = 1 ] || return 0
  boot_rootfs "$IP"
  echo "disk rootfs up on $NEW, slot b is the fallback"
}

IP=${1:-}
[ -n "$IP" ] || IP=$(find_device) || die "device not found (USB $USB_IP${LAN_MAC:+ or MAC $LAN_MAC})"
alive "$IP" || die "$IP does not answer"
if [ "$CMD" = return ]; then
  port_open "$IP" "$TELNET_PORT" || die "no rescue shell on $IP: slot b always has one, so this is not slot b; nothing done"
else
  to_rescue "$IP"
fi
case $CMD in
  write) write_b ;;
  enter) enter_b ;;
  return) return_a ;;
esac
