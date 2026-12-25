#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Runs inside tf2-rootfs-builder (privileged, linux/arm64): build the root tree with mmdebstrap,
# then pack it with mke2fs -d into /out/$IMAGE_NAME. Inputs: /tf2/rootfs (this directory, ro),
# /keys/authorized_keys (ro), env ROOTFS_STAMP (build id written to /etc/tf2-rootfs-build), and
# the local firmware tree on /firmware (ro) when rootfs/build.sh found FIRMWARE_DIR.
set -euo pipefail
. /tf2/rootfs/config.sh
TREE=/work/tree
STAGE=/work/stage
IMG=/out/$IMAGE_NAME
log() { echo "[mkimage $(date -u +%H:%M:%S)] $*"; }
die() { echo "mkimage: $*" >&2; exit 1; }

rm -rf "$TREE" "$STAGE"; mkdir -p "$STAGE"

# inputs staged inside the container: root-owned copies with the modes the image needs
curl -fsSL -o "$STAGE/ros2-apt-source.deb" "$ROS_APT_SOURCE_URL"
echo "$ROS_APT_SOURCE_SHA256  $STAGE/ros2-apt-source.deb" | sha256sum -c --quiet || die "ros2-apt-source sha256 mismatch"
# the sound card's AudioReach topology: topology/Toss-Front2.m4 over the pinned macros (alsatplg reports
# the codec DMA widgets as undefined: they are the kernel's, not the topology's)
curl -fsSL -o "$STAGE/audioreach-topology.tar.gz" "$AUDIOREACH_TOPOLOGY_URL"
echo "$AUDIOREACH_TOPOLOGY_SHA256  $STAGE/audioreach-topology.tar.gz" | sha256sum -c --quiet || die "audioreach-topology sha256 mismatch"
mkdir "$STAGE/art"; tar xzf "$STAGE/audioreach-topology.tar.gz" --strip-components=1 -C "$STAGE/art"
m4 -I "$STAGE/art" -I /tf2/rootfs/topology /tf2/rootfs/topology/Toss-Front2.m4 > "$STAGE/tplg.conf"
alsatplg -c "$STAGE/tplg.conf" -o "$STAGE/tplg.bin" 2>"$STAGE/alsatplg.log" || { cat "$STAGE/alsatplg.log"; die "alsatplg failed"; }
cp -r --no-preserve=ownership /tf2/rootfs/overlay "$STAGE/overlay"
chown -R root:root "$STAGE/overlay"
echo "$TF2_HOSTNAME" > "$STAGE/overlay/etc/hostname"
sed -i "s/^127\.0\.1\.1 .*/127.0.1.1 $TF2_HOSTNAME/" "$STAGE/overlay/etc/hosts"
sed -i "s/^ubuntu ALL=/$TF2_USER ALL=/" "$STAGE/overlay/etc/sudoers.d/90-tf2"
chmod 0440 "$STAGE/overlay/etc/sudoers.d/90-tf2"
printf 'USB_HOST_ADDR=%s\nUSB_DEV_ADDR=%s\nUSB_BCD_DEVICE=%s\n' "$USB_HOST_ADDR" "$USB_DEV_ADDR" "$USB_BCD_DEVICE" > "$STAGE/overlay/etc/tf2-usb.conf"
install -m 0644 /keys/authorized_keys "$STAGE/authorized_keys"
install -m 0755 /tf2/rootfs/scripts/customize.sh "$STAGE/customize.sh"

log "mmdebstrap $SUITE ($MIRROR)"
mmdebstrap --mode=root --variant=minbase --architectures=arm64 \
  --aptopt='APT::Install-Recommends "false"' \
  --include="$(echo $PACKAGES | tr ' ' ',')" \
  --customize-hook="sync-in $STAGE/overlay /" \
  --customize-hook="mkdir -p \"\$1/tmp/tf2\"" \
  --customize-hook="copy-in $STAGE/ros2-apt-source.deb $STAGE/authorized_keys $STAGE/customize.sh /tmp/tf2" \
  --customize-hook="chroot \"\$1\" /tmp/tf2/customize.sh $TF2_USER \"$ROS_PACKAGES\" $ROS_DISTRO" \
  "$SUITE" "$TREE" \
  "deb $MIRROR $SUITE $COMPONENTS" \
  "deb $MIRROR $SUITE-updates $COMPONENTS" \
  "deb $MIRROR $SUITE-security $COMPONENTS"

log "finishing the tree"
# files mmdebstrap manages during the build: set their final form after it is done
rm -f "$TREE/etc/apt/apt.conf.d/99mmdebstrap" "$TREE/etc/apt/sources.list"
cat > "$TREE/etc/apt/sources.list.d/ubuntu.sources" <<SRC
Types: deb
URIs: $MIRROR
Suites: $SUITE $SUITE-updates $SUITE-security
Components: $COMPONENTS
Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg
SRC
cp "$STAGE/overlay/etc/hostname" "$STAGE/overlay/etc/hosts" "$TREE/etc/"
ln -sfn ../run/systemd/resolve/stub-resolv.conf "$TREE/etc/resolv.conf"
: > "$TREE/etc/machine-id"
rm -f "$TREE/var/lib/dbus/machine-id"; ln -s /etc/machine-id "$TREE/var/lib/dbus/machine-id"
rm -f "$TREE"/etc/ssh/ssh_host_*
rm -rf "$TREE"/tmp/* "$TREE"/var/tmp/* "$TREE"/var/cache/apt/*.bin "$TREE"/var/lib/apt/lists/* "$TREE"/var/cache/apt/archives/*.deb
find "$TREE/var/log" -type f -exec truncate -s 0 {} +
printf 'stamp=%s\nsuite=%s\nros=%s\n' "${ROOTFS_STAMP:-unknown}" "$SUITE" "$ROS_DISTRO" > "$TREE/etc/tf2-rootfs-build"

# local firmware (scripts/install-firmware.sh); /etc/tf2-firmware.sha256 stays empty without it
: > "$TREE/etc/tf2-firmware.sha256"
if [ -d /firmware ]; then
  n=$(/tf2/rootfs/scripts/install-firmware.sh /firmware "$TREE") || die "local firmware not installed"
  log "local firmware: $n"
else
  log "no local firmware"
fi

install -D -m 0644 "$STAGE/tplg.bin" "$TREE/usr/lib/firmware/$TOPOLOGY_FIRMWARE"
log "topology: $TOPOLOGY_FIRMWARE ($(stat -c %s "$STAGE/tplg.bin") bytes)"

# guards: nothing kernel-side in the image
bad=$(dpkg-query --admindir="$TREE/var/lib/dpkg" -W -f='${Package} ${db:Status-Abbrev}\n' $FORBIDDEN_PACKAGES 2>/dev/null | awk '$2 ~ /^i/ {print $1}' || true)
[ -z "$bad" ] || die "forbidden packages installed: $bad"
[ -z "$(ls -A "$TREE/lib/modules" 2>/dev/null)" ] || die "kernel modules present in /lib/modules"
[ -z "$(ls -A "$TREE/boot" 2>/dev/null)" ] || die "/boot is not empty"

dpkg-query --admindir="$TREE/var/lib/dpkg" -W -f='${Package}\t${Version}\t${Installed-Size}\n' | sort > /out/packages.tsv

# size the image just above the content; the device grows it to the partition on boot
files=$(find "$TREE" -xdev | wc -l)
used=$(du -sx --block-size=4096 "$TREE" | cut -f1)
size=$(( (used * 4096 * (100 + FREE_PERCENT) / 100 + files * 256 + 160 * 1024 * 1024) / (4 << 20) * (4 << 20) ))
log "tree: $files files, $((used * 4096 >> 20)) MiB used"
rm -f "$IMG"
for try in 1 2 3 4 5; do
  inodes=$(( files * 5 / 4 + 4096 ))
  inode_opt=(-i "$INODE_RATIO"); [ $(( size / INODE_RATIO )) -ge "$inodes" ] || inode_opt=(-N "$inodes")
  truncate -s "$size" "$IMG.tmp"
  if mke2fs -q -F -t ext4 -L "$FS_LABEL" -m 1 -I 256 "${inode_opt[@]}" \
       -E lazy_itable_init=0,lazy_journal_init=0,root_owner=0:0 -d "$TREE" "$IMG.tmp" 2>/work/mke2fs.err; then
    break
  fi
  log "mke2fs at $((size >> 20)) MiB failed ($(tail -1 /work/mke2fs.err)); growing 10%"
  rm -f "$IMG.tmp"; size=$(( size * 11 / 10 / (4 << 20) * (4 << 20) ))
done
[ -f "$IMG.tmp" ] || die "mke2fs failed: $(cat /work/mke2fs.err)"
e2fsck -fn "$IMG.tmp" >/work/fsck.log 2>&1 || { cat /work/fsck.log; die "e2fsck reports errors"; }
mv "$IMG.tmp" "$IMG"
sha256sum "$IMG" | cut -d' ' -f1 > "$IMG.sha256"
log "image $IMG: $((size >> 20)) MiB, $(dumpe2fs -h "$IMG" 2>/dev/null | sed -n 's/^Filesystem features: *//p')"
rm -rf "$TREE" "$STAGE"
