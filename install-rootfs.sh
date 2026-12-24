#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# install-rootfs.sh [ip]: write out/rootfs/tf2root.img to the device's userdata partition from the
# initramfs rescue environment (busybox telnetd on $TELNET_PORT) over the network (micro-USB link or LAN).
#
# The image is sent gzip-compressed over nc and decompressed straight onto the partition, and read
# back with O_DIRECT; its sha256 must match the Mac's. The first MiB (the ext4 superblock) is zeroed
# first and written last, so an interrupted install leaves no mountable tf2root behind.
# Refuses when: the device is not in the rescue environment (PID 1 is not busybox), PARTNAME=userdata
# matches no partition or more than one, the image is larger than the partition, the image is not the
# built tf2root ext4 image, or the partition stays mounted. Overwrites the rootfs on userdata.
# Without [ip]: 172.16.42.1, then the AX88772E MAC on the host's LANs (LAN_MAC in rootfs/config.sh, if set).
set -euo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
. "$HERE/lib/tf2-net.sh"
IMG=$HERE/$OUT_DIR/$IMAGE_NAME
HELPER=/tmp/install-rootfs.sh  # on the device

die() { echo "install-rootfs: $*" >&2; exit 1; }

# --- decisions (pure; tests/test_install_rootfs.py drives them) ---

# check_rescue <readlink of /proc/1/exe>: the rescue environment runs busybox as PID 1
check_rescue() {
  case $1 in
    /bin/busybox) return 0 ;;
    *systemd*) echo "PID 1 is $1: the device runs Ubuntu, not the rescue environment (ssh $TF2_USER@<ip> sudo tf2-rescue)"; return 1 ;;
    *) echo "PID 1 is '${1:-?}', not /bin/busybox: not the rescue environment"; return 1 ;;
  esac
}

# check_partition <helper 'part' output>: exactly one "/dev/sdXN <bytes>" line
check_partition() {
  local n
  n=$(printf '%s\n' "$1" | grep -c . || true)
  [ "$n" = 1 ] || { echo "PARTNAME=$TARGET_PARTNAME matches $n partitions: $(echo $1)"; return 1; }
  [[ $1 =~ ^/dev/sd[a-z]+[0-9]+\ [0-9]+$ ]] || { echo "partition lookup: unexpected '$1'"; return 1; }
}

# check_fits <image bytes> <partition bytes>
check_fits() {
  [ "$1" -le "$2" ] || { echo "image ($1 bytes) is larger than $TARGET_PARTNAME ($2 bytes)"; return 1; }
}

# check_image <file>: a whole number of MiB, ext4 with label $FS_LABEL
check_image() {
  [ -f "$1" ] || { echo "$1 missing (rootfs/build.sh)"; return 1; }
  local n; n=$(wc -c < "$1" | tr -d ' ')
  [ $((n % 1048576)) = 0 ] || { echo "$1 is not a whole number of MiB ($n bytes)"; return 1; }
  python3 - "$1" "$FS_LABEL" <<'PY' || return 1
import struct, sys
with open(sys.argv[1], 'rb') as f:
    f.seek(1024); sb = f.read(1024)
magic = struct.unpack_from('<H', sb, 0x38)[0]
label = sb[0x78:0x88].split(b'\0')[0].decode('latin-1')
if magic != 0xEF53 or label != sys.argv[2]:
    sys.exit(f'{sys.argv[1]}: not an ext4 image labelled {sys.argv[2]} (magic {magic:#x}, label {label!r})')
PY
}

# check_unmounted <helper 'mounts' output>: nothing left mounted from the partition
check_unmounted() {
  [ -z "$1" ] || { echo "$TARGET_PARTNAME is still mounted at: $(echo $1)"; return 1; }
}

# device-side helper (busybox sh). The image goes on in two parts so that an interrupted install
# never leaves a mountable tf2root behind: wipehead zeroes the first MiB (no ext4 superblock, so the
# initramfs stays in rescue), the rest is written and verified, and the first MiB goes on last: it is
# received into tmpfs, checked, then copied to the partition in one dd (puthead).
DEVICE_HELPER='set -o pipefail
case $1 in
pid1) readlink /proc/1/exe ;;
part)
  m=$(grep -lx "PARTNAME=$2" /sys/class/block/*/uevent 2>/dev/null)
  for u in $m; do d=$(basename $(dirname $u)); echo /dev/$d $(($(cat /sys/class/block/$d/size) * 512)); done ;;
mounts)
  mm=$(cat /sys/class/block/${2#/dev/}/dev) || exit 1
  awk -v m="$mm" '"'"'$3 == m {print $5}'"'"' /proc/self/mountinfo ;;
umount) for p in $(sh $0 mounts $2); do umount "$p"; done ;;
wipehead) dd if=/dev/zero of=$2 bs=1M count=1 conv=fsync 2>/tmp/ir.err || { cat /tmp/ir.err; exit 1; } ;;
stop)
  for q in /proc/[0-9]*; do
    [ "$(tr "\0" " " < $q/cmdline 2>/dev/null)" = "nc -l -p $2 " ] && kill ${q#/proc/} && echo "stopped a stale receiver (pid ${q#/proc/})"
  done
  p=$(cat /tmp/ir.pid 2>/dev/null); n=0
  while [ -n "$p" ] && kill -0 $p 2>/dev/null; do
    [ $n -lt 120 ] || { echo "an earlier receiver (pid $p) is still running"; exit 1; }
    sleep 0.5; n=$((n+1))
  done
  rm -f /tmp/ir.pid /tmp/ir.rc /tmp/ir.rc.tmp ;;
recv)
  sh $0 stop $2 || exit 1
  rm -f /tmp/ir.err
  ( { nc -l -p $2 | gunzip -c | dd of=$3 bs=1M seek=$4 conv=fsync; } 2>/tmp/ir.err
    echo $? > /tmp/ir.rc.tmp; mv /tmp/ir.rc.tmp /tmp/ir.rc ) </dev/null >/dev/null 2>&1 &
  echo $! > /tmp/ir.pid ;;
wait)
  n=0; while [ ! -f /tmp/ir.rc ] && [ $n -lt $2 ]; do sleep 1; n=$((n+1)); done
  [ -f /tmp/ir.rc ] || { echo "no result after $2 s"; exit 1; }
  rc=$(cat /tmp/ir.rc); tail -4 /tmp/ir.err; rm -f /tmp/ir.pid; sync; exit $rc ;;
sum) sha256sum $2 | cut -d" " -f1 ;;
puthead) dd if=$3 of=$2 bs=1M count=1 conv=fsync 2>/tmp/ir.err || { cat /tmp/ir.err; exit 1; } ;;
readback)
  echo 3 > /proc/sys/vm/drop_caches
  dd if=$2 bs=1M skip=$3 count=$4 iflag=direct 2>/tmp/ir.rb | sha256sum | cut -d" " -f1 || { cat /tmp/ir.rb; exit 1; } ;;
esac'
CONNECT_WAIT=10                # seconds the sender retries connecting to the device's nc

# send_gz <ip> <port>: gzip stdin to the device's nc. Exit 2 if it never connected (nothing sent).
send_gz() {
  local compress="gzip -1 -c"; command -v pigz >/dev/null && compress="pigz -1 -c"
  $compress | python3 -c '
import socket, sys, time
ip, port, wait = sys.argv[1], int(sys.argv[2]), float(sys.argv[3])
t0 = time.time()
while True:
    try:
        s = socket.create_connection((ip, port), timeout=10)
        s.settimeout(60)
        break
    except OSError as e:
        if time.time() - t0 > wait:
            print(f"send: no receiver on {ip}:{port} after {wait:.0f} s: {e}", file=sys.stderr)
            sys.exit(2)
        time.sleep(0.2)
while (b := sys.stdin.buffer.read(1 << 20)):
    s.sendall(b)
s.shutdown(socket.SHUT_WR)
s.settimeout(600)
while s.recv(4096): pass
' "$1" "$2" "$CONNECT_WAIT"
}

# put <ip> <dev> <seek MiB> <what>: start the receiver, stream stdin to it and wait for its dd
put() {
  local r rc
  tcmd "$1" "sh $HELPER recv $INSTALL_PORT $2 $3" 90 || return 1
  send_gz "$1" "$INSTALL_PORT" && rc=0 || rc=$?
  [ $rc = 2 ] && { echo "$4: the device's receiver never listened; nothing of it was sent"; return 1; }
  [ $rc = 0 ] || { echo "$4: send failed during the transfer"; return 1; }
  r=$(tcmd "$1" "sh $HELPER wait 600" 620) || { echo "$4: write on the device failed: $r"; return 1; }
  echo "$r" | sed "s/^/  $4 dd: /"
}

main() {
  local ip=${1:-} r part mnt dev psize n sum got t0 t1
  check_image "$IMG" >&2 || die "refusing: bad image"
  n=$(wc -c < "$IMG" | tr -d ' ')
  sum=$(shasum -a 256 "$IMG" | cut -d' ' -f1)
  if [ -f "$IMG.sha256" ] && [ "$(cat "$IMG.sha256")" != "$sum" ]; then
    die "refusing: $IMG sha256 $sum differs from the build's $(cat "$IMG.sha256")"
  fi

  [ -n "$ip" ] || ip=$(find_device) || die "device not found (USB $USB_IP${LAN_MAC:+ or MAC $LAN_MAC})"
  r=$(tcmd "$ip" 'readlink /proc/1/exe' 15) \
    || die "refusing: no telnet shell on $ip (the rescue environment listens on $TELNET_PORT; under Ubuntu run: ssh $TF2_USER@$ip sudo tf2-rescue)"
  r=$(check_rescue "$r") || die "refusing: $r"
  tcmd "$ip" "cat > $HELPER <<'XEOF'
$DEVICE_HELPER
XEOF" >/dev/null || die "could not install the device helper"

  part=$(tcmd "$ip" "sh $HELPER part $TARGET_PARTNAME") || die "partition lookup failed: $part"
  r=$(check_partition "$part") || die "refusing: $r"
  dev=${part%% *}; psize=${part##* }
  r=$(check_fits "$n" "$psize") || die "refusing: $r"
  mnt=$(tcmd "$ip" "sh $HELPER mounts $dev") || die "mount lookup failed: $mnt"
  if [ -n "$mnt" ]; then
    echo "$dev is mounted at $(echo $mnt); unmounting"
    tcmd "$ip" "sh $HELPER umount $dev" || true
    mnt=$(tcmd "$ip" "sh $HELPER mounts $dev") || die "mount lookup failed: $mnt"
  fi
  r=$(check_unmounted "$mnt") || die "refusing: $r"
  echo "device $ip (rescue): $TARGET_PARTNAME = $dev ($((psize >> 20)) MiB); image $((n >> 20)) MiB sha256 $sum"

  local mib=$((n >> 20)) head_sum tail_sum
  head_sum=$(head -c 1048576 "$IMG" | shasum -a 256 | cut -d' ' -f1)
  tail_sum=$(tail -c +1048577 "$IMG" | shasum -a 256 | cut -d' ' -f1)
  t0=$SECONDS
  r=$(tcmd "$ip" "sh $HELPER stop $INSTALL_PORT" 90) || die "refusing: ${r:-telnet timed out stopping an earlier receiver}"
  echo "writing $dev from here on: $TARGET_PARTNAME is overwritten"
  r=$(tcmd "$ip" "sh $HELPER wipehead $dev") || die "could not clear the first MiB of $dev: $r"
  half() { die "$* ($dev has no filesystem header now, so the initramfs stays in rescue; run again)"; }
  tail -c +1048577 "$IMG" | put "$ip" "$dev" 1 rest || half "writing MiB 1..$mib failed"
  t1=$SECONDS
  echo "sent + written: $((t1 - t0))s"
  got=$(tcmd "$ip" "sh $HELPER readback $dev 1 $((mib - 1))" 600) || half "readback failed: $got"
  [ "$got" = "$tail_sum" ] || half "readback of MiB 1..$mib: sha256 $got != $tail_sum"
  echo "readback (O_DIRECT, MiB 1..$mib): sha256 matches, $((SECONDS - t1))s"
  head -c 1048576 "$IMG" | put "$ip" /tmp/ir.head 0 head || half "sending the first MiB failed"
  got=$(tcmd "$ip" "sh $HELPER sum /tmp/ir.head") || half "checksum of the first MiB on the device failed: $got"
  [ "$got" = "$head_sum" ] || half "first MiB arrived with sha256 $got != $head_sum"
  # from here the partition may hold a superblock: on failure, zero the first MiB again
  unhead() {
    r=$(tcmd "$ip" "sh $HELPER wipehead $dev") && half "$*" ||
      die "$* AND zeroing the first MiB again failed ($r): $dev may hold a partial superblock; run again before rebooting"
  }
  r=$(tcmd "$ip" "sh $HELPER puthead $dev /tmp/ir.head") || unhead "writing the first MiB failed: $r"
  got=$(tcmd "$ip" "sh $HELPER readback $dev 0 1" 60) || unhead "readback of the first MiB failed: $got"
  [ "$got" = "$head_sum" ] || unhead "readback of the first MiB: sha256 $got != $head_sum"
  tcmd "$ip" "rm -f /tmp/ir.head" >/dev/null || true
  echo "readback (O_DIRECT, $mib MiB): image sha256 $sum matches"
  echo "installed in $((SECONDS - t0))s; the filesystem grows to the partition on the first Ubuntu boot"
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then main "$@"; fi
