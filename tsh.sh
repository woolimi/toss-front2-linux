#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# run a shell command on the device over telnet: tsh.sh 'cmd' [wait-seconds]
# OpenBSD nc (Linux) keeps the session open after its input ends unless -N sends the end on; macOS's nc
# ends the session by itself and has no -N
eof=; [ "$(uname -s)" = Darwin ] || eof=-N
(sleep 1; printf '%s\n' "$1"; sleep ${2:-4}) | nc $eof 172.16.42.1 23 | tr -cd '\11\12\15\40-\176' | sed '1,/^\/sys\/kernel.*# /d'
