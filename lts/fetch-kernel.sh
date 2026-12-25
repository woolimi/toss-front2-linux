#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Runs inside tf2-build with the source volume on /src: puts the kernel of lts/kernel.env at
# /src/linux-$KVER with the tf2 patches applied. Downloads and unpacks only what is missing;
# the tarball must match the pinned SHA-256. Running it again changes nothing.
set -e
T=/tf2
. $T/lts/kernel.env
cd /src
tar=linux-$KVER.tar.xz
if [ ! -d linux-$KVER ]; then
  if ! echo "$KSHA256  $tar" | sha256sum -c --quiet 2>/dev/null; then
    echo "downloading $KURL"
    python3 -c 'import sys, urllib.request; urllib.request.urlretrieve(sys.argv[1], sys.argv[2])' "$KURL" "$tar.part"
    echo "$KSHA256  $tar.part" | sha256sum -c --quiet || { echo "$tar: SHA-256 mismatch" >&2; rm -f "$tar.part"; exit 1; }
    mv "$tar.part" "$tar"
  fi
  rm -rf linux-$KVER.unpack && mkdir linux-$KVER.unpack
  tar -xf "$tar" -C linux-$KVER.unpack
  mv linux-$KVER.unpack/linux-$KVER linux-$KVER && rmdir linux-$KVER.unpack
fi
python3 $T/patch/apply-boot-wdt.py /src/linux-$KVER
python3 $T/patch/apply-cpuidle-default-off.py /src/linux-$KVER
python3 $T/patch/apply-panel-kd070d76.py /src/linux-$KVER
python3 $T/patch/apply-lpg-pm6125.py /src/linux-$KVER
python3 $T/patch/apply-ilitek-reset.py /src/linux-$KVER
python3 $T/patch/apply-dispcc-sm6375.py /src/linux-$KVER
python3 $T/patch/apply-ubwc-khaje.py /src/linux-$KVER
python3 $T/patch/apply-msm-display.py /src/linux-$KVER
python3 $T/patch/apply-gpucc-khaje.py /src/linux-$KVER
python3 $T/patch/apply-adreno-khaje.py /src/linux-$KVER
python3 $T/patch/apply-hci-qca.py /src/linux-$KVER
python3 $T/patch/apply-pd-mapper-khaje.py /src/linux-$KVER
python3 $T/patch/apply-audio-khaje.py /src/linux-$KVER
python3 $T/patch/apply-camera-khaje.py /src/linux-$KVER
python3 $T/patch/apply-ope-khaje.py /src/linux-$KVER
python3 $T/patch/apply-gcc-khaje.py /src/linux-$KVER
python3 $T/patch/apply-tlmm-khaje.py /src/linux-$KVER
python3 $T/patch/apply-slimbus-khaje.py /src/linux-$KVER
python3 $T/patch/apply-bt-sco-khaje.py /src/linux-$KVER
echo "linux-$KVER ready"
