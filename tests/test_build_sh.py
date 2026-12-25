# SPDX-License-Identifier: GPL-2.0-only
"""build.sh's kernel selector: 6.1 (default) builds into out/, lts into out-lts/ from lts/kernel.env, and
anything else stops before touching a tree. BuildRun runs build.sh in the tf2-build image on a copy of the
repo with stand-in kernel trees and stub make/mkbootimg/dtc/fdtput/fdtoverlay/cpio."""
import hashlib
import importlib.util
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(__file__), '..')
BUILD_IMAGE = 'tf2-build'
_spec = importlib.util.spec_from_file_location('kconfig_req', os.path.join(ROOT, 'kconfig-req.py'))
kr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(kr)
REPO_FILES = ['build.sh', 'kconfig-req.py', 'patch/panel-kd070d76.c', 'patch/gpucc-khaje.c', 'patch/gpio-aw95016.c', 'patch/ope/v4l2-isp.c', 'patch/ope/split.h', 'patch/slim-enum.c', 'patch/wcn3988-sco.c', 'kconfig-required.txt', 'dtb-compat.py', 'stock-dtbo-labels.txt',
              'dtbo-min.dts', 'init', 'tf2-root', 'tf2-reboot', 'tf2-reboot-arg.c', 'tf2-wdt-release', 'rootfs/config.sh', 'sm6225-toss-front2.dts',
              'lts/kernel.env', 'lts/kconfig-required.txt', 'lts/kconfig-unused.txt', 'lts/sm6225-toss-front2.dts']
# every stub logs its command line; make leaves the files a kernel build leaves, mkbootimg and dtc -o
# write their output, and fdtoverlay fails when the test asks it to
STUB = r"""#!/bin/bash
n=$(basename $0); echo "$n $*" >> /stubs/log
case $n in
  make) for a in "$@"; do case $a in
          Image.gz) mkdir -p arch/arm64/boot; echo img > arch/arm64/boot/Image.gz; echo img > arch/arm64/boot/Image ;;
          qcom/*.dtb) echo dtb > arch/arm64/boot/dts/$a ;;
        esac; done ;;
  mkbootimg) prev=; for a in "$@"; do case $prev in -o|--vendor_boot) echo img > $a ;; esac; prev=$a; done ;;
  dtc) prev=; out=; for a in "$@"; do [ "$prev" = -o ] && out=$a; prev=$a; done
       if [ -n "$out" ]; then echo dtb > $out; else echo "phandle = <0x1>;"; fi ;;
  fdtoverlay) [ ! -e /stubs/fail-fdtoverlay ] || exit 1 ;;
  cpio) cat > /dev/null; echo archive ;;
esac
exit 0
"""


def docker_has(image):
    try:
        return subprocess.run(['docker', 'image', 'inspect', image], capture_output=True,
                              timeout=20).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def kver():
    with open(os.path.join(ROOT, 'lts', 'kernel.env')) as f:
        return re.search(r'^KVER=(\S+)$', f.read(), re.M).group(1)


def build_sh():
    with open(os.path.join(ROOT, 'build.sh')) as f:
        return f.read()


class BuildSelector(unittest.TestCase):
    def test_unknown_kernel_stops_first(self):
        r = subprocess.run(['bash', os.path.join(ROOT, 'build.sh'), 'bogus'], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        self.assertIn('usage: build.sh [6.1|lts]', r.stderr)

    def test_each_kernel_has_its_tree_dts_and_output(self):
        s = build_sh()
        k61 = re.search(r'\n  6\.1\)\n(.*?);;', s, re.S).group(1)
        lts = re.search(r'\n  lts\)\n(.*?);;', s, re.S).group(1)
        self.assertIn('K=/src/linux-sm6225', k61)
        self.assertIn('O=$T/out;', k61)
        self.assertIn('DTS=$T/sm6225-toss-front2.dts', k61)
        self.assertIn('. $T/lts/kernel.env', lts)
        self.assertIn('K=/src/linux-$KVER', lts)
        self.assertIn('O=$T/out-lts;', lts)
        self.assertIn('DTS=$T/lts/sm6225-toss-front2.dts', lts)
        # every image lands in the selected output directory
        self.assertNotRegex(s, r'\$T/out/')

    def test_kernel_env_pins_a_tarball(self):
        env = {}
        with open(os.path.join(ROOT, 'lts', 'kernel.env')) as f:
            for line in f:
                m = re.match(r'^([A-Z0-9]+)=(\S+)$', line.strip())
                if m:
                    env[m.group(1)] = m.group(2)
        self.assertRegex(env['KVER'], r'^\d+\.\d+\.\d+$')
        self.assertEqual(env['KURL'], 'https://cdn.kernel.org/pub/linux/kernel/v6.x/linux-$KVER.tar.xz')
        self.assertRegex(env['KSHA256'], r'^[0-9a-f]{64}$')


@unittest.skipUnless(docker_has(BUILD_IMAGE), f'needs Docker and the {BUILD_IMAGE} image')
class BuildRun(unittest.TestCase):
    def setUp(self):
        self.w = tempfile.mkdtemp()
        tf2, stubs, src = (os.path.join(self.w, d) for d in ('tf2', 'stubs', 'src'))
        for f in REPO_FILES:
            os.makedirs(os.path.dirname(os.path.join(tf2, f)), exist_ok=True)
            shutil.copy(os.path.join(ROOT, f), os.path.join(tf2, f))
        os.makedirs(stubs)
        with open(os.path.join(stubs, 'stub'), 'w') as f:
            f.write(STUB)
        os.chmod(os.path.join(stubs, 'stub'), 0o755)
        for c in ('make', 'mkbootimg', 'dtc', 'fdtput', 'fdtoverlay', 'cpio', 'config'):
            os.symlink('stub', os.path.join(stubs, c))
        # a .config per tree that meets its requirement files (the LTS file wins on the LTS tree)
        base = kr.load_required(os.path.join(ROOT, 'kconfig-required.txt'))
        lts = kr.load_required(os.path.join(ROOT, 'lts', 'kconfig-required.txt'))
        configs = {}
        unused = kr.load_required(os.path.join(ROOT, 'lts', 'kconfig-unused.txt'))
        for tree, req in (('linux-sm6225', lts + base), (f'linux-{kver()}', base + lts + unused)):
            configs[tree] = ''.join(f'{n}=y\n' if v == 'y' else f'# {n} is not set\n' for n, v, _ in req)
            configs[tree] += 'CONFIG_USB_CONFIGFS_NCM=y\n'
        for tree, config in configs.items():
            k = os.path.join(src, tree)
            for d in ('scripts', 'drivers/cpuidle', 'arch/arm64/boot/dts/qcom', 'drivers/gpu/drm/panel',
                      'drivers/leds/rgb'):
                os.makedirs(os.path.join(k, d))
            os.symlink('/stubs/config', os.path.join(k, 'scripts', 'config'))
            with open(os.path.join(k, 'drivers/cpuidle/cpuidle.c'), 'w') as f:
                f.write('module_param(default_off, int, 0444);\n')
            # what patch/apply-panel-kd070d76.py and patch/apply-lpg-pm6125.py leave in the tree
            shutil.copy(os.path.join(ROOT, 'patch', 'panel-kd070d76.c'), os.path.join(k, 'drivers/gpu/drm/panel'))
            with open(os.path.join(k, 'drivers/gpu/drm/panel/Kconfig'), 'w') as f:
                f.write('config DRM_PANEL_KD070D76\n')
            with open(os.path.join(k, 'drivers/leds/rgb/leds-qcom-lpg.c'), 'w') as f:
                f.write('\t{ .compatible = "qcom,pm6125-lpg", .data = &pm6125_lpg_data },\n')
            # what patch/apply-ilitek-reset.py leaves in the tree
            os.makedirs(os.path.join(k, 'drivers/input/touchscreen'))
            with open(os.path.join(k, 'drivers/input/touchscreen/ilitek_ts_i2c.c'), 'w') as f:
                f.write('static void ilitek_wait_ready(struct ilitek_ts_data *ts, int longest_ms)\n')
            os.makedirs(os.path.join(k, 'drivers/clk/qcom'))
            with open(os.path.join(k, 'drivers/clk/qcom/dispcc-sm6375.c'), 'w') as f:
                f.write('\t.halt_reg = 0x5004,\n\t.halt_reg = 0x5008,\n')
            os.makedirs(os.path.join(k, 'drivers/soc/qcom'))
            with open(os.path.join(k, 'drivers/soc/qcom/ubwc_config.c'), 'w') as f:
                f.write('\t{ .compatible = "qcom,khaje", .data = &sm6115_data, },\n')
            # what patch/apply-pd-mapper-khaje.py leaves in the tree
            with open(os.path.join(k, 'drivers/soc/qcom/qcom_pd_mapper.c'), 'w') as f:
                f.write('\t{ .compatible = "qcom,khaje", .data = sm6115_domains, },\n')
            # what patch/apply-audio-khaje.py leaves in the tree
            os.makedirs(os.path.join(k, 'sound/soc/qcom/qdsp6'))
            with open(os.path.join(k, 'sound/soc/qcom/qdsp6/q6apm-dai.c'), 'w') as f:
                f.write('\t\t\t\t\t\t   BUFFER_BYTES_MIN, PLAYBACK_BUFFER_BYTES_MAX);\n')
            os.makedirs(os.path.join(k, 'drivers/gpu/drm/msm/disp/dpu1'))
            with open(os.path.join(k, 'drivers/gpu/drm/msm/disp/dpu1/dpu_kms.c'), 'w') as f:
                f.write('\tmsm_mdss_splash_done(dpu_kms->pdev->dev.parent);\n')
            # what patch/apply-gpucc-khaje.py and patch/apply-adreno-khaje.py leave in the tree
            shutil.copy(os.path.join(ROOT, 'patch', 'gpucc-khaje.c'), os.path.join(k, 'drivers/clk/qcom'))
            with open(os.path.join(k, 'drivers/clk/qcom/Kconfig'), 'w') as f:
                f.write('config SM_GPUCC_KHAJE\n')
            with open(os.path.join(k, 'drivers/clk/qcom/clk-alpha-pll.c'), 'w') as f:
                f.write('\t.recalc_rate = clk_zonda_pll_recalc_rate,\n')
            with open(os.path.join(k, 'drivers/gpu/drm/msm/msm_drv.c'), 'w') as f:
                f.write('\tif (((struct msm_drm_private *)dev->dev_private)->kms_client_task != current)\n\t\tload_gpu(dev);\n')
            # what patch/apply-hci-qca.py leaves in the tree
            os.makedirs(os.path.join(k, 'drivers/bluetooth'))
            with open(os.path.join(k, 'drivers/bluetooth/hci_qca.c'), 'w') as f:
                f.write('\t\tset_bit(QCA_POWERING_ON, &qca->flags);\n'
                        '\t.capabilities = QCA_CAP_HFP_HW_OFFLOAD,\t/* tf2: SCO audio on the SLIMbus port, data path 1 */\n')
            # what patch/apply-camera-khaje.py leaves in the tree
            for d in ('drivers/gpio', 'drivers/media/platform/qcom/camss', 'drivers/media/i2c'):
                os.makedirs(os.path.join(k, d))
            shutil.copy(os.path.join(ROOT, 'patch', 'gpio-aw95016.c'), os.path.join(k, 'drivers/gpio'))
            with open(os.path.join(k, 'drivers/gpio/Kconfig'), 'w') as f:
                f.write('config GPIO_AW95016\n')
            with open(os.path.join(k, 'drivers/media/platform/qcom/camss/camss.c'), 'w') as f:
                f.write('\t{ .compatible = "qcom,sm6115-camss", .data = &sm6115_resources },\n')
            with open(os.path.join(k, 'drivers/media/platform/qcom/camss/camss-csiphy-3ph-1-0.c'), 'w') as f:
                f.write('\t\t\tregs->lane_regs = &lane_regs_sm6115[0];\n')
            with open(os.path.join(k, 'drivers/media/i2c/gc05a2.c'), 'w') as f:
                f.write('\t\treturn dev_err_probe(dev, ret, "failed to read the chip ID\\n");\n')
            # what patch/apply-ope-khaje.py leaves in the tree
            for d in ('drivers/media/platform/qcom/camss/ope', 'drivers/media/v4l2-core'):
                os.makedirs(os.path.join(k, d))
            shutil.copy(os.path.join(ROOT, 'patch', 'ope', 'v4l2-isp.c'), os.path.join(k, 'drivers/media/v4l2-core'))
            shutil.copy(os.path.join(ROOT, 'patch', 'ope', 'split.h'), os.path.join(k, 'drivers/media/platform/qcom/camss/ope'))
            with open(os.path.join(k, 'drivers/media/platform/qcom/camss/ope/core.c'), 'w') as f:
                f.write('\tret = devm_add_action_or_reset(dev, ope_disable_runtime_pm, dev);\n')
            with open(os.path.join(k, 'drivers/media/platform/qcom/camss/Makefile'), 'w') as f:
                f.write('obj-$(CONFIG_VIDEO_QCOM_CAMSS_OPE) += ope/\n')
            # what patch/apply-gcc-khaje.py leaves in the tree
            with open(os.path.join(k, 'drivers/clk/qcom/gcc-sm6115.c'), 'w') as f:
                f.write('\t{ .compatible = "qcom,khaje-gcc" },\n'
                        '\tgcc_camss_ope_clk_src.freq_tbl = khaje_ftbl_gcc_camss_ope_clk_src;\n')
            # what patch/apply-tlmm-khaje.py leaves in the tree
            os.makedirs(os.path.join(k, 'drivers/pinctrl/qcom'))
            with open(os.path.join(k, 'drivers/pinctrl/qcom/pinctrl-sm6115.c'), 'w') as f:
                f.write('\t.egpio_func = 10,\n')
            # what patch/apply-slimbus-khaje.py leaves in the tree
            for d in ('drivers/slimbus', 'drivers/dma/qcom'):
                os.makedirs(os.path.join(k, d))
            shutil.copy(os.path.join(ROOT, 'patch', 'slim-enum.c'), os.path.join(k, 'drivers/slimbus'))
            for path, line in (('drivers/dma/qcom/bam_dma.c', 'fifo_virt || bdev->remote_fifo'),
                               ('drivers/slimbus/qcom-ngd-ctrl.c', '"slimbus_remote_mem"\n'
                                'disable_stream = qcom_slim_ngd_disable_stream;'),
                               ('drivers/slimbus/Makefile', 'slim-enum.o'),
                               # what patch/apply-bt-sco-khaje.py leaves in the tree
                               ('sound/soc/qcom/sc8280xp.c', 'rate->min = rate->max = 8000;'),
                               ('sound/soc/codecs/Makefile', 'wcn3988-sco.o')):
                os.makedirs(os.path.dirname(os.path.join(k, path)), exist_ok=True)
                with open(os.path.join(k, path), 'w') as f:
                    f.write(line + '\n')
            shutil.copy(os.path.join(ROOT, 'patch', 'wcn3988-sco.c'), os.path.join(k, 'sound/soc/codecs'))
            with open(os.path.join(k, '.config'), 'w') as f:
                f.write(config)
        for out in ('out', 'out-lts'):
            os.makedirs(os.path.join(tf2, out))
            with open(os.path.join(tf2, out, 'stock_overlay.dtbo'), 'w') as f:
                f.write('dtbo')

    def tearDown(self):
        subprocess.run(['docker', 'run', '--rm', '-v', f'{self.w}:/w', BUILD_IMAGE, 'chown', '-R',
                        f'{os.getuid()}:{os.getgid()}', '/w'], capture_output=True)
        shutil.rmtree(self.w)

    def build(self, *args):
        r = subprocess.run(['docker', 'run', '--rm', '-v', f'{self.w}/tf2:/tf2', '-v', f'{self.w}/src:/src',
                            '-v', f'{self.w}/stubs:/stubs', '-e', 'PATH=/stubs:/usr/local/sbin:/usr/local/bin:'
                            '/usr/sbin:/usr/bin:/sbin:/bin', BUILD_IMAGE, 'bash', '/tf2/build.sh', *args],
                           capture_output=True, text=True, timeout=300)
        log_path = os.path.join(self.w, 'stubs', 'log')
        log = []
        if os.path.exists(log_path):                       # no stub ran when build.sh stops early
            with open(log_path) as f:
                log = f.read().splitlines()
        return r, log

    def outputs(self, out):
        return sorted(os.listdir(os.path.join(self.w, 'tf2', out)))

    def first(self, log, prefix):
        return next(i for i, line in enumerate(log) if line.startswith(prefix))

    def test_61_keeps_its_images_and_order(self):
        r, log = self.build()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.outputs('out'), [
            'Image', 'Image.gz', 'boot.img', 'boot_v4.img', 'build-stamp', 'dtbo_empty.img', 'dtbo_min.img',
            'initramfs.gz', 'kconfig-check.txt', 'kernel.config', 'sm6225-toss-front2.dtb', 'stock_overlay.dtbo',
            'vendor_boot_v4.img', 'vendor_ramdisk.gz'])
        self.assertEqual(self.outputs('out-lts'), ['stock_overlay.dtbo'])
        # initramfs.gz is written before the DTB checks, as before the selector existed
        self.assertLess(self.first(log, 'cpio'), self.first(log, 'dtc -q -I dtb -O dtb -p'))
        self.assertLess(self.first(log, 'fdtoverlay'), self.first(log, 'mkbootimg --header_version 2'))
        self.assertNotIn('W=1', ' '.join(log))
        v2 = next(line for line in log if '--header_version 2' in line)
        self.assertIn(' ignore_loglevel rdinit=/init nosmp', v2)        # init writes to the panel here too
        vendor = next(line for line in log if '--vendor_cmdline' in line)
        self.assertIn('regulator_ignore_unused ignore_loglevel watchdog.stop_on_reboot=0 rdinit=/tf2init tf2.build=', vendor)
        self.assertNotIn('make -s mod2noconfig', log)
        self.assertNotIn('cpuidle.', vendor)
        self.assertFalse(any('local-bd-address' in line or 'local-mac-address' in line for line in log))   # 6.1: neither node

    def test_lts_builds_only_the_v4_images(self):
        r, log = self.build('lts')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.outputs('out-lts'), [
            'Image', 'Image.gz', 'boot_v4.img', 'build-stamp', 'dtc-warnings.txt', 'kconfig-check-lts.txt',
            'kconfig-check-unused.txt', 'kconfig-check.txt', 'kernel.config', 'sm6225-toss-front2.dtb', 'stock_overlay.dtbo',
            'vendor_boot_rescue.img', 'vendor_boot_v4.img', 'vendor_ramdisk.gz'])
        self.assertEqual(self.outputs('out'), ['stock_overlay.dtbo'])
        self.assertTrue(os.path.exists(os.path.join(self.w, 'src', f'linux-{kver()}', 'arch/arm64/boot/dts/qcom',
                                                    'sm6225-toss-front2.dts')))
        self.assertIn('make -s W=1 qcom/sm6225-toss-front2.dtb', log)
        vendor = next(line for line in log if '--vendor_cmdline' in line)
        self.assertIn('watchdog.stop_on_reboot=0 panic=30 tf2wdt=30 watchdog.handle_boot_enabled=0 '
                      'driver_async_probe=ilitek_ts hci_uart.qca_defer=1 '
                      'snd_usb_audio.index=1,2,3,4 ssbd=force-on rdinit=/tf2init tf2.build=', vendor)
        # the product boot leaves the panel black: no level below emergency, no cursor
        self.assertIn('--vendor_cmdline console=tty0 loglevel=1 vt.global_cursor_default=0 watchdog.stop_on_reboot=0', vendor)
        self.assertNotIn('ignore_loglevel', vendor)
        self.assertNotIn('ignore_unused', vendor)
        self.assertNotIn('earlycon', vendor)
        # slot b's image: every message on the panel, tf2.rescue, no power saving, and otherwise the same
        SLOT_B = ('tf2.rescue cpuidle.default_off=1 clk_ignore_unused pd_ignore_unused '
                  'regulator_ignore_unused ')
        rescue = next(line for line in log if 'vendor_boot_rescue.img' in line)
        self.assertEqual(rescue.replace(SLOT_B, '').replace('vendor_boot_rescue', 'vendor_boot_v4')
                         .replace('ignore_loglevel', 'loglevel=1 vt.global_cursor_default=0'), vendor)
        self.assertIn('ssbd=force-on ' + SLOT_B + 'rdinit=/tf2init', rescue)
        # modules go to n before MODULES itself does; left at m they would turn into y
        mod2no = log.index('make -s mod2noconfig')
        self.assertEqual(log[mod2no + 1:mod2no + 3], ['config -d MODULES', 'make -s olddefconfig'])
        # BT_ADDR of rootfs/config.sh, least significant byte first, before the dummy labels and the overlay check
        bdaddr = next(line for line in log if 'local-bd-address' in line)
        self.assertEqual(bdaddr, 'fdtput -t bx /tf2/out-lts/sm6225-toss-front2.dtb '
                         '/soc@0/geniqup@4ac0000/serial@4a8c000/bluetooth local-bd-address 03 00 32 66 74 02')
        self.assertLess(log.index(bdaddr), self.first(log, 'dtc -q -I dtb -O dtb -p'))
        # WIFI_ADDR in transmission order into the Wi-Fi node's local-mac-address, likewise before them
        mac = next(line for line in log if 'local-mac-address' in line)
        self.assertEqual(mac, 'fdtput -t bx /tf2/out-lts/sm6225-toss-front2.dtb '
                         '/soc@0/wifi@c800000 local-mac-address 02 74 66 32 00 04')
        self.assertLess(log.index(mac), self.first(log, 'dtc -q -I dtb -O dtb -p'))

    def test_lts_stops_on_a_malformed_radio_address(self):
        cfg = os.path.join(self.w, 'tf2', 'rootfs', 'config.sh')
        with open(cfg) as f:
            s = f.read()
        for name in ('BT_ADDR', 'WIFI_ADDR'):
            for addr, why in (('02:74:66:32:00', 'is not xx:xx:xx:xx:xx:xx'),
                              ('00:00:00:00:00:00', 'is not locally administered unicast'),
                              ('03:74:66:32:00:03', 'is not locally administered unicast'),
                              ('', 'is not xx:xx:xx:xx:xx:xx')):
                with self.subTest(name=name, addr=addr):
                    with open(cfg, 'w') as f:
                        f.write(re.sub(rf'^{name}=\S+', f'{name}={addr}', s, flags=re.M))
                    open(os.path.join(self.w, 'stubs', 'log'), 'w').close()
                    r, log = self.build('lts')
                    self.assertNotEqual(r.returncode, 0)
                    self.assertIn(f"{name} '{addr}' in rootfs/config.sh {why}", r.stderr)
                    self.assertFalse(any(line.startswith('mkbootimg') for line in log))
                    prop = {'BT_ADDR': 'local-bd-address', 'WIFI_ADDR': 'local-mac-address'}[name]
                    self.assertFalse(any(line.startswith('fdtput -t bx') and prop in line for line in log))

    def test_lts_takes_an_upper_case_address(self):
        cfg = os.path.join(self.w, 'tf2', 'rootfs', 'config.sh')
        with open(cfg) as f:
            s = f.read()
        with open(cfg, 'w') as f:
            f.write(re.sub(r'^WIFI_ADDR=\S+', 'WIFI_ADDR=0A:74:66:32:00:FE', s, flags=re.M))
        r, log = self.build('lts')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('fdtput -t bx /tf2/out-lts/sm6225-toss-front2.dtb /soc@0/wifi@c800000 local-mac-address '
                      '0a 74 66 32 00 fe', log)

    def test_lts_stops_without_the_display_patches(self):
        k = os.path.join(self.w, 'src', f'linux-{kver()}')
        cases = (('drivers/gpu/drm/panel/Kconfig', 'panel-kd070d76 missing or stale'),
                 ('drivers/leds/rgb/leds-qcom-lpg.c', 'pm6125 LPG patch missing'),
                 ('drivers/clk/qcom/dispcc-sm6375.c', 'dispcc-sm6375 patch missing'),
                 ('drivers/soc/qcom/ubwc_config.c', 'ubwc_config khaje patch missing'),
                 ('drivers/gpu/drm/msm/disp/dpu1/dpu_kms.c', 'msm display patch missing'),
                 ('drivers/clk/qcom/Kconfig', 'gpucc-khaje missing or stale'),
                 ('drivers/clk/qcom/clk-alpha-pll.c', 'Zonda PLL patch missing'),
                 ('drivers/gpu/drm/msm/msm_drv.c', 'adreno khaje patch missing'),
                 ('drivers/bluetooth/hci_qca.c', 'hci_qca patch missing'),
                 ('drivers/soc/qcom/qcom_pd_mapper.c', 'qcom_pd_mapper khaje patch missing'),
                 ('sound/soc/qcom/qdsp6/q6apm-dai.c', 'audio khaje patch missing'),
                 ('drivers/gpio/Kconfig', 'gpio-aw95016 missing or stale'),
                 ('drivers/gpio/gpio-aw95016.c', 'gpio-aw95016 missing or stale'),
                 ('drivers/media/platform/qcom/camss/camss.c', 'camss sm6115 patch missing'),
                 ('drivers/media/platform/qcom/camss/camss-csiphy-3ph-1-0.c',
                  'camss sm6115 CSIPHY lanes missing'),
                 ('drivers/media/i2c/gc05a2.c', 'gc05a2 patch missing'),
                 ('drivers/media/v4l2-core/v4l2-isp.c', 'camss ope missing or stale'),
                 ('drivers/media/platform/qcom/camss/ope/split.h', 'camss ope missing or stale'),
                 ('drivers/media/platform/qcom/camss/ope/core.c', 'camss ope missing or stale'),
                 ('drivers/media/platform/qcom/camss/Makefile', 'camss ope missing or stale'),
                 ('drivers/clk/qcom/gcc-sm6115.c', 'gcc khaje patch missing or stale'))
        for path, message in cases:
            with self.subTest(path=path):
                with open(os.path.join(k, path)) as f:
                    patched = f.read()
                # the dispcc script stopped after its first edit: only the sleep branch is patched
                with open(os.path.join(k, path), 'w') as f:
                    # and gcc's is the one from before the OPE table
                    f.write('\t.halt_reg = 0x5004,\n' if 'dispcc' in path else
                            '\t{ .compatible = "qcom,khaje-gcc" },\n' if 'gcc-sm6115' in path else
                            '\tret = devm_pm_runtime_enable(dev);\n' if 'ope/core.c' in path else '')
                r, log = self.build('lts')
                with open(os.path.join(k, path), 'w') as f:
                    f.write(patched)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn(message, r.stdout)
                self.assertFalse(any(line.startswith('make') for line in log))
        with open(os.path.join(k, 'drivers/gpu/drm/panel/panel-kd070d76.c'), 'a') as f:
            f.write('/* stale */\n')
        r, log = self.build('lts')
        self.assertIn('panel-kd070d76 missing or stale', r.stdout)
        self.assertFalse(any(line.startswith('make') for line in log))
        with open(os.path.join(k, 'drivers/clk/qcom/gpucc-khaje.c'), 'a') as f:
            f.write('/* stale */\n')
        with open(os.path.join(k, 'drivers/gpu/drm/panel/panel-kd070d76.c'), 'w') as f:
            f.write(open(os.path.join(ROOT, 'patch', 'panel-kd070d76.c')).read())
        r, log = self.build('lts')
        self.assertIn('gpucc-khaje missing or stale', r.stdout)
        self.assertFalse(any(line.startswith('make') for line in log))

    def test_61_ignores_the_display_patches(self):
        shutil.rmtree(os.path.join(self.w, 'src', 'linux-sm6225', 'drivers/gpu/drm/panel'))
        r, log = self.build()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_missing_stock_dtbo_is_named(self):
        os.remove(os.path.join(self.w, 'tf2', 'out', 'stock_overlay.dtbo'))
        r, log = self.build()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('stock_overlay.dtbo missing', r.stderr)
        self.assertFalse(any(line.startswith(('fdtoverlay', 'mkbootimg')) for line in log))

    def test_overlay_failure_stops_the_build(self):
        open(os.path.join(self.w, 'stubs', 'fail-fdtoverlay'), 'w').close()
        r, log = self.build('lts')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('stock dtbo does not apply', r.stderr)
        self.assertFalse(any(line.startswith('mkbootimg') for line in log))
        self.assertNotIn('boot_v4.img', self.outputs('out-lts'))


@unittest.skipUnless(docker_has(BUILD_IMAGE), f'needs Docker and the {BUILD_IMAGE} image')
class FetchKernel(unittest.TestCase):
    """lts/fetch-kernel.sh with kernel.env pointing at a local tarball (file:// URL)."""

    def setUp(self):
        self.w = tempfile.mkdtemp()
        for d in ('tf2/lts', 'tf2/patch', 'src', 'tar/linux-9.9.9'):
            os.makedirs(os.path.join(self.w, d))
        shutil.copy(os.path.join(ROOT, 'lts', 'fetch-kernel.sh'), os.path.join(self.w, 'tf2/lts'))
        for p in ('apply-boot-wdt.py', 'apply-cpuidle-default-off.py', 'apply-panel-kd070d76.py',
                  'apply-lpg-pm6125.py', 'apply-ilitek-reset.py', 'apply-dispcc-sm6375.py', 'apply-ubwc-khaje.py',
                  'apply-msm-display.py', 'apply-gpucc-khaje.py', 'apply-adreno-khaje.py',
                  'apply-hci-qca.py', 'apply-pd-mapper-khaje.py', 'apply-audio-khaje.py',
                  'apply-camera-khaje.py', 'apply-ope-khaje.py', 'apply-gcc-khaje.py', 'apply-tlmm-khaje.py',
                  'apply-slimbus-khaje.py', 'apply-bt-sco-khaje.py'):   # stand-ins that record the tree
            with open(os.path.join(self.w, 'tf2/patch', p), 'w') as f:
                f.write(f'import sys\nopen(sys.argv[1] + "/{p}.ran", "w").close()\n')
        with open(os.path.join(self.w, 'tar/linux-9.9.9/Makefile'), 'w') as f:
            f.write('VERSION = 9\n')
        with tarfile.open(os.path.join(self.w, 'tf2', 'linux-9.9.9.tar.xz'), 'w:xz') as t:
            t.add(os.path.join(self.w, 'tar', 'linux-9.9.9'), 'linux-9.9.9')

    def tearDown(self):
        subprocess.run(['docker', 'run', '--rm', '-v', f'{self.w}:/w', BUILD_IMAGE, 'chown', '-R',
                        f'{os.getuid()}:{os.getgid()}', '/w'], capture_output=True)
        shutil.rmtree(self.w)

    def fetch(self, sha):
        with open(os.path.join(self.w, 'tf2/lts/kernel.env'), 'w') as f:
            f.write(f'KVER=9.9.9\nKURL=file:///tf2/linux-$KVER.tar.xz\nKSHA256={sha}\n')
        return subprocess.run(['docker', 'run', '--rm', '-v', f'{self.w}/tf2:/tf2', '-v', f'{self.w}/src:/src',
                               BUILD_IMAGE, 'bash', '/tf2/lts/fetch-kernel.sh'], capture_output=True, text=True,
                              timeout=120)

    def test_pinned_tarball_unpacks_and_is_patched(self):
        with open(os.path.join(self.w, 'tf2', 'linux-9.9.9.tar.xz'), 'rb') as f:
            sha = hashlib.sha256(f.read()).hexdigest()
        r = self.fetch(sha)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        tree = os.path.join(self.w, 'src', 'linux-9.9.9')
        self.assertEqual(sorted(os.listdir(tree)),
                         ['Makefile', 'apply-adreno-khaje.py.ran', 'apply-audio-khaje.py.ran', 'apply-boot-wdt.py.ran',
                          'apply-bt-sco-khaje.py.ran', 'apply-camera-khaje.py.ran', 'apply-cpuidle-default-off.py.ran',
                          'apply-dispcc-sm6375.py.ran', 'apply-gcc-khaje.py.ran', 'apply-gpucc-khaje.py.ran',
                          'apply-hci-qca.py.ran',
                          'apply-ilitek-reset.py.ran', 'apply-lpg-pm6125.py.ran', 'apply-msm-display.py.ran', 'apply-ope-khaje.py.ran',
                          'apply-panel-kd070d76.py.ran', 'apply-pd-mapper-khaje.py.ran',
                          'apply-slimbus-khaje.py.ran', 'apply-tlmm-khaje.py.ran', 'apply-ubwc-khaje.py.ran'])
        self.assertEqual(sorted(os.listdir(os.path.join(self.w, 'src'))), ['linux-9.9.9', 'linux-9.9.9.tar.xz'])
        listed = sorted(os.listdir(tree))
        r2 = self.fetch(sha)                                       # second run: nothing to fetch
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertNotIn('downloading', r2.stdout)
        self.assertEqual(sorted(os.listdir(tree)), listed)

    def test_wrong_sha256_stops_and_leaves_nothing(self):
        r = self.fetch('0' * 64)
        self.assertEqual(r.returncode, 1)
        self.assertIn('SHA-256 mismatch', r.stderr)
        self.assertEqual(os.listdir(os.path.join(self.w, 'src')), [])


if __name__ == '__main__':
    unittest.main()
