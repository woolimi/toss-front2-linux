#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
# Runs inside the new root (chroot) as mmdebstrap's last customize hook.
# usage: customize.sh <user> "<ros packages>" <ros distro>
set -eux
U=$1; ROS_PACKAGES=$2; ROS_DISTRO=$3
export DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8
I=/tmp/tf2

# ROS 2 apt source (keyring + /etc/apt/sources.list.d/ros2.sources), then ros-base
dpkg -i $I/ros2-apt-source.deb
apt-get update
apt-get install -y --no-install-recommends $ROS_PACKAGES

# user: key-only login (password field '*' is not "locked", so sshd accepts the key), sudo NOPASSWD
useradd -m -s /bin/bash -G sudo,adm,dialout,video,render,audio,plugdev,users,bluetooth "$U"
usermod -p '*' "$U"
install -d -m 700 -o "$U" -g "$U" /home/$U/.ssh
install -m 600 -o "$U" -g "$U" $I/authorized_keys /home/$U/.ssh/authorized_keys
visudo -cf /etc/sudoers.d/90-tf2
# ROS environment for interactive shells and for `ssh host cmd` (sourced before .bashrc's
# non-interactive return)
{ echo "source /opt/ros/$ROS_DISTRO/setup.bash"; cat /home/$U/.bashrc; } > /tmp/bashrc
install -m 644 -o "$U" -g "$U" /tmp/bashrc /home/$U/.bashrc

echo LANG=C.UTF-8 > /etc/default/locale
ln -sfn /run/tf2-build-stamp /etc/build-stamp
systemctl enable systemd-networkd.service systemd-resolved.service systemd-timesyncd.service \
  avahi-daemon.service tf2-usb-gadget.service tf2-ssh-hostkeys.service tf2-build-stamp.service \
  tf2-cpufreq.service tf2-bluetooth.service bluetooth.service rmtfs.service tqftpserv.service iwd.service \
  tf2-adsp.service tf2-slimbus.service
# Off: the login prompt on the panel, LTTng's session daemon (ROS 2 brings it; `sudo systemctl start
# lttng-sessiond` before a trace), e2scrub, which works on LVM volumes only, and the timers that fetch package lists
# and Ubuntu's news by themselves
systemctl disable getty@tty1.service lttng-sessiond.service e2scrub_reap.service e2scrub_all.timer \
  apt-daily.timer apt-daily-upgrade.timer motd-news.timer
apt-get clean
rm -rf $I /tmp/bashrc
