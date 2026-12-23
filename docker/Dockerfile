# SPDX-License-Identifier: GPL-2.0-only
# tf2-build: the kernel build image (build-lts.sh, build.sh, tests). docker build -t tf2-build docker
FROM debian:trixie
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential bc bison flex libssl-dev libelf-dev cpio kmod git ca-certificates \
    python3 device-tree-compiler mkbootimg android-sdk-libsparse-utils lz4 xz-utils \
    gzip rsync u-boot-tools pmbootstrap sudo busybox-static && rm -rf /var/lib/apt/lists/*
WORKDIR /work
