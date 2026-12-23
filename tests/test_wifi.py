# SPDX-License-Identifier: GPL-2.0-only
"""Wi-Fi on the LTS kernel: patch/apply-pd-mapper-khaje.py against an excerpt of 6.18's qcom_pd_mapper.c, the board DTS's modem and WCN3988 WLAN nodes against the stock ones,
rootfs/scripts/ath10k-board2.py against ath10k's board-2.bin search, WIFI_ADDR in rootfs/config.sh, and
the rootfs side (iwd, rmtfs read-only, tqftpserv, wlan0)."""
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
TOOL = os.path.join(ROOT, 'rootfs', 'scripts', 'ath10k-board2.py')
STOCK = subprocess.run(['sh', '-c', '. rootfs/config.sh; printf %s "$STOCK_FDT"'], cwd=ROOT,
                       capture_output=True, text=True, check=True).stdout   # the stock device tree
BOARD_NAME = 'bus=snoc,qmi-board-id=ff,qmi-chip-id=150,variant=Toss_Front2'


def read(*path):
    with open(os.path.join(ROOT, *path)) as f:
        return f.read()


def block(text, start):
    """The text of the brace block that opens at or after index start."""
    i = text.index('{', start)
    depth = 0
    for j in range(i, len(text)):
        depth += {'{': 1, '}': -1}.get(text[j], 0)
        if depth == 0:
            return text[i:j + 1]
    raise ValueError('unbalanced braces')


def tool(*args):
    return subprocess.run([sys.executable, TOOL, *args], capture_output=True, text=True)


def ath10k_search_bd(buf, boardname):
    """drivers/net/wireless/ath/ath10k/core.c: magic check (ath10k_core_fetch_board_data_api_n), then
    ath10k_core_search_bd and ath10k_core_parse_bd_ie_board for ATH10K_BD_IE_BOARD; the board data or
    None. Raises on the length errors the kernel reports as -EINVAL."""
    magic = b'QCA-ATH10K-BOARD\0'
    if buf[:len(magic)] != magic:
        raise ValueError('magic')
    data = buf[(len(magic) + 3) & ~3:]
    while len(data) > 8:
        ie_id, ie_len = struct.unpack_from('<II', data)
        data = data[8:]
        if len(data) < (ie_len + 3) & ~3:
            raise ValueError('ie length')
        if ie_id == 0:
            sub, found = data[:ie_len], False
            while len(sub) > 8:
                sid, slen = struct.unpack_from('<II', sub)
                sub = sub[8:]
                if len(sub) < (slen + 3) & ~3:
                    raise ValueError('board ie length')
                if sid == 0 and sub[:slen] == boardname.encode():
                    found = True
                elif sid == 1 and found:
                    return sub[:slen]
                sub = sub[(slen + 3) & ~3:]
        data = data[(ie_len + 3) & ~3:]
    return None


class ApplyPdMapperKhaje(unittest.TestCase):
    SCRIPT = os.path.join(ROOT, 'patch', 'apply-pd-mapper-khaje.py')

    def setUp(self):
        self.tree = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.tree, 'drivers/soc/qcom'))
        self.c = os.path.join(self.tree, 'drivers/soc/qcom/qcom_pd_mapper.c')
        shutil.copy(os.path.join(ROOT, 'tests', 'fixtures', 'qcom_pd_mapper-6.18-excerpt.c'), self.c)

    def tearDown(self):
        shutil.rmtree(self.tree)

    def run_patch(self):
        return subprocess.run([sys.executable, self.SCRIPT, self.tree], capture_output=True, text=True)

    def test_khaje_maps_to_sm6115(self):
        self.assertEqual(self.run_patch().returncode, 0)
        with open(self.c) as f:
            s = f.read()
        self.assertIn('\t{ .compatible = "qcom,khaje", .data = sm6115_domains, },\n'
                      '\t{ .compatible = "qcom,sm4250", .data = sm6115_domains, },', s)
        # sm6115_domains has the WLAN domain of the modem
        self.assertIn('\t&mpss_wlan_pd,\n', block(s, s.index('*sm6115_domains[] = {')))
        # the string build.sh checks for
        self.assertRegex(read('build.sh'), r"grep -q '\"qcom,khaje\", \.data = sm6115_domains' "
                                           r"drivers/soc/qcom/qcom_pd_mapper\.c")
        self.assertIn('"qcom,khaje", .data = sm6115_domains', s)

    def test_second_run_changes_nothing(self):
        self.run_patch()
        with open(self.c) as f:
            once = f.read()
        self.assertEqual(self.run_patch().returncode, 0)
        with open(self.c) as f:
            self.assertEqual(f.read(), once)

    def test_refuses_unknown_source(self):
        with open(self.c, 'w') as f:
            f.write('/* not qcom_pd_mapper.c */\n')
        r = self.run_patch()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('not the source this patch is for', r.stderr)

    def test_fetch_kernel_applies_it(self):
        self.assertIn('python3 $T/patch/apply-pd-mapper-khaje.py /src/linux-$KVER\n', read('lts', 'fetch-kernel.sh'))


class Board2Tool(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.bd = os.path.join(self.d, 'bdwlan.bin')
        self.out = os.path.join(self.d, 'board-2.bin')

    def tearDown(self):
        for f in os.listdir(self.d):
            os.remove(os.path.join(self.d, f))
        os.rmdir(self.d)

    def pack(self, data, name=BOARD_NAME):
        with open(self.bd, 'wb') as f:
            f.write(data)
        return tool('pack', self.bd, name, self.out)

    def test_ath10k_finds_the_data_under_its_name(self):
        for n in (26328, 26329, 26330, 26331):          # the WCN3990 board size and every padding case
            with self.subTest(size=n):
                data = bytes(range(256)) * (n // 256) + bytes(n % 256)
                r = self.pack(data)
                self.assertEqual(r.returncode, 0, r.stderr)
                with open(self.out, 'rb') as f:
                    buf = f.read()
                self.assertEqual(len(buf) % 4, 0)
                self.assertEqual(ath10k_search_bd(buf, BOARD_NAME), data)
                # the fallback names ath10k tries next do not match, so a wrong id fails loudly
                self.assertIsNone(ath10k_search_bd(buf, 'bus=snoc,qmi-board-id=ff,qmi-chip-id=150'))
                self.assertIsNone(ath10k_search_bd(buf, 'bus=snoc,qmi-board-id=ff'))

    def test_list_names_the_entry(self):
        self.pack(b'\x01' * 100)
        r = tool('list', self.out)
        self.assertEqual((r.returncode, r.stdout), (0, BOARD_NAME + '\n'))

    def test_refuses_empty_data_and_bad_names(self):
        for data, name, msg in ((b'', BOARD_NAME, 'empty board data'), (b'x', '', 'not printable ASCII'),
                                (b'x', 'bus=snoc,variant=Tö', 'not printable ASCII'),
                                (b'x', 'bus=snoc\n', 'not printable ASCII')):
            with self.subTest(name=name, size=len(data)):
                if os.path.exists(self.out):
                    os.remove(self.out)
                r = self.pack(data, name)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn(msg, r.stderr)
                self.assertFalse(os.path.exists(self.out))

    def test_list_refuses_other_files(self):
        with open(self.out, 'wb') as f:
            f.write(b'QCA-ATH10K\0\0' + b'\0' * 16)            # a firmware-N.bin
        r = tool('list', self.out)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('not a board-2.bin', r.stderr)
        with open(self.out, 'wb') as f:                     # an IE that runs past the end
            f.write(b'QCA-ATH10K-BOARD\0\0\0\0' + struct.pack('<II', 0, 64) + b'\0' * 8)
        r = tool('list', self.out)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('runs past the end', r.stderr)

    def test_usage(self):
        r = tool('pack', self.bd)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('ath10k-board2.py pack', r.stderr)
        r = tool('list', os.path.join(self.d, 'missing'))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('ath10k-board2:', r.stderr)


class BoardWifi(unittest.TestCase):
    """The board DTS against the stock icnss and remoteproc-mss nodes (the stock live_fdt.dts, STOCK_FDT)."""
    # ath10k supply -> (stock icnss supply, regulator, stock runtime voltage in uV; regulator_summary.txt)
    SUPPLIES = {'vdd-0.8-cx-mx': ('vdd-cx-mx', 'l8', 640000), 'vdd-1.8-xo': ('vdd-1.8-xo', 'l16', 1800000),
                'vdd-1.3-rfa': ('vdd-1.3-rfa', 'l17', 1304000), 'vdd-3.3-ch0': ('vdd-3.3-ch0', 'l23', 3200000)}

    def setUp(self):
        self.dts = read('lts', 'sm6225-toss-front2.dts')
        self.wifi = block(self.dts, self.dts.index('&wifi {'))
        self.mpss = block(self.dts, self.dts.index('&remoteproc_mpss {'))

    def test_wifi_on_the_stock_rails(self):
        self.assertIn('status = "okay";', self.wifi)
        regs = self.dts[self.dts.index('&rpm_requests {'):]
        for supply, (_, ldo, uv) in self.SUPPLIES.items():
            with self.subTest(supply=supply):
                self.assertIn(f'{supply}-supply = <&pm6125_{ldo}>;', self.wifi)
                r = block(regs, regs.index(f'pm6125_{ldo}: {ldo} {{'))
                self.assertIn(f'regulator-min-microvolt = <{uv}>;', r)
                self.assertIn(f'regulator-max-microvolt = <{uv}>;', r)

    def test_board_data_name_and_directory(self):
        # ath10k: <fw dir>/<firmware-name>/board-2.bin, entry "...,variant=<qcom,calibration-variant>"
        variant = re.search(r'qcom,calibration-variant = "([^"]+)";', self.wifi).group(1)
        subdir = re.search(r'firmware-name = "([^"]+)";', self.wifi).group(1)
        self.assertEqual(BOARD_NAME, f'bus=snoc,qmi-board-id=ff,qmi-chip-id=150,variant={variant}')
        check = read('rootfs', 'scripts', 'check-image.sh')
        self.assertIn(f'bd=ath10k/WCN3990/hw1.0/{subdir}/board-2.bin', check)
        self.assertIn(f"ath10k-board2.py list $M/usr/lib/firmware/$bd | grep -qx '{BOARD_NAME}'", check)
        self.assertIn(f'ath10k/WCN3990/hw1.0/{subdir}/board-2.bin', read('rootfs', 'config.sh'))

    def test_mac_placeholder_at_the_path_build_sh_fills(self):
        self.assertIn('local-mac-address = [00 00 00 00 00 00];', self.wifi)
        self.assertIn('dt_addr WIFI_ADDR /soc@0/wifi@c800000 local-mac-address\n', read('build.sh'))

    def test_modem_runs_the_device_firmware(self):
        self.assertIn('status = "okay";', self.mpss)
        fw = re.search(r'firmware-name = "([^"]+)";', self.mpss).group(1)
        self.assertEqual(fw, 'qcom/sm6225/toss-front2/modem.mdt')
        # tqftpserv serves wlanmdsp.mbn from the directory of the modem's firmware
        check = read('rootfs', 'scripts', 'check-image.sh')
        self.assertRegex(check, r'for f in [^;]*\bmodem\.mdt wlanmdsp\.mbn; do')
        # the rmtfs buffer is upstream's, not deleted
        self.assertNotIn('/delete-node/ &rmtfs_mem;', self.dts)

    def test_stock_nodes_match(self):
        if not os.path.exists(STOCK):
            self.skipTest(f'{STOCK} missing')
        with open(STOCK) as f:
            s = f.read()
        icnss = block(s, s.index('icnss: qcom,icnss@C800000 {'))
        self.assertIn('reg = <0xc800000 0x800000 0xb0000000 0x10000>;', icnss)
        self.assertIn('iommus = <0x7e 0x1a0 0x01>;', icnss)
        for supply, (prop, ldo, _) in self.SUPPLIES.items():
            ph = re.search(prop + r'-supply = <(0x[0-9a-f]+)>;', icnss).group(1)
            self.assertRegex(s, rf'pm6125_{ldo}: regulator-{ldo} \{{[^}}]*phandle = <{ph}>;', supply)
        # the MSA region and the modem region at upstream sm6115's addresses
        self.assertIn('wlan_msa_mem: wlan_msa_region@51900000 {', s)
        self.assertIn('reg = <0x00 0x51900000 0x00 0x100000>;', block(s, s.index('wlan_msa_mem:')))
        self.assertIn('reg = <0x00 0x4ab00000 0x00 0x6900000>;', block(s, s.index('pil_modem_mem:')))
        mss = block(s, s.index('modem_pas: remoteproc-mss@6080000 {'))
        self.assertIn('compatible = "qcom,khaje-modem-pas";', mss)
        self.assertIn('interrupt-names = "wdog", "fatal", "handover", "ready", "stop-ack", "shutdown-ack";', mss)
        # smp2p bits: fatal 0, ready 1, handover 2, stop-ack 3, shutdown-ack 7 (upstream sm6115.dtsi's order)
        self.assertIn('interrupts-extended = <0x01 0x00 0x133 0x01 0xda 0x00 0x00 0xda 0x02 0x00 0xda 0x01 0x00 '
                      '0xda 0x03 0x00 0xda 0x07 0x00>;', mss)
        rmtfs = block(s, s.index('qcom,rmtfs_sharedmem@0 {'))
        self.assertIn('reg = <0x00 0x200000>;', rmtfs)          # 2 MiB, client 1, as upstream's rmtfs_mem
        self.assertIn('qcom,client-id = <0x01>;', rmtfs)
        # upstream sm6115.dtsi's rmtfs_mem (0x89b01000, 2 MiB) overlaps no fixed stock reserved region
        rm = block(s, s.index('reserved-memory {'))
        for a, n in re.findall(r'reg = <0x00 (0x[0-9a-f]+) 0x00 (0x[0-9a-f]+)>;', rm):
            a, n = int(a, 16), int(n, 16)
            self.assertFalse(a < 0x89b01000 + 0x200000 and 0x89b01000 < a + n, hex(a))

    def test_kconfig(self):
        req = dict(re.findall(r'^(CONFIG_\w+)=(\w+)', read('lts', 'kconfig-required.txt'), re.M))
        for opt in ('CFG80211', 'MAC80211', 'ATH10K', 'ATH10K_SNOC', 'QCOM_Q6V5_PAS', 'QCOM_SYSMON', 'QRTR',
                    'QRTR_SMD', 'QCOM_PD_MAPPER', 'QCOM_RMTFS_MEM',
                    # iwd's check_crypto()
                    'CRYPTO_USER_API_HASH', 'CRYPTO_USER_API_SKCIPHER', 'CRYPTO_MD5', 'CRYPTO_DES', 'CRYPTO_MD4',
                    'KEY_DH_OPERATIONS', 'PKCS8_PRIVATE_KEY_PARSER'):
            self.assertEqual(req.get('CONFIG_' + opt), 'y', opt)


class RootfsWifi(unittest.TestCase):
    def config(self, *names):
        return subprocess.run(['sh', '-c', '. rootfs/config.sh; echo ' + ' '.join(f'"${n}"' for n in names)],
                              cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()

    def unit(self, name):
        return read('rootfs', 'overlay', 'etc', 'systemd', 'system', name)

    def test_wifi_addr_is_a_fixed_local_unicast_address(self):
        addr, bt, host, dev = self.config('WIFI_ADDR', 'BT_ADDR', 'USB_HOST_ADDR', 'USB_DEV_ADDR')
        self.assertRegex(addr, r'^([0-9a-f]{2}:){5}[0-9a-f]{2}$')
        self.assertEqual(int(addr[:2], 16) & 0b11, 0b10, f'{addr}: not locally administered unicast')
        self.assertNotIn(addr, (bt, host, dev))

    def test_packages(self):
        packages = self.config('PACKAGES')
        for p in ('iwd', 'rmtfs', 'tqftpserv', 'linux-firmware-qualcomm-wireless'):
            self.assertIn(p, packages)
        for p in ('qrtr-tools', 'wpasupplicant', 'network-manager'):   # kernel name service; iwd only
            self.assertNotIn(p, packages)

    def test_rmtfs_never_writes_the_efs(self):
        u = self.unit('rmtfs.service')
        cmd = re.search(r'(?m)^ExecStart=(.*)$', u).group(1).split()
        self.assertEqual(cmd[-4:], ['/usr/bin/rmtfs', '-r', '-P', '-s'])
        self.assertIn('DevicePolicy=closed\n', u)
        self.assertEqual(re.findall(r'(?m)^DeviceAllow=(.*)$', u), ['block-sd r', '/dev/qcom_rmtfs_mem1 rw'])
        self.assertNotIn('qrtr-ns', re.sub(r'(?m)^#.*\n', '', u))
        self.assertIn('ConditionPathExists=/sys/class/rmtfs/qcom_rmtfs_mem1\n', u)
        self.assertRegex(u, r'(?m)^After=.*\btqftpserv\.service\b')   # wlanmdsp.mbn is served when the modem asks

    def test_firmware_5_of_the_board_directory(self):
        # the package's qrb4210 copy: single-chan-info-per-channel, as this WLAN.HL.3.2 firmware reports scans
        subdir = re.search(r'firmware-name = "([^"]+)";', block(read('lts', 'sm6225-toss-front2.dts'),
                           read('lts', 'sm6225-toss-front2.dts').index('&wifi {'))).group(1)
        link = os.path.join(ROOT, 'rootfs/overlay/usr/lib/firmware/ath10k/WCN3990/hw1.0', subdir, 'firmware-5.bin.zst')
        self.assertEqual(os.readlink(link), '../qrb4210/firmware-5.bin.zst')

    def test_tqftpserv_without_qrtr_ns(self):
        u = self.unit('tqftpserv.service')
        self.assertNotIn('qrtr-ns', re.sub(r'(?m)^#.*\n', '', u))
        self.assertRegex(u, r'(?m)^ExecStart=.*/usr/bin/tqftpserv$')
        cond = re.search(r'(?m)^ConditionPathExists=.*$', self.unit('rmtfs.service')).group(0)
        self.assertIn(cond + '\n', u)

    def test_iwd_keeps_the_driver_s_interface(self):
        # replacing wlan0 at boot fails now and then and leaves no Wi-Fi
        with open(os.path.join(ROOT, 'rootfs/overlay/etc/iwd/main.conf')) as f:
            lines = [l for l in f.read().splitlines() if l and not l.startswith('#')]
        self.assertEqual(lines, ['[DriverQuirks]', 'DefaultInterface=ath10k_snoc'])

    def test_iwd_waits_for_wlan0(self):
        etc = os.path.join(ROOT, 'rootfs/overlay/etc')
        with open(os.path.join(etc, 'systemd/system/iwd.service.d/tf2-wlan0.conf')) as f:
            drop_in = f.read()
        self.assertIn('ConditionPathExists=/sys/class/net/wlan0\n', drop_in)
        self.assertIn('After=rmtfs.service\n', drop_in)   # stopped before the modem at shutdown
        with open(os.path.join(etc, 'udev/rules.d/90-tf2-wifi.rules')) as f:
            self.assertIn('ACTION=="add", SUBSYSTEM=="net", KERNEL=="wlan0", TAG+="systemd", '
                          'ENV{SYSTEMD_WANTS}+="iwd.service"\n', f.read())

    def test_services_enabled_and_wlan0_configured(self):
        enabled = read('rootfs', 'scripts', 'customize.sh')
        for u in ('rmtfs.service', 'tqftpserv.service', 'iwd.service'):
            self.assertIn(u, enabled)
        net = read('rootfs', 'overlay', 'etc', 'systemd', 'network', '30-wlan0.network')
        self.assertIn('Name=wlan0\n', net)
        self.assertIn('DHCP=yes\n', net)
        # iwd's .link renames nothing once masked; wlan0 keeps its kernel name like eth0 and usb0
        self.assertEqual(os.readlink(os.path.join(ROOT, 'rootfs/overlay/etc/systemd/network/80-iwd.link')),
                         '/dev/null')


if __name__ == '__main__':
    unittest.main()
