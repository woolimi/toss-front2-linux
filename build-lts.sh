#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# build-lts.sh [volume]  (on the Mac) -> out-lts/: Image, DTB, vendor_ramdisk.gz, boot_v4.img,
# vendor_boot_v4.img and vendor_boot_rescue.img of the mainline LTS kernel (lts/README.md). Creates the source volume (default
# tf2-src-next) if it is missing, fetches and patches the kernel (lts/fetch-kernel.sh), then runs
# build.sh lts. out/ and the 6.1 build are not touched.
set -e
cd "$(dirname "$0")"
VOL=${1:-tf2-src-next}
# the stock dtbo (dtbo_b) for the overlay check: STOCK_DTBO, STOCK_DTBO_SHA256
. rootfs/config.sh
[ "$VOL" != tf2-src ] || { echo "tf2-src holds the 6.1 tree; use another volume" >&2; exit 1; }
[ -f "$STOCK_DTBO" ] || { echo "$STOCK_DTBO missing (STOCK_DTBO in rootfs/config.sh, docs/manual.md)" >&2; exit 1; }
echo "$STOCK_DTBO_SHA256  $STOCK_DTBO" | shasum -a 256 -c --quiet ||
  { echo "$STOCK_DTBO: not the stock dtbo_b (SHA-256 differs)" >&2; exit 1; }
docker volume inspect "$VOL" >/dev/null 2>&1 || docker volume create "$VOL" >/dev/null
mkdir -p out-lts
cp "$STOCK_DTBO" out-lts/stock_overlay.dtbo
docker run --rm -v "$PWD":/tf2 -v "$VOL":/src tf2-build bash /tf2/lts/fetch-kernel.sh
docker run --rm -v "$PWD":/tf2 -v "$VOL":/src tf2-build bash /tf2/build.sh lts
