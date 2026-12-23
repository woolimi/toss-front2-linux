#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# install-firmware.sh <firmware dir> <tree>: copy the local firmware tree (laid out like /lib/firmware) to
# <tree>/usr/lib/firmware (/lib -> usr/lib) as root-owned, world-readable files, and list each with its
# sha256 in <tree>/etc/tf2-firmware.sha256 (paths relative to /usr/lib/firmware). Dot files and dot
# directories (Finder's .DS_Store, ._*, .git) are left out. A directory with nothing else is refused. mkimage.sh runs it as root.
set -euo pipefail
SRC=$1; TREE=$2
list=$(cd "$SRC" && find . -type f -not -path '*/.*' | sed 's#^\./##' | LC_ALL=C sort)
[ -n "$list" ] || { echo "install-firmware: $SRC has no firmware files" >&2; exit 1; }
while read -r f; do
  install -D -m 0644 -o root -g root "$SRC/$f" "$TREE/usr/lib/firmware/$f"
done <<< "$list"
(cd "$TREE/usr/lib/firmware" && xargs -d '\n' sha256sum <<< "$list") > "$TREE/etc/tf2-firmware.sha256"
echo "$(wc -l <<< "$list" | tr -d ' ') files"
