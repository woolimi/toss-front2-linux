#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# run a shell command on the device over telnet: tsh.sh 'cmd' [wait-seconds]
(sleep 1; printf '%s\n' "$1"; sleep ${2:-4}) | nc 172.16.42.1 23 2>&1 | tr -cd '\11\12\15\40-\176' | sed '1,/^\/sys\/kernel.*# /d'
