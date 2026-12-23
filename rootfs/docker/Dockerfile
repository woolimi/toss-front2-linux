# SPDX-License-Identifier: GPL-2.0-only
FROM ubuntu:24.04
RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      mmdebstrap e2fsprogs ca-certificates curl ubuntu-keyring util-linux mount python3-minimal \
      m4 alsa-utils \
 && rm -rf /var/lib/apt/lists/*
