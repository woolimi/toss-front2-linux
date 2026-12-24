# SPDX-License-Identifier: GPL-2.0-only
# lib/tf2-net.sh: reaching the Toss Front 2 from the host, a Mac or a Linux machine with NetworkManager
#   (sourced by flash-lan.sh, install-rootfs.sh, slot-b.sh).
#   tcmd <ip> <cmd> [timeout]  one shell command in the rescue environment (busybox telnetd, $TELNET_PORT)
#   sshc <ip> <cmd>            one command on the disk rootfs (ssh, key auth, user $TF2_USER)
#   find_device                the device's address: the micro-USB link, then the LAN by MAC (LAN_MAC, if set)
#   alive <ip>, port_open <ip> <port>
# For the scripts that write images or reboot the device (they define die):
#   to_rescue, ready, wait_reboot, reboot_armed, install_flash_helper, part_dev, send_image, write_image,
#   prepare_return, fb, return_to_a, set_rescue_once, boot_rootfs
TF2_REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
. "$TF2_REPO/rootfs/config.sh"
BOOT_WAIT=180                  # seconds to wait for the device after a reboot
FASTBOOT_WAIT=90               # seconds until ABL's fastboot shows up on USB
TOOLS=$TOOLS_DIR               # the Python with pyusb (edl/.venv) that tools/pyfastboot.py runs on
FLASH_PORT=5001                # nc port on the device for the boot images

# the gadget's product string: macOS names the link's network service after it; on Linux it is the name of
# the NetworkManager connection that gives the link the host's address (docs/manual.md, step 9)
USB_SERVICE=toss-front2-linux
USB_HOST_IP=172.16.42.2        # the host's end of the micro-USB link
HOST_OS=$(uname -s)            # Darwin or Linux: the commands that differ between them

# one ping with a 1 s wait (BSD ping: -t is the timeout; Linux: -W, -t would be the TTL)
alive() {
  if [ "$HOST_OS" = Darwin ]; then ping -c1 -t1 "$1" >/dev/null 2>&1; else ping -c1 -W1 "$1" >/dev/null 2>&1; fi
}
# the host's interface of the micro-USB link (macOS enN, Linux enx<MAC>), empty while the gadget is not
# attached. macOS: the hardware port of that name; Linux: the interface with the gadget's host MAC
usb_host_iface() {
  if [ "$HOST_OS" = Darwin ]; then
    networksetup -listallhardwareports 2>/dev/null |
      awk -v p="Hardware Port: $USB_SERVICE" '$0 == p { getline; print $2; exit }'
  else
    ip -o link show 2>/dev/null | awk -v m="$(echo "$USB_HOST_ADDR" | tr A-F a-f)" \
      '{ for (i = 1; i < NF; i++) if ($i == "link/ether" && $(i + 1) == m) { sub(/:$/, "", $2); sub(/@.*/, "", $2); print $2; exit } }'
  fi
}
# usb_host_has_ip <iface>: the interface carries USB_HOST_IP
usb_host_has_ip() {
  if [ "$HOST_OS" = Darwin ]; then ifconfig "$1" 2>/dev/null | grep -q "inet $USB_HOST_IP "
  else ip -4 -o addr show dev "$1" 2>/dev/null | grep -q " inet $USB_HOST_IP/"; fi
}
# usb_host_set_ip <iface>: give the link the host's address again (macOS: the service's manual address;
# Linux: bring up the NetworkManager connection, which NetworkManager also does by itself on a new link)
usb_host_set_ip() {
  if [ "$HOST_OS" = Darwin ]; then
    networksetup -setmanual "$USB_SERVICE" "$USB_HOST_IP" 255.255.255.0 || echo "networksetup failed" >&2
  else
    nmcli -w 5 connection up "$USB_SERVICE" ifname "$1" >/dev/null 2>&1 ||
      echo "nmcli connection up $USB_SERVICE failed (docs/manual.md, step 9)" >&2
  fi
}
# a TCP connect within 2 s (BSD and OpenBSD nc differ in their timeout options)
port_open() {
  python3 -c 'import socket, sys; socket.create_connection((sys.argv[1], int(sys.argv[2])), timeout=2).close()' \
    "$1" "$2" >/dev/null 2>&1
}
# the host key changes with every rootfs install, so it is not pinned
sshc() {
  ssh -n -o BatchMode=yes -o ConnectTimeout=5 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null \
    -o LogLevel=ERROR "$TF2_USER@$1" "$2"
}

# run one shell command over telnet; prints its output, returns its exit status
tcmd() {
  python3 - "$1" "$2" "${3:-30}" "$TELNET_PORT" <<'PY'
import socket, sys, time, re
ip, cmd, tmo, port = sys.argv[1], sys.argv[2], float(sys.argv[3]), int(sys.argv[4])
try:
    s = socket.create_connection((ip, port), timeout=10)
except ConnectionResetError:
    sys.exit('telnet: connection closed')
buf = b''; t0 = time.time()
def read_until(pat):
    global buf
    while not re.search(pat, buf):
        if time.time() - t0 > tmo:
            sys.exit('telnet: timeout waiting for ' + pat.decode())
        s.settimeout(1)
        try:
            d = s.recv(65536)
        except socket.timeout:
            continue
        except OSError:   # a peer that goes away with our bytes unread resets the connection
            d = b''
        if not d:
            sys.exit('telnet: connection closed')
        buf += d
read_until(rb'# ')
buf = b''
try:
    s.sendall(("echo @@B''EGIN; " + cmd + "\necho @@E''ND:$?\n").encode())
except socket.timeout:
    sys.exit('telnet: timeout sending the command')
except OSError:   # macOS also has EPROTOTYPE for a connection that is going away
    sys.exit('telnet: connection closed')
read_until(rb'@@END:\d+')
out = buf.replace(b'\r', b'').decode('latin-1')
body = out[out.index('@@BEGIN\n') + 8:] if '@@BEGIN\n' in out else ''
m = re.search(r'@@END:(\d+)', body)
body = body[:m.start()] if m else body
lines = [l for l in body.split('\n') if 'echo @@E' not in l and not l.startswith('\x1b')]
text = '\n'.join(lines).strip('\n')
sys.stdout.write(text + '\n' if text else '')
s.close()
sys.exit(int(re.search(r'@@END:(\d+)', out).group(1)))
PY
}

# neighbours: "<ip> <mac>" per line from the host's ARP cache (macOS arp; Linux ip neigh)
neighbours() {
  if [ "$HOST_OS" = Darwin ]; then arp -an | awk '{ gsub(/[()]/, "", $2); print $2, $4 }'
  else ip -4 neigh show 2>/dev/null | awk '{ for (i = 1; i < NF; i++) if ($i == "lladdr") print $1, $(i + 1) }'; fi
}
# host_nets: the first three bytes of each of the host's own IPv4 networks but loopback and the USB link
host_nets() {
  if [ "$HOST_OS" = Darwin ]; then ifconfig | awk '/inet / { print $2 }'
  # Linux: global addresses but those of container and VM bridges, where the device cannot be
  else ip -4 -o addr show scope global 2>/dev/null | awk '$2 !~ /^(docker|br-|virbr|veth)/ { sub(/\/.*/, "", $4); print $4 }'; fi |
    awk '$1 !~ /^127\./ && $1 !~ /^172\.16\.42\./ { split($1, a, "."); print a[1]"."a[2]"."a[3] }' | sort -u
}
# lan_ip: the address the host's ARP cache has for LAN_MAC. macOS's arp drops the leading zero of a byte
# (2:a:b3:...), so both sides are compared without leading zeros
lan_ip() {
  neighbours | awk -v m="$LAN_MAC" '
    function norm(a,   n, b, i, out) { n = split(tolower(a), b, ":"); if (n != 6) return ""
      for (i = 1; i <= 6; i++) { sub(/^0+/, "", b[i]); out = out (i > 1 ? ":" : "") (b[i] == "" ? "0" : b[i]) }
      return out }
    BEGIN { want = norm(m) }
    want != "" && norm($2) == want { print $1; exit }'
}

find_device() {
  alive "$USB_IP" && { echo "$USB_IP"; return; }
  [ -n "$LAN_MAC" ] || return 1
  local ip
  ip=$(lan_ip)
  [ -n "$ip" ] && alive "$ip" && { echo "$ip"; return; }
  # sweep the host's own /24 networks to refill the ARP cache, then look again
  for net in $(host_nets); do
    for i in $(seq 1 254); do alive "$net.$i" & done
  done; wait
  ip=$(lan_ip)
  [ -n "$ip" ] && alive "$ip" && { echo "$ip"; return; }
  return 1
}

# wait_reboot <ip> <boot_id before> <telnet|ssh>: wait until the device has gone down and answers
# again over telnet (rescue) or ssh (disk rootfs) with a new boot_id; sets NEW to its address.
# Returns 1 with the reason in WHY when it does not come back within BOOT_WAIT.
wait_reboot() {
  local ip=$1 old=$2 via=$3 t0=$SECONDS last n id usb_if set_on=
  while alive "$ip" && [ $((SECONDS - t0)) -lt 20 ]; do sleep 0.5; done
  NEW=; last=$t0
  while [ $((SECONDS - t0)) -lt $BOOT_WAIT ]; do
    # the gadget re-enumerates on the host after a reboot; keep its manual address. NetworkManager
    # brings its connection up by itself: on Linux it is tried once per appearance of the link, 5 s after it
    [ "$ip" != "$USB_IP" ] || usb_if=$(usb_host_iface) || usb_if=
    [ -n "$usb_if" ] || set_on=
    if [ "$ip" = "$USB_IP" ] && [ -n "$usb_if" ] && ! usb_host_has_ip "$usb_if"; then
      if [ "$HOST_OS" = Darwin ]; then usb_host_set_ip "$usb_if"
      elif [ -z "$set_on" ]; then set_on=$SECONDS
      elif [ "$set_on" != done ] && [ $((SECONDS - set_on)) -ge 5 ]; then usb_host_set_ip "$usb_if"; set_on=done; fi
    fi
    if alive "$ip" && ready "$ip" "$via"; then NEW=$ip; break; fi
    # the address may change after the reboot (the rootfs's DHCP client id differs from busybox's):
    # look the device up again every 15 s after the first minute
    if [ $((SECONDS - t0)) -gt 60 ] && [ $((SECONDS - last)) -ge 15 ]; then
      last=$SECONDS
      n=$(find_device) && ready "$n" "$via" && { NEW=$n; break; }
    fi
    sleep 1
  done
  WHY="device did not come back over $via within ${BOOT_WAIT}s"; [ -n "$NEW" ] || return 1
  if [ "$via" = telnet ]; then id=$(tcmd "$NEW" 'cat /proc/sys/kernel/random/boot_id'); else id=$(sshc "$NEW" 'cat /proc/sys/kernel/random/boot_id'); fi \
    || { WHY="$via to $NEW failed after the reboot"; return 1; }
  [ "$id" != "$old" ] || { WHY="$NEW did not reboot (same boot_id)"; return 1; }
  echo "back on $NEW over $via after $((SECONDS - t0))s"
}
ready() {
  if [ "$2" = telnet ]; then port_open "$1" "$TELNET_PORT" && tcmd "$1" true 10 >/dev/null 2>&1
  else port_open "$1" 22 && sshc "$1" true >/dev/null 2>&1; fi
}

# reboot -f with the watchdog armed (tf2-reboot): a restart that hangs busy is reset after 30 s instead of
# needing a power cycle. The repo's copy is sent along so builds that predate it are covered too.
# reboot_armed <ip> <commands to run first> [bootloader]
reboot_armed() {
  tcmd "$1" "cat > /tmp/tf2-reboot <<'XEOF'
$(cat "$TF2_REPO/tf2-reboot")
XEOF" >/dev/null || return 1
  [ "$(tcmd "$1" 'sha256sum /tmp/tf2-reboot | cut -d" " -f1')" = "$(shasum -a 256 "$TF2_REPO/tf2-reboot" | cut -d' ' -f1)" ] || return 1
  tcmd "$1" "$2"'sync; (sleep 1; sh /tmp/tf2-reboot -f '"${3:-}"') </dev/null >/dev/kmsg 2>&1 &' >/dev/null  # its messages: kernel log
}

# to_rescue <ip>: sets IP to the device in the rescue environment; the disk rootfs, when it is
# running, is sent there for one boot (tf2-rescue comes with the rootfs)
to_rescue() {
  local old r rc
  IP=$1
  port_open "$IP" "$TELNET_PORT" && return 0
  port_open "$IP" 22 || die "$IP answers neither telnet (rescue) nor ssh (disk rootfs)"
  echo "device $IP runs the disk rootfs: $(sshc "$IP" 'uname -v; tr " " "\n" < /proc/cmdline | grep ^tf2.build=' | tr '\n' ' ')"
  old=$(sshc "$IP" 'cat /proc/sys/kernel/random/boot_id') || die "ssh $TF2_USER@$IP failed"
  r=$(sshc "$IP" 'sudo tf2-rescue' 2>&1) && rc=0 || rc=$?
  # 255 is ssh losing the connection to the reboot; anything else is tf2-rescue or sudo failing
  [ $rc = 0 ] || [ $rc = 255 ] || die "sudo tf2-rescue on $IP failed ($rc): $r"
  [ -z "$r" ] || echo "$r"
  wait_reboot "$IP" "$old" telnet || die "after tf2-rescue: $WHY; nothing written"
  IP=$NEW
}

# install_flash_helper <ip>: the device-side part of the image writes (busybox sh)
install_flash_helper() {
  tcmd "$1" "cat > /tmp/flashlan.sh <<'XEOF'
set -o pipefail
case \$1 in
part)
  m=\$(grep -lx \"PARTNAME=\$2\" /sys/class/block/*/uevent)
  [ \"\$(echo \"\$m\" | grep -c .)\" = 1 ] || { echo \"ERR PARTNAME=\$2 matches: \$(echo \$m)\"; exit 1; }
  d=\$(basename \$(dirname \$m)); echo /dev/\$d \$((\$(cat /sys/class/block/\$d/size) * 512)) ;;
recv)
  p=\$(cat /tmp/nc.pid 2>/dev/null) && grep -q '^nc' /proc/\$p/cmdline 2>/dev/null && kill \$p
  rm -f \$3; nc -l -p \$2 > \$3 </dev/null 2>/tmp/nc.err & echo \$! > /tmp/nc.pid ;;
sum)
  while kill -0 \$(cat /tmp/nc.pid) 2>/dev/null; do sleep 0.2; done; rm -f /tmp/nc.pid; cat /tmp/nc.err
  sha256sum \$2 | cut -d' ' -f1 ;;
write)
  dd if=\$2 of=\$3 bs=4096 conv=fsync || exit 1; sync ;;
readback)
  echo 3 > /proc/sys/vm/drop_caches
  dd if=\$2 bs=4096 count=\$((\$3 / 4096)) iflag=direct 2>/tmp/rb.err | sha256sum | cut -d' ' -f1 || { cat /tmp/rb.err; exit 1; } ;;
esac
XEOF" >/dev/null || die "could not install the device helper"
}

# prepare_return <ip>: checks and puts in place what return_to_a needs, before anything is written or
# rebooted. A rescue without tf2-reboot-arg gets one compiled in the tf2-build container.
# Needs install_flash_helper. Returns 1 with the reason in WHY.
prepare_return() {
  local d
  [ "$1" = "$USB_IP" ] || { WHY="going back to slot a needs the micro-USB link ($USB_IP), not $1"; return 1; }
  [ -x "$TOOLS/edl/.venv/bin/python" ] || { WHY="no Python with pyusb at $TOOLS/edl/.venv (docs/manual.md, Host directory)"; return 1; }
  tcmd "$1" 'test -x /bin/tf2-reboot-arg' >/dev/null 2>&1 && return 0
  d=$(mktemp -d)
  docker run --rm -v "$TF2_REPO":/tf2:ro -v "$d":/o tf2-build aarch64-linux-gnu-gcc -Os -static -nostdlib \
    -fno-stack-protector -o /o/tf2-reboot-arg /tf2/tf2-reboot-arg.c ||
    { rm -r "$d"; WHY="could not compile tf2-reboot-arg (is Docker running?)"; return 1; }
  send_image "$1" "$d/tf2-reboot-arg" tf2-reboot-arg
  rm -r "$d"
  tcmd "$1" 'mv /tmp/tf2-reboot-arg.img /tmp/tf2-reboot-arg && chmod 755 /tmp/tf2-reboot-arg' >/dev/null ||
    { WHY="could not install tf2-reboot-arg on the device"; return 1; }
}

# fb <pyfastboot arguments>: a command to ABL's fastboot over USB
fb() { "$TOOLS/edl/.venv/bin/python" -W ignore "$TF2_REPO/tools/pyfastboot.py" "$@"; }

# return_to_a <ip>: from slot b's rescue to slot a through fastboot (set_active:a), after prepare_return.
# ABL starts slot a with retry=7 successful=0: a trial. Slot b is the fallback if its successful bit
# is set (slot-mark.py keep-b): set_active:a keeps that bit. The caller waits for the boot. SET_A is 1 once
# slot a is active. Returns 1 with the reason, and the way on, in WHY.
return_to_a() {
  local t0 go="$TOOLS/edl/.venv/bin/python -W ignore $TF2_REPO/tools/pyfastboot.py cmd"
  SET_A=0
  reboot_armed "$1" '' bootloader || { WHY="could not send the reboot to fastboot; still in slot b's rescue"; return 1; }
  t0=$SECONDS
  sleep 4
  until fb getvar current-slot >/dev/null 2>&1; do
    [ $((SECONDS - t0)) -lt $FASTBOOT_WAIT ] ||
      { WHY="ABL's fastboot did not show up within ${FASTBOOT_WAIT}s; slot b is still active"; return 1; }
    sleep 1
  done
  echo "fastboot after $((SECONDS - t0))s"
  fb cmd set_active:a >/dev/null ||
    { WHY="set_active:a failed; the device waits in fastboot, slot b is still active. $go set_active:a, then $go reboot"; return 1; }
  SET_A=1
  fb cmd reboot >/dev/null ||
    { WHY="slot a is active, but the reboot failed; the device waits in fastboot. $go reboot"; return 1; }
}

# part_dev <ip> <partname>: sets DEV and PSIZE (bytes) of the one partition with that name
part_dev() {
  local r
  r=$(tcmd "$1" "sh /tmp/flashlan.sh part $2") || die "partition lookup: $r"
  DEV=${r%% *}; PSIZE=${r##* }
  [[ $DEV =~ ^/dev/sd[a-z]+[0-9]+$ && $PSIZE =~ ^[0-9]+$ ]] || die "partition lookup for $2: unexpected '$r'"
}

# send_image <ip> <file> <partname>: the file into /tmp/<partname>.img on the device, sha256 checked
send_image() {
  local tmp=/tmp/$3.img want got
  want=$(shasum -a 256 "$2" | cut -d' ' -f1)
  tcmd "$1" "sh /tmp/flashlan.sh recv $FLASH_PORT $tmp" >/dev/null
  sleep 1
  # send and half-close; the device's sum waits for its nc to exit before hashing
  python3 -c '
import socket, sys
s = socket.create_connection((sys.argv[1], int(sys.argv[2])), timeout=30)
with open(sys.argv[3], "rb") as f: s.sendall(f.read())
s.shutdown(socket.SHUT_WR)
while s.recv(4096): pass
' "$1" $FLASH_PORT "$2" || die "send $2 failed"
  got=$(tcmd "$1" "sh /tmp/flashlan.sh sum $tmp" 60) || die "$3: checksum on the device failed: $got; no image written"
  [ "$got" = "$want" ] || die "$3: received sha256 $got != $want; no image written"
  echo "sent $3: sha256 $got"
}

# write_image <ip> <source on the device> <dev> <bytes> <sha256> <partname>: write, then read the
# partition back past the page cache. Returns 1 with the reason in WHY.
write_image() {
  local r
  r=$(tcmd "$1" "sh /tmp/flashlan.sh write $2 $3" 120) || { WHY="$6: write failed: $r"; return 1; }
  r=$(tcmd "$1" "sh /tmp/flashlan.sh readback $3 $4" 60) || { WHY="$6: readback failed: $r"; return 1; }
  [ "$r" = "$5" ] || { WHY="$6: readback sha256 $r != $5"; return 1; }
  echo "wrote $6: readback sha256 $r"
}

# set_rescue_once <ip>: makes the next boot of the disk rootfs stay in rescue, with this repo's tf2-root
# (sent along, so builds that predate it are covered too). Sets ROOTFS to 1, or to 0 without a rootfs.
set_rescue_once() {
  local got r rc
  tcmd "$1" "cat > /tmp/tf2-root <<'XEOF'
$(cat "$TF2_REPO/tf2-root")
XEOF" >/dev/null || die "could not install tf2-root on the device"
  got=$(tcmd "$1" 'sha256sum /tmp/tf2-root | cut -d" " -f1') || die "could not hash /tmp/tf2-root"
  [ "$got" = "$(shasum -a 256 "$TF2_REPO/tf2-root" | cut -d' ' -f1)" ] || die "tf2-root arrived damaged on the device; no image written"
  ROOTFS=0
  r=$(tcmd "$1" 'sh /tmp/tf2-root rescue-once' 30) && rc=0 || rc=$?
  case $rc in
    0) ROOTFS=1; echo "$r" ;;
    2) echo "${r#no rootfs: }: the kernel stays in rescue by itself" ;;
    *) die "could not set rescue-once on the disk rootfs: $r; no image written" ;;
  esac
}

# boot_rootfs <ip>: from slot a's rescue into the disk rootfs; sets NEW
boot_rootfs() {
  local id
  id=$(tcmd "$1" 'cat /proc/sys/kernel/random/boot_id') || die "telnet failed before the reboot into the disk rootfs"
  reboot_armed "$1" '' || die "could not send tf2-reboot before the reboot into the disk rootfs"
  wait_reboot "$1" "$id" ssh || die "the disk rootfs did not come up: $WHY (the screen shows why)"
}
