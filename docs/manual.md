# Installation manual

From a stock Toss Front 2 and a Mac to Ubuntu running from the device's disk, on the network, with ssh.
Follow the steps in order. Each step names the partitions it writes; steps marked **[hands on the
device]** need you at the device. Read [the safety rules](../README.md#safety-rules) first.

Steps 1 to 6 change nothing on the device. Step 3 saves the partitions the later steps overwrite. A full
backup of the device and the way back to the stock system are outside this manual. The install never writes
`persist`, the modem's EFS partitions (`modemst1`, `modemst2`, `fsg`, `fsc`) or a firmware partition.

**Which devices.** The unlock of step 7 worked on three devices with the stock versions 1.603.10 and
1.607.1. From 1.609.1 on the bootloader is reported to overwrite the unlock flags; this manual has no way in
for those. Read the version in the stock settings (device information) with the network
disconnected, and keep the stock system offline from then on: an update can take the device past the
versions that work.

| Step | Writes on the device |
|---|---|
| [1. Host tools](#1-host-tools) | nothing |
| [2. Host directory](#2-host-directory) | nothing |
| [3. EDL and the files later steps need](#3-edl-and-the-files-later-steps-need) | nothing (reads) |
| [4. Settings](#4-settings) | nothing |
| [5. Kernel and boot images](#5-kernel-and-boot-images) | nothing |
| [6. Root filesystem image](#6-root-filesystem-image) | nothing |
| [7. Unlock](#7-unlock) | `smraw` |
| [8. First flash of slot a](#8-first-flash-of-slot-a) | `vbmeta_a`, `boot_a`, `vendor_boot_a`; with the change of slot the GPT of LUN 0, 1, 2 and 4 and the UFS boot LUN |
| [9. First boot and the USB link](#9-first-boot-and-the-usb-link) | nothing |
| [10. GPT dump and slot a's state](#10-gpt-dump-and-slot-as-state) | GPT attributes of `boot_a` |
| [11. Ubuntu on the disk](#11-ubuntu-on-the-disk) | `userdata` |
| [12. First Ubuntu boot and ssh](#12-first-ubuntu-boot-and-ssh) | nothing |
| [13. Rescue on slot b](#13-rescue-on-slot-b) | `boot_b`, `init_boot_b`, `dtbo_b`, `vbmeta_b`, `vendor_boot_b`, GPT attributes of `boot_b` |
| [14. Network and /data](#14-network-and-data) | `super` (only for `/data`) |
| [15. Updates](#15-updates) | `boot_a`, `vendor_boot_a`, GPT attributes of `boot_a`, `userdata`, slot b as above |
| [16. Recovery](#16-recovery) | depends on the state |

## 1. Host tools

The scripts run on macOS on Apple silicon: they use macOS commands (`networksetup`, `ifconfig`, BSD `ping`
and `nc`, `shasum`), and the build images are arm64 Linux images that Docker runs natively there.

**Linux host.** The scripts that reach the device also run on a Linux host with NetworkManager, where they use
`ip`, `nmcli`, iputils `ping`, OpenBSD `nc`, `shasum` and Python 3 (all in a desktop Ubuntu 24.04). Steps 9, 10
and the kernel update of step 15 have been done that way, from a copy of the repository with the `out-lts/`
images built on the Mac; `HOST_DIR` then needs only `gpt-backup/`, which step 10 fills. The builds (steps 5 and 6),
EDL (steps 3 and 7), `install-rootfs.sh`, `slot-b.sh` and the fastboot paths of step 16 have not been run on Linux.

| Tool | Check | Expected |
|---|---|---|
| Docker Desktop, running | `docker info --format '{{.Architecture}}'` | `aarch64` |
| git | `git --version` | a version line |
| Python 3 | `python3 --version` | `Python 3.` and a version |
| ed25519 ssh key | `cat ~/.ssh/id_ed25519.pub` | one line starting with `ssh-ed25519` |
| Homebrew's `libusb` and `uv` | `brew list --versions libusb uv` | two version lines |
| Android platform-tools | `adb --version; fastboot --version` | two version blocks |

Without an ssh key: `ssh-keygen -t ed25519`. The image build bakes this public key into the image as the
only way to log in; `SSH_PUBKEY` in `rootfs/config.sh` names another file. The missing tools:
`brew install libusb uv` and `brew install --cask android-platform-tools`.

Clone the repository and stay at its top for every command below:

```bash
git clone <this repository> tf2-port && cd tf2-port
```

## 2. Host directory

Files that belong to your device stay out of git, in `HOST_DIR` (`rootfs/config.sh`, default
`~/tossfront2`):

```
~/tossfront2/
  edl/, edl/.venv/             the EDL client and its Python (TOOLS_DIR is the directory that holds edl/)
  loader/firehose.elf          the firehose loader
  stock/                       what step 3 reads from the device
  stock/dtbo_b_00.dtb          STOCK_DTBO: first entry of the stock dtbo_b image
  stock/live_fdt.dts           STOCK_FDT: the stock device tree (optional, for the tests)
  firmware/                    FIRMWARE_DIR: the device's own firmware, laid out like /lib/firmware
  gpt-backup/                  GPT_DUMP_DIR: written by slot-mark.py dump
```

**EDL client.** [bkerler/edl](https://github.com/bkerler/edl), tag `3.52.1` (commit
`01f84bf99a21ba4d378e17444a1dba7f7edb0c49`), with Python 3.12. The `usb` line of its `requirements.txt` is
left out: on PyPI that name is an unrelated program, and the USB module comes from `pyusb`.

```bash
HOST_DIR=$(. rootfs/config.sh; printf %s "$HOST_DIR")
mkdir -p "$HOST_DIR"/firmware "$HOST_DIR"/stock "$HOST_DIR"/gpt-backup "$HOST_DIR"/loader
git clone --branch 3.52.1 https://github.com/bkerler/edl.git "$HOST_DIR"/edl
uv venv --python 3.12 "$HOST_DIR"/edl/.venv
grep -vx usb "$HOST_DIR"/edl/requirements.txt > "$HOST_DIR"/edl/requirements-tf2.txt
uv pip install --python "$HOST_DIR"/edl/.venv/bin/python -r "$HOST_DIR"/edl/requirements-tf2.txt
"$HOST_DIR"/edl/.venv/bin/python -W ignore "$HOST_DIR"/edl/edl.py --help | head -5
"$HOST_DIR"/edl/.venv/bin/python -c 'import usb.backend.libusb1 as b; print(b.get_backend())'
```

When it worked, the last two commands print a `Usage:` text and a line with `_LibUSB object`; `None` instead
means that Python does not find `libusb`. `Keystone library is missing (optional)` is harmless.

**Firehose loader.** EDL needs a loader program for the device's processor: a binary signed by a vendor, which
is not part of this repository and which you obtain yourself. Save it as `loader/firehose.elf`. This device
reports the HWID `0x002390e1` and a PK_HASH that starts with `d40eee56`; the loader has to be made for that HWID
and signed for that key. The client's own `Loaders` collection has none for it. The one all EDL steps here were
done with has the SHA-256 `5f37d7a49275728f4d58c8b972e1e273efad9178e6c49e20cac49114a0b7a217`:

```bash
shasum -a 256 "$HOST_DIR"/loader/firehose.elf
```

**Firmware.** `firmware/` takes these files from the stock system. Without them the image still builds and boots,
but the GPU does not start and there is no Wi-Fi, modem or sound.

| File in `firmware/` | From the stock system |
|---|---|
| `qcom/sm6225/toss-front2/a610_zap.mdt`, `.b00`, `.b01`, `.b02` | `/vendor/firmware` (in `super`) |
| `qcom/sm6225/toss-front2/modem.mdt`, `modem.bNN`, `wlanmdsp.mbn` | `/vendor/firmware_mnt/image` (the modem partition) |
| `qcom/sm6225/toss-front2/adsp.mdt`, `adsp.bNN` | `/vendor/firmware_mnt/image` |
| `ath10k/WCN3990/hw1.0/toss-front2/board-2.bin` | made from that directory's `bdwlan.bin`, command below |

```bash
mkdir -p "$HOST_DIR"/firmware/ath10k/WCN3990/hw1.0/toss-front2
python3 rootfs/scripts/ath10k-board2.py pack bdwlan.bin \
  bus=snoc,qmi-board-id=ff,qmi-chip-id=150,variant=Toss_Front2 \
  "$HOST_DIR"/firmware/ath10k/WCN3990/hw1.0/toss-front2/board-2.bin
```

**Not covered:** copying these files off a stock device. No way to do it from the stock system has been tried. A
normal install does not need them: the image builds, boots and is reachable over USB and the LAN without them.

The install leaves both sources on the device: no step writes the modem partition, and `super` is
overwritten only when you create `/data` (step 14). Do not create `/data` before you have these files.

## 3. EDL and the files later steps need

**[hands on the device]** Writes nothing. EDL is the processor's emergency download mode; the client talks to it
over the micro-USB port.

Define this once in every terminal you use for EDL. It waits until the Mac sees the device in EDL (USB id
`05c6:9008`) and starts at once, because EDL drops the link after some ten seconds without a command:

```bash
HOST_DIR=$(. rootfs/config.sh; printf %s "$HOST_DIR")
edl() {
  until ioreg -p IOUSB -l -w0 | grep -q '"idProduct" = 36872'; do sleep 0.3; done
  "$HOST_DIR"/edl/.venv/bin/python -W ignore "$HOST_DIR"/edl/edl.py "$@" \
    --memory=ufs --loader="$HOST_DIR"/loader/firehose.elf
}
```

**Into EDL:**

1. Unplug the USB-C power. Connect the micro-USB port to the Mac with a cable that carries data.
2. Start the `edl` command on the Mac. It waits.
3. Hold the power button on the side and the EDL button (behind the keyhole-shaped tab above a screw)
   together, and plug the USB-C power in while you hold them.
4. The screen stays black, and the client prints `Mode detected: sahara` and
   `Successfully uploaded programmer :)`.

**Out of EDL:** unplug the USB-C power and plug it in again without touching the buttons.

**One command per entry.** The loader loses the USB link when the client ends, and a second command hangs. Leave
EDL and enter it again for the next one.

Now read, in one entry, everything the later steps overwrite or need. `super` comes last because it is by far
the largest (5 GiB). Reading `smraw`, and several boot partitions in one entry, is tested; reading `super` is not.

```bash
(cd "$HOST_DIR"/stock && edl r \
  smraw,dtbo_a,dtbo_b,vbmeta_a,vbmeta_b,boot_a,boot_b,vendor_boot_a,vendor_boot_b,init_boot_a,init_boot_b,super \
  smraw.img,dtbo_a.img,dtbo_b.img,vbmeta_a.img,vbmeta_b.img,boot_a.img,boot_b.img,vendor_boot_a.img,vendor_boot_b.img,init_boot_a.img,init_boot_b.img,super.img)
```

When it worked, there is one `Dumped sector ... as ....img` line per partition, twelve in all. Then take the
overlay the kernel build needs out of `dtbo_b`, compare it with slot a's, and note the checksums:

```bash
python3 tools/dtbo-img.py first "$HOST_DIR"/stock/dtbo_b.img "$HOST_DIR"/stock/dtbo_b_00.dtb
python3 tools/dtbo-img.py first "$HOST_DIR"/stock/dtbo_a.img "$HOST_DIR"/stock/dtbo_a_00.dtb
(. rootfs/config.sh; echo "$STOCK_DTBO_SHA256  expected")
(cd "$HOST_DIR"/stock && shasum -a 256 *.img > SHA256SUMS && shasum -a 256 -c SHA256SUMS)
```

The first three lines must start with the same SHA-256 (`STOCK_DTBO_SHA256` in `rootfs/config.sh`), and every line of the last command ends
in `OK`. Keep a second copy of `stock/`: `smraw.img` holds values that exist only on your device.

**If a dtbo has another SHA-256, stop here.** Your device has another stock build or another board revision than the
one this kernel was made for. The bootloader lays the stock overlay of `dtbo_a` over this repository's device
tree, whose labels (`stock-dtbo-labels.txt`) were taken from that one overlay; with another one it can refuse
to boot, or boot with settings nobody has tried. `./build-lts.sh` stops for the same reason before it builds
anything. Nothing has been written at this point, so the device still is what it was. Do not change
`STOCK_DTBO_SHA256` to get past the check.

`userdata` is not saved: step 11 erases what the stock system kept there. The GPT dump that
[Recovery](#16-recovery) uses comes from step 10, where `slot-mark.py` takes it from the running rescue.

**Not covered:** reading the live device tree for `stock/live_fdt.dts` from a stock device. The install does not need
it: only tests compare the board's device tree with it, and they are skipped without the file.

| What you see | Way on |
|---|---|
| the `edl` command keeps waiting | another cable or port; hold both buttons before the power goes in; the USB-C power must have been out |
| the stock system starts | the buttons were let go too early: unplug the power, start again |
| it stops after the loader upload, or hangs | leave EDL, enter it again, repeat the command: reading changes nothing |
| `super` breaks off, the other files are complete | run the command again with `super` and `super.img` alone; without `super.img`, do not create `/data` in step 14 |

## 4. Settings

`rootfs/config.sh` is the one settings file. Before the first build:

| Setting | Default | Change it when |
|---|---|---|
| `BT_ADDR`, `WIFI_ADDR` | fixed locally administered addresses | more than one of these devices shares a network: give each its own locally administered unicast address (first byte `x2`, `x6`, `xa` or `xe`, such as `02`); the build refuses others |
| `LAN_MAC` | empty: the scripts look for the device on the micro-USB link only | you want them to find it on the LAN too: the MAC of the device's `eth0` (`ip link show eth0` under Ubuntu) |
| `SSH_PUBKEY` | `~/.ssh/id_ed25519.pub` | your key is elsewhere |
| `TF2_HOSTNAME`, `TF2_USER` | `tossfront2`, `ubuntu` | you want other names; use them in place of `tossfront2.local` and `ubuntu@` in the commands below |
| `HOST_DIR` | `~/tossfront2` | the host directory is elsewhere |

`BT_ADDR` and `WIFI_ADDR` go into the device tree at the kernel build, so a change needs step 5 and an
update of the kernel (step 15).

## 5. Kernel and boot images

Writes nothing on the device. The first run downloads and builds the whole kernel.

```bash
docker build -t tf2-build docker
./build-lts.sh
```

When it worked, the output ends with `OVERLAY OK` and the listing of `out-lts/`, which holds among
others `boot_v4.img`, `vendor_boot_v4.img`, `vendor_boot_rescue.img` and `build-stamp`.

| Message | Meaning, way on |
|---|---|
| `... missing (STOCK_DTBO in rootfs/config.sh ...)` | `stock/dtbo_b_00.dtb` is not in the host directory (step 3) |
| `not the stock dtbo_b (SHA-256 differs)` | another stock build; stop, see step 3 |
| `stock dtbo does not apply to ...` | ABL could not apply the stock overlay to this DTB, so it would not boot; do not flash |
| `... patch missing: run patch/apply-....py on this tree` | the source volume is stale: `./build-lts.sh tf2-src-fresh` builds from a new volume |
| `BAD CONFIG_...` | a required kernel option is not set; the listed file names it |

[lts/README.md](../lts/README.md) describes the kernel, its patches and every board block.

## 6. Root filesystem image

Writes nothing on the device. Needs network access to the Ubuntu ports mirror and the package
repositories in `rootfs/config.sh`.

```bash
rootfs/build.sh
rootfs/check.sh
```

`rootfs/build.sh` names the local firmware it found and ends with
`rootfs/build: out/rootfs/tf2root.img (... on disk, ... MiB), ... packages, ...s`. `rootfs/check.sh`
checks the image offline and ends with `all checks passed`; each failed check is a `FAIL` line with its
reason.

| Message | Meaning, way on |
|---|---|
| `... is not a single ssh-ed25519 public key` | `SSH_PUBKEY` (step 1) |
| `no local firmware directory ...` | the image builds without the device firmware (step 2) |
| `local firmware directory ... is empty` | `firmware/` exists but holds no file |
| `... sha256 mismatch` | a pinned download changed; do not use the image |

[rootfs/README.md](../rootfs/README.md) describes what the image holds.

## 7. Unlock

**[hands on the device]** Writes `smraw`, two flags of 17 bytes. The stock bootloader starts only signed images
until the debug flag in this partition is set; the second flag turns on adb. Work at the top of the repository, in a
terminal where `edl` of step 3 is defined. Make the changed copy first:

```bash
HOST_DIR=$(. rootfs/config.sh; printf %s "$HOST_DIR")
python3 tools/smraw-debug.py "$HOST_DIR"/stock/smraw.img "$HOST_DIR"/stock/smraw-debug.img
```

It must say `34 bytes changed`. If it refuses the image, stop: the partition does not have the layout this
is known to work on, and nothing has been written. Then start this and enter EDL (step 3):

```bash
edl w smraw "$HOST_DIR"/stock/smraw-debug.img
```

When it worked, it ends with `Wrote .../smraw-debug.img to sector ...`. Leave EDL. The stock system starts, shows
`DEBUG MODE`, and answers over the micro-USB cable:

```bash
adb devices
adb shell getprop ro.boot.verifiedbootstate
```

The first prints one line ending in `device` (allow the Mac on the device's screen if it asks), the second
`orange`.

| What you see | Way on |
|---|---|
| no `Wrote` line | enter EDL again and repeat the command |
| the stock system starts without `DEBUG MODE`, or the state is not `orange` | the flag had no effect, as reported for stock versions from 1.609.1 on; stop here |

## 8. First flash of slot a

Writes `vbmeta_a`, `boot_a` and `vendor_boot_a` through the bootloader's fastboot and makes slot a active, for which
the bootloader rewrites the slot attributes and type GUIDs in the GPT of LUN 0, 1, 2 and 4, and the UFS boot LUN. `dtbo_a` and `init_boot_a` stay as they are.

```bash
adb reboot bootloader
fastboot getvar unlocked
fastboot getvar current-slot
```

`fastboot` waits until the device is there. It must answer `unlocked: yes` and `current-slot: b`.

**If the current slot is `a`, stop** and restart the device with `fastboot reboot`. This step has only been done
on a device whose stock system ran from slot b, so that a working system stayed on slot b while slot a was new.

```bash
HOST_DIR=$(. rootfs/config.sh; printf %s "$HOST_DIR")
fb() { "$HOST_DIR"/edl/.venv/bin/python -W ignore tools/pyfastboot.py "$@"; }
fastboot --disable-verity --disable-verification flash vbmeta_a "$HOST_DIR"/stock/vbmeta_a.img &&
  fb rawflash boot_a out-lts/boot_v4.img &&
  fb rawflash vendor_boot_a out-lts/vendor_boot_v4.img && echo "all three written"
```

`fastboot` ends with `Finished`, each `fb` command prints `('OKAY', '')`, and the last line is `all three written`.
Without it do not go on: the device still starts its stock system from slot b (`fb cmd reboot`), and the block can
be repeated. With it, change the slot:

```bash
fb cmd set_active:a && fb cmd reboot
```

What is verified: this sequence started this repository's first kernels (Linux 6.1) on slot a many times, then
with a custom Android system on slot b and the stock boot images under it. The 6.18 images have since been
written only by `flash-lan.sh`, to the same partitions.

When it worked, the device boots into the kernel's rescue environment: `userdata` still holds the
stock data, which is no root filesystem of this repository. The yellow LED lights with the green one
blinking into it, and the panel shows `=== toss front 2 initramfs: ...` and `telnet 172.16.42.1`.

| What you see | Way on |
|---|---|
| the device is back in fastboot (`fastboot devices` lists it) | the bootloader refused the images. `fb cmd set_active:b` and `fb cmd reboot` start the stock system again. That clears slot b's mark as a fallback, and when the stock system sets it again has not been checked: do not repeat this step without knowing why the images were refused |
| it restarts over and over | wait: after seven tries the bootloader goes back to slot b and the stock system |
| it hangs, nothing on USB | [Recovery](#16-recovery), "Slot a hangs" |

Until step 13 slot b still holds the stock system. While slot a is on trial, that is until step 10 marks it
good, the bootloader falls back to slot b when slot a fails to boot. After that a slot a that hangs needs
[Recovery](#16-recovery), "Slot a hangs". Whenever the stock system has run after step 11, it has changed
`userdata` so that this kernel can no longer mount it, and step 11 has to be repeated.

## 9. First boot and the USB link

**[hands on the device]** Connect the device's micro-USB port to the Mac. While that cable is in, the
device is a USB network adapter (172.16.42.1); while it is out, its LAN port works instead, with DHCP.

macOS shows a network service named `toss-front2-linux`. Give it the Mac's address on the link once:

```bash
networksetup -setmanual toss-front2-linux 172.16.42.2 255.255.255.0
ping -c 3 172.16.42.1
./tsh.sh 'cat /etc/build-stamp; uname -r'
```

On a Linux host the link is the interface with the MAC `USB_HOST_ADDR` (`rootfs/config.sh`, `enx027466320001`).
A NetworkManager connection of the name the scripts use gives it the address whenever the device appears, also
after each of its reboots; creating it needs root once:

```bash
sudo nmcli connection add type ethernet con-name toss-front2-linux ethernet.mac-address 02:74:66:32:00:01 \
  ipv4.method manual ipv4.addresses 172.16.42.2/24 ipv6.method disabled connection.autoconnect-priority 50
```

`tsh.sh` sends one command to the rescue shell (busybox telnetd on port 23, no password) and prints
the answer: the build stamp in `out-lts/build-stamp` and the kernel version of `lts/kernel.env`.

| What you see | Way on |
|---|---|
| no `toss-front2-linux` service | the device is not in this kernel, or the cable carries power only; try another cable |
| `ping` gets no answer | wait 20 s after power-on; look at the panel for the reason the rescue gives |
| macOS asks whether to allow the accessory | allow it; the Mac must be unlocked when the device first appears |

## 10. GPT dump and slot a's state

Writes the GPT attributes of `boot_a` only (both GPT copies), and only with a verified dump.

```bash
python3 slot-mark.py show
python3 slot-mark.py dump
```

`show` prints the attributes of `boot_a` and `boot_b` in both GPT copies and what they mean. `dump`
saves the GPT areas of the boot LUN to `GPT_DUMP_DIR/<time>/` with their checksums; every later write
of `slot-mark.py` refuses without such a dump. Keep a copy of it with `stock/`: it is what brings a device
with no bootable slot back.

After step 8 slot a is on trial, which costs it one of seven tries per boot. End that:

```bash
python3 slot-mark.py good && python3 slot-mark.py dump
```

`good` prints the LBAs it wrote and ends with the state of both copies, `boot_a` successful in each. When it fails, its
message says what each copy holds and where the dump is; do what it says before you restart the device. The second
dump holds the good state.

## 11. Ubuntu on the disk

Writes `userdata`: everything on it is lost. The device must be in the rescue environment (step 9).

```bash
./install-rootfs.sh
```

It refuses, and writes nothing, unless the device runs the rescue, exactly one partition is named
`userdata`, the image fits and is the one `rootfs/build.sh` made. When it worked, it ends with
`readback (O_DIRECT, ... MiB): image sha256 ... matches` and `installed in ...s`.

A failure after `writing ... from here on` leaves `userdata` without a filesystem header, so the next
boot stays in the rescue; run `./install-rootfs.sh` again.

## 12. First Ubuntu boot and ssh

```bash
./tsh.sh 'tf2-reboot -f'
ssh ubuntu@172.16.42.1
```

The first boot generates the ssh host keys and grows the filesystem to the partition. Ubuntu is up when
the green LED is steady; `ssh` logs in with the key of step 1 (there is no password). On the LAN the
device is `tossfront2.local`. The panel stays black: this is a base system, and no program on it uses the
panel until you install one. The boot messages are in `journalctl -b`.

| What you see | Way on |
|---|---|
| yellow LED with green blinking, `telnet` answers, `ssh` does not | the initramfs stayed in the rescue: the panel names the reason; usually step 11 again |
| `Permission denied (publickey)` | the image carries another key: `SSH_PUBKEY`, then steps 6 and 11 |
| host key warning after a reinstall | the host keys are new on every install: `ssh-keygen -R 172.16.42.1` |

## 13. Rescue on slot b

Writes `boot_b`, `init_boot_b`, `dtbo_b`, `vbmeta_b` and `vendor_boot_b`, and the GPT attributes of
`boot_b`. This replaces the stock system on slot b with this kernel's rescue: from then on a slot a that
does not come up ends in a rescue shell instead of the stock system.

```bash
./slot-b.sh write --images out-lts
```

It sends Ubuntu to the rescue first, checks that slot a runs the build in `out-lts/`, copies `boot`,
`init_boot`, `dtbo` and `vbmeta` from slot a, writes `vendor_boot_rescue.img` and reads everything back.
When it worked: `slot b is written and the fallback`. The device is then in slot a's rescue. Save the GPT in
this final state and start Ubuntu:

```bash
python3 slot-mark.py dump
./tsh.sh 'tf2-reboot -f'
```

## 14. Network and /data

Wi-Fi, under Ubuntu:

```bash
iwctl station wlan0 scan
iwctl station wlan0 get-networks
iwctl station wlan0 connect <SSID>
```

The passphrase is kept in `/var/lib/iwd`. Wired: unplug the micro-USB cable and plug a LAN cable into
the device; `ssh ubuntu@tossfront2.local`.

`/data` (optional) is an ext4 filesystem on the partition named `super`, which held the stock system's
dynamic partitions; creating it erases them, with the GPU firmware of step 2 among them:

```bash
sudo umount /data; sudo mkfs.ext4 -L tf2data /dev/disk/by-partlabel/super && sudo systemctl daemon-reload && sudo systemctl start data.mount
```

## 15. Updates

A new kernel, from Ubuntu or a rescue, over the USB link:

```bash
./build-lts.sh
./flash-lan.sh --images out-lts
./slot-b.sh write --images out-lts
```

`flash-lan.sh` writes `boot_a`, `vendor_boot_a` and the GPT attributes of `boot_a`, reboots into them on trial (the bootloader takes one
of seven retries per boot and falls back to slot b at zero), checks the build stamp and marks `boot_a`
good; it ends with `disk rootfs up on ...`. `slot-b.sh write` then gives slot b the same kernel.

A new root filesystem (erases `userdata`, including `/var/lib/iwd`):

```bash
rootfs/build.sh && rootfs/check.sh
ssh ubuntu@172.16.42.1 sudo tf2-rescue
./install-rootfs.sh
./tsh.sh 'tf2-reboot -f'
```

Packages: `sudo apt update && sudo apt upgrade` under Ubuntu. The kernel never comes from apt.

## 16. Recovery

| State | Way out |
|---|---|
| A new kernel on slot a does not come up | the bootloader reaches slot b's rescue when the retries run out (about 8 boots; a kernel that hangs without a reset needs a power cycle per boot **[hands on the device]**). There, over the micro-USB link: `./flash-lan.sh --images <a build that worked>`, which writes `boot_a`, `vendor_boot_a` and what step 8 lists for the change of slot. Not tested from slot b as a whole |
| Slot b's rescue runs, slot a is fine | `./slot-b.sh return` (micro-USB link); writes what step 8 lists for the change of slot |
| Ubuntu starts but is broken | `ssh ubuntu@172.16.42.1 sudo tf2-rescue`, then `./install-rootfs.sh`; writes `userdata` |
| Slot a hangs, or Ubuntu hangs without ssh | [below](#slot-a-hangs) **[hands on the device]** |
| The bootloader shows the Toss error picture ("A problem occurred for a moment, please reboot") | no slot is bootable: [below](#no-bootable-slot) **[hands on the device]** |
| Slot b restarts forever | no tested way out |

Before you take a silent device for a hung one: a locked Mac ignores a USB network adapter it has not seen before.
Unlock the Mac, plug the cable in again and try `ping 172.16.42.1`.

`python3 slot-mark.py show` tells which slot is active and which one is the fallback. To boot slot b on
purpose: `./slot-b.sh enter` (about 8 reboots, 3 minutes; writes what step 8 lists for the change of slot).

The commands below use `HOST_DIR`, `edl` (step 3) and `fb` (step 8).

### Slot a hangs

Once `boot_a` is marked good, the bootloader does not fall back by itself. It does stop in fastboot when `dtbo_a`
holds an overlay it refuses, and EDL can write that. Writes `dtbo_a`, `boot_a`, `vendor_boot_a` and what step 8 lists
for the change of slot. Make the overlay, then start the last command and enter EDL:

```bash
docker run --rm -v "$PWD":/tf2 tf2-build sh -c \
  'mkdir -p /tf2/out-lts && dtc -q -I dts -O dtb -o /tf2/out-lts/dtbo-reject.dtb /tf2/dtbo-reject.dts'
python3 tools/dtbo-img.py pack out-lts/dtbo-reject.dtb out-lts/dtbo-reject.img
edl w dtbo_a "$PWD"/out-lts/dtbo-reject.img
```

After `Wrote .../dtbo-reject.img to sector ...` leave EDL. The device stops in fastboot. Put the stock overlay
back and write a kernel that worked:

```bash
fb rawflash dtbo_a "$HOST_DIR"/stock/dtbo_a.img &&
  fb cmd set_active:a &&
  fb rawflash boot_a out-lts/boot_v4.img &&
  fb rawflash vendor_boot_a out-lts/vendor_boot_v4.img &&
  fb cmd reboot
```

If one of them fails, the rest does not run and the device stays in fastboot: repeat the block.

Slot a is on trial again: once it runs, `python3 slot-mark.py good` in its rescue ends that. When Ubuntu is
what hangs, write `out-lts/vendor_boot_rescue.img` to `vendor_boot_a` instead: slot a then stays in the rescue, where
`./install-rootfs.sh` replaces Ubuntu and `./flash-lan.sh --images out-lts` puts the normal `vendor_boot_a` back.

What is verified: the way into fastboot and the writes after it, with the 6.1 kernels and before slot b held
the rescue. The variant with `vendor_boot_rescue.img` is put together from steps that worked one by one.

### No bootable slot

The Toss error picture means that neither slot is marked bootable in the GPT. A power cycle changes nothing and
there is no USB. If a write of the slot attributes caused it, both copies of the boot LUN's GPT go back from the
newest dump that shows slot a active (`info.txt` in it; steps 10 and 13 made them). Writes the GPT areas of LUN 4, in two EDL entries, one per command:

```bash
D="$HOST_DIR"/gpt-backup/TIME
(cd "$D" && shasum -a 256 -c SHA256SUMS && ls) &&
  edl ws 0 "$D"/primary-lba0-5.bin --lun=4
```

```bash
edl ws FIRST "$D"/backup-lbaFIRST-LAST.bin --lun=4
```

`TIME` is the dump's directory, `FIRST` and `LAST` are the numbers in the name of its `backup-lba` file; the sector
must be the first of them. Each command ends with `Wrote ... to sector ...`. Leave EDL after the second: slot a starts.
In its rescue (`ssh ubuntu@172.16.42.1 sudo tf2-rescue` from Ubuntu) run `python3 slot-mark.py show`, and `python3 slot-mark.py good` if
`boot_a` is not marked successful.

What is verified: this brought the device back once, after `boot_a` had failed while slot b was not marked as a
fallback, with slot a active in the dump. It restores LUN 4 alone. When the bootloader itself has changed the slot
since the dump, it has also changed the attributes on LUN 0, 1 and 2 and the UFS boot LUN (1 for slot a, 2 for
slot b), which this does not put back. As long as the device still reaches fastboot, `fb cmd set_active:a` changes
all of them together and is the tested way.

**Not covered:** a slot b whose rescue restarts forever, and setting the UFS boot LUN back through EDL. No verified
procedure exists for either; do not rely on one, and do not try the client's `setbootablestoragedrive` on the
strength of its name.

[rootfs/README.md](../rootfs/README.md), "Slots" and "Recovery", has the details.
