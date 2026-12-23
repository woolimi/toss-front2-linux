#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# rootfs/build.sh: build the Toss Front 2 root filesystem image (Ubuntu noble arm64 + ROS 2) from
# scratch in Docker on the Mac. Output: out/rootfs/tf2root.img (+ .sha256, packages.tsv).
# The authorized ssh key is the Mac's ~/.ssh/id_ed25519.pub, read now and baked into the image only.
set -euo pipefail
cd "$(dirname "$0")/.."
. rootfs/config.sh
die() { echo "rootfs/build: $*" >&2; exit 1; }

[ -r "$SSH_PUBKEY" ] || die "$SSH_PUBKEY missing"
[ "$(grep -c . "$SSH_PUBKEY")" = 1 ] && grep -qE '^ssh-ed25519 [A-Za-z0-9+/=]+( .*)?$' "$SSH_PUBKEY" \
  || die "$SSH_PUBKEY is not a single ssh-ed25519 public key"

t0=$SECONDS
docker build -q --platform linux/arm64 -t "$BUILDER_IMAGE" rootfs/docker >/dev/null
mkdir -p "$OUT_DIR"
keys=$(mktemp -d); trap 'rm -rf "$keys"; docker rm -f "$BUILD_CONTAINER" >/dev/null 2>&1 || true' EXIT
cp "$SSH_PUBKEY" "$keys/authorized_keys"
# a copy for the container: Docker Desktop can show a file that has just grown cut at its old size
cp -R rootfs "$keys/rootfs"
stamp="$(date -u +%Y%m%dT%H%M%SZ) $(git rev-parse --short HEAD)$(git diff --quiet HEAD -- rootfs || echo -dirty)"
# local firmware (FIRMWARE_DIR, outside the repo): mounted only when it is there
# (dot files and dot directories such as Finder's .DS_Store or .git are left out)
fw=()
if [ -d "$FIRMWARE_DIR" ]; then
  files=$(cd "$FIRMWARE_DIR" && find . -type f -not -path '*/.*' | sed 's#^\./##' | sort | tr '\n' ' ')
  [ -n "$files" ] || { echo "rootfs/build: local firmware directory $FIRMWARE_DIR is empty" >&2; exit 1; }
  fw=(-v "$FIRMWARE_DIR:/firmware:ro")
  echo "rootfs/build: local firmware from $FIRMWARE_DIR: $files"
else
  echo "rootfs/build: no local firmware directory $FIRMWARE_DIR (FIRMWARE_DIR in rootfs/config.sh):" \
       "the image has no GPU zap shader and the GPU will not start"
fi
docker rm -f "$BUILD_CONTAINER" >/dev/null 2>&1 || true
docker run --rm --name "$BUILD_CONTAINER" --privileged --platform linux/arm64 \
  -e ROOTFS_STAMP="$stamp" \
  -v "$keys/rootfs:/tf2/rootfs:ro" -v "$keys:/keys:ro" -v "$PWD/$OUT_DIR:/out" ${fw[@]+"${fw[@]}"} \
  "$BUILDER_IMAGE" /tf2/rootfs/scripts/mkimage.sh
echo "rootfs/build: $OUT_DIR/$IMAGE_NAME ($(du -h "$OUT_DIR/$IMAGE_NAME" | cut -f1) on disk," \
     "$(( $(wc -c < "$OUT_DIR/$IMAGE_NAME") >> 20 )) MiB), $(wc -l < "$OUT_DIR/packages.tsv" | tr -d ' ') packages, $((SECONDS - t0))s"
