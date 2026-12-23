#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# rootfs/check.sh: offline checks of out/rootfs/tf2root.img in Docker (no device needed).
set -euo pipefail
cd "$(dirname "$0")/.."
. rootfs/config.sh
[ -f "$OUT_DIR/$IMAGE_NAME" ] || { echo "rootfs/check: $OUT_DIR/$IMAGE_NAME missing; run rootfs/build.sh" >&2; exit 1; }
docker build -q --platform linux/arm64 -t "$BUILDER_IMAGE" rootfs/docker >/dev/null
keys=$(mktemp -d); trap 'rm -rf "$keys"; docker rm -f "$CHECK_CONTAINER" >/dev/null 2>&1 || true' EXIT
cp "$SSH_PUBKEY" "$keys/authorized_keys"
# a copy for the container: Docker Desktop can show a file that has just grown cut at its old size
cp -R rootfs "$keys/rootfs"
docker rm -f "$CHECK_CONTAINER" >/dev/null 2>&1 || true
docker run --rm --name "$CHECK_CONTAINER" --privileged --platform linux/arm64 \
  -v "$keys/rootfs:/tf2/rootfs:ro" -v "$keys:/keys:ro" -v "$PWD/$OUT_DIR:/out:ro" \
  "$BUILDER_IMAGE" /tf2/rootfs/scripts/check-image.sh
