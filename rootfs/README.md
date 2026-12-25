# Toss Front 2 root filesystem

Ubuntu 24.04 (noble) arm64 with ROS 2 Jazzy `ros-base`, packed as an ext4 image (label `tf2root`) for the
`userdata` partition. The kernel, its built-in drivers and the initramfs stay in `boot_a`/`vendor_boot_a`;
the image carries no kernel, modules, initramfs-tools or bootloader.

| Command | Role |
|---|---|
| `rootfs/build.sh` | builds `out/rootfs/tf2root.img` (+ `.sha256`, `packages.tsv`) from scratch in Docker (`tf2-rootfs-builder`, privileged, linux/arm64) |
| `rootfs/check.sh` | offline checks of the image: e2fsck, ext4 features for Linux 6.1, units (`systemd-analyze verify`), sshd, sudo, growfs hookup, `ros2 --help`, GPU, Bluetooth, Wi-Fi and audio userspace and firmware, zram swap |
| `install-rootfs.sh [ip]` | writes the image to `userdata` from the initramfs rescue environment (telnet 23) and verifies it |

Settings (mirror, ROS apt source pin, package list, names, sizes) are in `rootfs/config.sh`; files copied
into the image are under `rootfs/overlay/`.

## Image contents

- systemd, systemd-networkd (`eth0` DHCP with the MAC as client id like the rescue's udhcpc, `usb0` 172.16.42.1/24), systemd-resolved, systemd-timesyncd,
  avahi-daemon (`tossfront2.local`). Interface renaming is masked so the kernel names stay.
- openssh-server, key login only. The key is `SSH_PUBKEY` (`config.sh`, default `~/.ssh/id_ed25519.pub`) on the Mac at build time. Host keys
  (ed25519 and ecdsa only) are generated on the first boot (`tf2-ssh-hostkeys.service`).
- User `ubuntu`, sudo without password, `/opt/ros/jazzy/setup.bash` sourced at the top of `~/.bashrc`
  (also for `ssh host cmd`).
- `tf2-usb-gadget.service`: NCM gadget with the initramfs's ids, fixed MACs and fixed bcdDevice
  (`USB_HOST_ADDR`, `USB_DEV_ADDR`, `USB_BCD_DEVICE` in `config.sh`, written to `/etc/tf2-usb.conf` here and in the initramfs); a udev rule
  starts it on each new UDC. macOS sets up an interface for a MAC it has not seen only while the Mac is
  unlocked: the first attach after these MACs change needs the Mac unlocked, later ones do not.
  The initramfs takes a new `USB_BCD_DEVICE` with the next kernel build, an installed rootfs only with
  the next image (`install-rootfs.sh`); until then the two present different bcdDevice values.
- GPU userspace (`GPU_PACKAGES`): Mesa's freedreno driver with EGL, GLES and GBM, and the Adreno SQE microcode
  (`linux-firmware-qualcomm-graphics`, `qcom/a630_sqe.fw.zst`). `ubuntu` is in `video` and
  `render`. Nothing holds the panel, so GL clients draw there through GBM/KMS
  (Ubuntu's `kmscube` is one; it quits on input, so `sleep 600 | kmscube` over ssh). Off-screen rendering on
  `/dev/dri/renderD128` works at any time.
- Local firmware (`FIRMWARE_DIR`, default `HOST_DIR/firmware` on the Mac, `docs/manual.md`, step 2): files that no package has,
  laid out like `/lib/firmware` and copied to `/usr/lib/firmware` (root, 0644) with their sha256 in
  `/etc/tf2-firmware.sha256` (`scripts/install-firmware.sh`; dot files such as `.DS_Store` are left out,
  and a directory with nothing else stops the build). The GPU's zap shader signed for this device goes there as
  `qcom/sm6225/toss-front2/a610_zap.{mdt,b00,b01,b02}`, copied from the device's `/vendor/firmware`; the
  modem image and the WLAN firmware as `qcom/sm6225/toss-front2/modem.{mdt,bNN}` and `wlanmdsp.mbn`,
  copied from its `/vendor/firmware_mnt/image`; the ADSP image as `qcom/sm6225/toss-front2/adsp.{mdt,bNN}`,
  from the same directory; the Wi-Fi board data as
  `ath10k/WCN3990/hw1.0/toss-front2/board-2.bin`, made from that directory's `bdwlan.bin` with
  `scripts/ath10k-board2.py pack bdwlan.bin bus=snoc,qmi-board-id=ff,qmi-chip-id=150,variant=Toss_Front2 board-2.bin`.
  All of it stays out of git. Without the directory the image builds, `rootfs/build.sh` says so, and the
  GPU fails to start on the first GL client, and the modem, Wi-Fi and audio do not start.
- Bluetooth (`BT_PACKAGES`): BlueZ (`bluetoothd`, `bluetoothctl`, `btmgmt`) and the WCN3988's rampatch and
  NVM (`linux-firmware-qualcomm-wireless`, `qca/apbtfw*.tlv.zst`, `qca/apnv*.bin.zst`). `ubuntu` is in
  `bluetooth`. `tf2-bluetooth.service` binds the chip to hci_qca once the filesystem is mounted: the LTS
  kernel holds it back at boot (`hci_uart.qca_defer=1`, `lts/README.md`), and the unit is skipped on a
  kernel without that parameter. The address is `BT_ADDR` in `config.sh`, which goes into the DTB at the
  kernel build, not into the image.
- Wi-Fi (`WIFI_PACKAGES`): iwd for the station (`iwctl`; `ubuntu` reaches it through the `sudo` group),
  systemd-networkd for DHCP on `wlan0` (`30-wlan0.network`), rmtfs and tqftpserv for the modem that hosts
  the Wi-Fi firmware (`lts/README.md`). The packages' `rmtfs.service` and
  `tqftpserv.service` require `qrtr-ns`, which the kernel's own QRTR name service replaces; the overlay's
  units of the same names drop it. `rmtfs.service` runs `rmtfs -r -P -s`: the EFS partitions are read
  into memory and never written, and the unit may only read block devices. iwd's `80-iwd.link` is masked
  like the other renaming `.link` files, so the interface stays `wlan0`. The MAC is `WIFI_ADDR` in
  `config.sh`, which goes into the DTB at the kernel build. `/etc/iwd/main.conf` makes iwd keep the driver's `wlan0`: replacing it,
  iwd's default, failed on one of four boots and left the device without Wi-Fi. iwd starts when `wlan0` appears
  (`90-tf2-wifi.rules`): one that is running earlier can miss the interface. Joining a network:
  `iwctl station wlan0 connect <SSID>`, which asks for the passphrase. Known networks are in `/var/lib/iwd`, which a
  reinstall of the image erases.
- Audio (`AUDIO_PACKAGES`): ALSA (`aplay`, `arecord`, `amixer`, `alsactl`) and the UCM tree.
  `tf2-adsp.service` starts the ADSP once the filesystem is mounted (`lts/README.md`; skipped on a DT
  without its AudioReach node), after which the sound card appears. The card's AudioReach topology,
  `/usr/lib/firmware/qcom/khaje/Toss-Front2-tplg.bin`, is built at image build time from
  `topology/Toss-Front2.m4` and its SLIMbus sub-graph with the audioreach-topology macros (`AUDIOREACH_TOPOLOGY_*` in `config.sh`,
  pinned by commit and sha256; m4 and alsatplg in the builder). The overlay's UCM profile
  (`/usr/share/alsa/ucm2/conf.d/khaje/khaje.conf`) holds the mixer routing as boot sequences, which
  alsactl applies when the card appears (alsa-utils' udev rule): PCM 0 plays to the speaker and PCM 1
  records ADC1 (AMIC1, the stock speaker-mic path; no microphone answers on this board) without further
  setup, PCM 2 records a Bluetooth headset once its link is up (`lts/README.md`, Headset microphone for programs), e.g.
  `speaker-test -D plughw:0,0 -c 2 -t sine -f 1000 -l 1`. `ubuntu` is in `audio`. Without a sound server one program plays at a time.
  **Volume:** the speaker's control, `RX_RX2 Digital Volume`, reaches +40 dB, and the amplifier has no gain control. It starts at
  50 (-34 dB; 84 is 0 dB); keep it at 60 or lower.
- Camera (`CAMERA_PACKAGES`): v4l-utils (`media-ctl`, `v4l2-ctl`) for the CAMSS pipelines of the two front
  cameras (`lts/README.md`).
- Board peripherals (`PERIPH_PACKAGES`): libgpiod's tools
  (`gpioinfo`, `gpioget`, `gpioset`, version 1.6) for the named TLMM and expander lines (`lts/README.md`);
  they need root. The UARTs (`/dev/ttyHS2`-`ttyHS4`) belong to `dialout`, which `ubuntu` is in.
- Swap (`MEMORY_PACKAGES`): systemd-zram-generator makes `/dev/zram0` a swap device at every boot, half the RAM
  (about 1.3 GB), zstd, priority 100 (`/etc/systemd/zram-generator.conf.d/90-tf2.conf`). There is no swap file or
  partition on the disk. `sysctl.d/90-tf2-zram.conf` sets `vm.swappiness = 150`, which weighs a page from zram
  as about three times as fast as a read from the UFS, and `vm.page-cluster = 0` (no swap read-ahead). `swapon`
  and `zramctl` show the device.
- Status LEDs (`/etc/tmpfiles.d/tf2-led.conf`), all behind one lens, so colours lit together mix:

  | Light | Meaning |
  |---|---|
  | steady green | Ubuntu is up (tmpfiles sets the green trigger to `default-on` and turns yellow off) |
  | yellow with green blinking into it | initramfs or rescue: `init` lights yellow, the device tree gives green the `heartbeat` trigger |
  | red | kernel panic (`panic` trigger) |

  For the heartbeat under Ubuntu, until the next boot:
  `echo heartbeat | sudo tee /sys/class/leds/green/trigger`; for good, put `heartbeat` in place of `default-on` in
  `/etc/tmpfiles.d/tf2-led.conf`.
- `tf2-rescue`: creates `/.tf2-rescue-once` and reboots; the initramfs then stays in rescue once.
- `/etc/build-stamp` → `/run/tf2-build-stamp`, filled from `tf2.build=` on the kernel command line.
- `tf2-cpufreq.service`: selects the `schedutil` governor on every cpufreq policy before `sysinit.target`.
  The kernel boots with `userspace`, which keeps the bootloader's frequency (the initramfs and rescue run
  at it). With `/etc/tf2-cpufreq-off` on this filesystem the unit is skipped; from rescue:
  `mkdir -p /mnt/r && mount $(tf2-root find) /mnt/r && touch /mnt/r/etc/tf2-cpufreq-off && umount /mnt/r`.
- `tf2-slimbus.service`: arms the SLIMbus controller, over which a Bluetooth headset's microphone comes, once the ADSP
  runs (`lts/README.md`). With `/etc/tf2-slimbus-off` on this filesystem the unit is skipped from the next boot on.
  `bluetooth.service.d/tf2-offload-codecs.conf` lets SCO sockets choose the chip's audio port.
- `/etc/systemd/system.conf.d/tf2-watchdog.conf`: `RebootWatchdogSec=30s`. systemd-shutdown leaves the
  hardware watchdog running into the kernel's restart (`watchdog.stop_on_reboot=0` on the command line),
  so a reboot that hangs with a CPU busy is reset after 30 s (the counter runs at full rate only while a
  CPU is out of WFI; measured with WFI only, not with every CPU in deep idle). The qcom wdt keeps at most
  about 32 s (a 20-bit bite register at the driver's 32000 ticks per second) and truncates a longer
  timeout without an error. The rescue's `reboot -f` (tf2-reboot) and flash-lan.sh arm it through
  its registers with a 30 s bite (counted while a CPU is out of WFI).
- `/etc/systemd/logind.conf.d/tf2-powerkey.conf`: `HandlePowerKey=ignore`, `HandlePowerKeyLongPress=poweroff`. A short
  press of the power key does not shut the board down (the key event still reaches its input device); a long press does.
- Quiet panel: it is black after the bootloader's picture and nothing is printed on it, so that a program can take it without
  text before its first picture; the green LED tells that Ubuntu is up. The kernel command line
  of the product image (`lts/README.md`, "Boot messages") starts it, `system.conf.d/tf2-quiet.conf` (`ShowStatus=no`),
  `sysctl.d/90-tf2-console.conf` (`kernel.printk`) and `logind.conf.d/tf2-vt.conf` with a disabled `getty@tty1`
  keep it. The messages are in `journalctl -b`; a panic leaves no record (`lts/README.md`, "Boot messages").
- Installed but off: `lttng-sessiond` (comes with ROS 2; `sudo systemctl start lttng-sessiond` before a trace), `e2scrub`
  (LVM only), the `apt-daily` and `motd-news` timers.
- The initramfs mounts the filesystem read-only and switches to `/sbin/init` (systemd); systemd checks
  it, remounts it read-write from fstab and grows it to the partition (`x-systemd.growfs`) on boot.
  `/etc/machine-id` is empty and is generated on the first boot.

## Install

`install-rootfs.sh` refuses unless PID 1 on the device is busybox (rescue environment), `PARTNAME=userdata`
matches exactly one partition, the image fits it, the image is the built `tf2root` ext4 image, and the
partition is unmounted (it unmounts it first, matching mounts by device number). It streams the image
gzip-compressed over nc into `gunzip | dd` and reads it back with `O_DIRECT` to compare sha256. The first
MiB, which holds the ext4 superblock, is zeroed before anything else and written last, after the rest has
been read back intact: an interrupted install leaves a partition the initramfs does not take as a rootfs,
so the next boot stays in rescue.

Tests: `python3 -m unittest tests/test_install_rootfs.py tests/test_tf2_net.py` (the busybox helper test uses the `tf2-build` image).

## Data partition

The partition named `super` (5 GiB) holds an ext4 filesystem labelled `tf2data`, which the image's fstab
mounts at `/data` by label with `nofail`: without it the system boots as usual and `/data` is missing.
`install-rootfs.sh` does not touch it. ABL only looks for the GPT entry's name, so the name stays. To create the
filesystem (this erases `/data`), under Ubuntu:

```bash
sudo umount /data; sudo mkfs.ext4 -L tf2data /dev/disk/by-partlabel/super && sudo systemctl daemon-reload && sudo systemctl start data.mount
```

The partition `metadata` (64 MiB) is unused.

## Slots

| Slot | Content |
|---|---|
| a | `boot_a`, `vendor_boot_a`: the kernel that starts Ubuntu from `userdata` |
| b | the same kernel with `tf2.rescue` on its command line (`vendor_boot_rescue.img` of the LTS build): always the rescue, on the micro-USB link and the LAN |

ABL counts down the retries of an active slot that is not marked successful. At 0 it marks the slot
unbootable and switches to the other one, which must be successful and not unbootable. Slot a is on such a trial
while `flash-lan.sh` checks a new kernel (with `--trial` until `slot-mark.py good`) and during `slot-b.sh enter` and
`return`. Once marked good, a slot a that hangs or crashes later does not fall back by itself.

- With no bootable slot ABL shows the Toss error picture ("A problem occurred for a moment, please reboot"). It
  does not open fastboot, a power cycle changes nothing, and only EDL helps. `slot-mark.py` refuses the commands
  that would lead there, except the untested `to-a` below.
- Slot b is marked successful too, so ABL does not count its boots. A slot b that crashes restarts forever.
- Fastboot's `set_active:b` clears slot b's successful bit; `set_active:a` changes nothing about it. Slot b must
  therefore be marked before slot a goes on trial again, or a slot a that does not come up ends at the Toss error
  picture. `slot-b.sh return`, and `flash-lan.sh` started from slot b, do that with `slot-mark.py keep-b` in slot b's
  rescue, and run `slot-mark.py fallback-on` as well once slot a answers.
- A switch by ABL (fallback or fastboot's `set_active`) rewrites the slot attributes and type GUIDs on LUN 0, 1,
  2 and 4 and moves the UFS boot LUN (1 for slot a, 2 for slot b). `slot-mark.py` therefore never writes the
  active bit.

| Command | Role |
|---|---|
| `slot-mark.py show [ip]` | attributes of both slots and what they mean (from a rescue) |
| `slot-b.sh write --images out-lts` | refresh slot b with the kernel slot a runs, after `flash-lan.sh --images out-lts` has marked it good |
| `slot-b.sh enter` | boot slot b: trial on slot a, then watchdog resets until ABL falls back (about 8 reboots, 3 minutes) |
| `slot-b.sh return` | from slot b back to slot a through fastboot (micro-USB link), slot b marked as the fallback before it |

By hand, the return is `slot-mark.py keep-b`, then `reboot -f bootloader` in the rescue shell (`tf2-reboot`, which arms the watchdog; a restart
that hangs would otherwise need a power cycle), then on the Mac, in this repository:

```bash
TOOLS_DIR=$(. rootfs/config.sh; printf %s "$TOOLS_DIR")
"$TOOLS_DIR/edl/.venv/bin/python" -W ignore tools/pyfastboot.py cmd set_active:a
"$TOOLS_DIR/edl/.venv/bin/python" -W ignore tools/pyfastboot.py cmd reboot
```

and `slot-mark.py fallback-on` and `slot-mark.py good` once slot a's rescue runs. `slot-b.sh` sends `tf2-reboot` to rescues that lack the `bootloader`
argument. From Ubuntu, `sudo systemctl reboot --reboot-argument=bootloader` opens fastboot.

`slot-mark.py to-a` is the only way back that would work over the LAN alone, and it is untested: it marks slot a
successful and uses up slot b's retries, so that ABL should fall back to slot a. If ABL does not, the device
stops at the Toss error picture and needs EDL, with the saved GPT areas of LUN 0, 1, 2 and 4 written back and the
boot LUN set to 1.

## Recovery

| State | Way out |
|---|---|
| New kernel on slot a does not come up | ABL reaches slot b's rescue when the retries run out. `flash-lan.sh --images <known-good>` there repairs slot a (micro-USB link) |
| Ubuntu starts but is broken | `sudo tf2-rescue` over ssh, then `install-rootfs.sh` |
| Ubuntu hangs without ssh | EDL: no key is known to open the rescue or fastboot. With the first MiB of `userdata` zeroed the initramfs stays in rescue (untested through EDL) |
| Toss error picture | EDL: the GPT areas of LUN 4 saved by `slot-mark.py dump`, if only the attributes are wrong |
| Slot b restarts forever | EDL |

EDL takes one `edl.py` run per entry: the loader loses the USB link when the program ends, and a second run hangs.
Everything for one recovery goes into a single run. After a `slot-mark.py` write went wrong, both copies of
the LUN 4 GPT go back from `GPT_DUMP_DIR/<time>/` (`config.sh`): `primary-lba0-5.bin` at sector 0 and
`backup-lba786427-786431.bin` at sector 786427, one EDL entry each (`docs/manual.md`, "No bootable slot").

The stock contents of what slot b and `/data` replace are in `HOST_DIR/stock` (`docs/manual.md`, step 3). This puts them back
(untested, and only a part of the way back to the stock system, which the manual does not cover). With `HOST_DIR` and `edl` from that step:

```bash
(cd "$HOST_DIR"/stock && shasum -a 256 -c SHA256SUMS) &&
  mkdir "$HOST_DIR"/restore &&
  cp "$HOST_DIR"/stock/{super,boot_b,vendor_boot_b,init_boot_b,dtbo_b,vbmeta_b}.img "$HOST_DIR"/restore/ &&
  edl wl "$HOST_DIR"/restore
```

This erases `/data` and the rescue in slot b. Android then uses `userdata` as its own `/data` and changes the
filesystem's features, after which the LTS kernel cannot mount it: `install-rootfs.sh` brings Ubuntu back.
