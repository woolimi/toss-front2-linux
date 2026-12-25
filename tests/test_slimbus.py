# SPDX-License-Identifier: GPL-2.0-only
"""SLIMbus on the LTS kernel: patch/apply-slimbus-khaje.py against excerpts of 6.18's bam_dma.c and
qcom-ngd-ctrl.c, the build.sh check and fetch step that go with it, the kernel options, and the board DTS's
controller, BAM and WCN3988 nodes against the stock ones."""
import ctypes
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
SCRIPT = os.path.join(ROOT, 'patch', 'apply-slimbus-khaje.py')
STOCK = subprocess.run(['sh', '-c', '. rootfs/config.sh; printf %s "$STOCK_FDT"'], cwd=ROOT,
                       capture_output=True, text=True, check=True).stdout   # the stock device tree
BAM = 'drivers/dma/qcom/bam_dma.c'
NGD = 'drivers/slimbus/qcom-ngd-ctrl.c'
SOURCES = {BAM: 'bam_dma-6.18-excerpt.c', NGD: 'qcom-ngd-ctrl-6.18-excerpt.c',
           'drivers/slimbus/Kconfig': 'slimbus-Kconfig-6.18-excerpt',
           'drivers/slimbus/Makefile': 'slimbus-Makefile-6.18-excerpt'}


def read(*path):
    with open(os.path.join(ROOT, *path)) as f:
        return f.read()


def block(text, header):
    """The brace block of the first line that contains `header`."""
    i = text.index('{', text.index(header))
    depth = 0
    for j in range(i, len(text)):
        depth += {'{': 1, '}': -1}.get(text[j], 0)
        if depth == 0:
            return text[i:j + 1]
    raise ValueError('unbalanced braces')


def cells(node, prop):
    return [int(c, 0) for g in re.search(rf'\b{re.escape(prop)} = ([^;]*);', node).group(1).split(',')
            for c in g.strip(' \t\n<>').split()]


class ApplySlimbusKhaje(unittest.TestCase):
    def setUp(self):
        self.tree = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tree)
        for path, fixture in SOURCES.items():
            dst = os.path.join(self.tree, path)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy(os.path.join(ROOT, 'tests', 'fixtures', fixture), dst)

    def src(self, path):
        with open(os.path.join(self.tree, path)) as f:
            return f.read()

    def run_patch(self):
        return subprocess.run([sys.executable, SCRIPT, self.tree], capture_output=True, text=True)

    def patch(self):
        r = self.run_patch()
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_nothing_binds_until_armed(self):
        self.patch()
        s = self.src(NGD)
        self.assertIn('static bool armed;\nmodule_param(armed, bool, 0644);\n', s)
        probe = block(s, 'static int qcom_slim_ngd_ctrl_probe(')
        # the first statement, before memory, interrupts, QMI or the PDR lookup
        self.assertEqual(re.search(r'\n\n\t(.*\n.*\n)', probe).group(1),
                         'if (!READ_ONCE(armed))\n\t\treturn -ENODEV;\n')
        self.assertNotIn('armed', re.search(r'CMDLINE_LTS="([^"]*)"', read('build.sh')).group(1))

    def test_bam_registers_are_left_alone_without_a_channel(self):
        self.patch()
        s = self.src(BAM)
        # the interrupt handler reads registers: off from the request until the first channel, off after the last
        self.assertIn('bdev->remote_fifo ? IRQF_NO_AUTOEN : IRQF_TRIGGER_NONE', block(s, 'static int bam_dma_probe('))
        self.assertIn('enable_irq(bdev->irq);', block(s, 'static int bam_alloc_chan('))
        self.assertIn('disable_irq(bdev->irq);', block(s, 'static void bam_free_chan('))

    def test_fifos_fit_the_region_and_never_fill(self):
        self.patch()
        s = self.src(BAM)
        size = int(re.search(r'BAM_REMOTE_FIFO_SIZE\s+SZ_(\d+)', s).group(1))
        entries = size // 8
        self.assertEqual(entries & (entries - 1), 0)     # CIRC_SPACE needs a power of two
        posted = int(re.search(r'QCOM_SLIM_NGD_DESC_NUM\s+(\d+)', read('tests', 'fixtures', SOURCES[NGD])).group(1))
        # usable: one entry less for the ring's size, one less for a ring that must not run full
        self.assertLess(posted, entries - 1)
        dts = read('lts', 'sm6225-toss-front2.dts')
        for pipe in re.findall(r'<&slimbam (\d+)>', dts):
            self.assertLessEqual((int(pipe) + 1) * size, cells(block(dts, 'slimbam: '), 'reg')[7])
        self.assertIn('writel_relaxed(bdev->fifo_size - sizeof(struct bam_desc_hw),', s)

    def test_message_buffers_fit_the_region(self):
        self.patch()
        s = self.src(NGD)
        num, length = (int(re.search(rf'#define {n}\s+(\d+)', s).group(1))
                       for n in ('QCOM_SLIM_NGD_DESC_NUM', 'SLIM_MSGQ_BUF_LEN'))
        self.assertLessEqual((2 * num + 1) * length, cells(block(read('lts', 'sm6225-toss-front2.dts'), 'slim: '), 'reg')[7])

    def test_remote_memory_is_accessed_as_device_memory(self):
        self.patch()
        ngd, bam = self.src(NGD), self.src(BAM)
        for s in (ngd, bam):
            self.assertIn('devm_ioremap_resource(', s)
            self.assertNotRegex(s, 'ioremap_wc|memremap')      # those allow speculative reads
        self.assertNotRegex(block(bam, 'static void bam_start_dma('), r'\bmemcpy\(')
        xfer = block(ngd, 'static int qcom_slim_ngd_xfer_msg(')
        self.assertIn('u32 *pbuf = msg;', xfer)
        self.assertIn('memcpy_toio((void __iomem __force *)slot, msg, SLIM_MSGQ_BUF_LEN);', xfer)
        self.assertIn('memcpy_fromio(buf,', block(ngd, 'static void qcom_slim_ngd_rx('))

    def test_timed_out_message_forgets_its_waiter(self):
        self.patch()
        xfer = block(self.src(NGD), 'static int qcom_slim_ngd_xfer_msg(')
        self.assertLess(xfer.index('ctrl->txdesc[slot_index].comp = NULL;'), xfer.index('return -ETIMEDOUT;', xfer.index('if (!time_left)')))

    def test_second_run_changes_nothing(self):
        self.patch()
        once = {p: self.src(p) for p in SOURCES}
        self.patch()
        self.assertEqual({p: self.src(p) for p in SOURCES}, once)
        self.assertEqual(self.src('drivers/slimbus/slim-enum.c'), read('patch', 'slim-enum.c'))

    def test_channel_definition_starts_as_the_vendors(self):
        self.patch()
        fn = block(self.src(NGD), 'static int qcom_slim_ngd_enable_stream(')
        self.assertIn('wbuf[txn.msg->num_bytes++] = port->ch.data_fmt << 5 | (sdev->laddr & 0x1f);', fn)
        self.assertNotIn('num_bytes++] = sdev->laddr;', fn)

    def test_channels_are_removed_with_the_vendors_message(self):
        self.patch()
        fn = block(self.src(NGD), 'static int qcom_slim_ngd_disable_stream(')
        self.assertIn('= SLIM_CH_REMOVE << 6 | (sdev->laddr & 0x1f);', fn)
        self.assertLess(fn.index('txn.mc = SLIM_USR_MC_CHAN_CTRL;'), fn.index('txn.mc = SLIM_USR_MC_RECONFIG_NOW;'))
        self.assertIn('ctrl->ctrl.disable_stream = qcom_slim_ngd_disable_stream;', self.src(NGD))

    @unittest.skipUnless(shutil.which('cc'), 'needs a C compiler')
    def test_removal_messages_and_transaction_ids(self):
        self.patch()
        s = self.src(NGD)
        head = '#define SLIM_CH_REMOVE\t2\n\nstatic int qcom_slim_ngd_disable_stream(struct slim_stream_runtime *rt)\n'
        self.assertIn(head, s)
        fn = head + block(s, 'static int qcom_slim_ngd_disable_stream(')
        c = read('tests', 'fixtures', 'slimbus-stubs.h') + """
enum { SLIM_MSG_MT_DEST_REFERRED_USER = 6, SLIM_MSG_DEST_LOGICALADDR = 0, SLIM_LA_MGR = 0xff,
       SLIM_USR_MC_CHAN_CTRL = 0x23, SLIM_USR_MC_RECONFIG_NOW = 0x24 };
struct slim_controller { int unused; };
struct slim_device { struct device dev; struct slim_controller *ctrl; u8 laddr; };
struct slim_stream_runtime { struct slim_device *dev; int num_ports; struct { struct { u8 id; } ch; } ports[32]; };
struct slim_val_inf { int num_bytes; u8 *rbuf; const u8 *wbuf; };
struct slim_msg_txn { u8 rl, mt, mc, dt, la, tid; struct slim_val_inf *msg; };
static u8 sent[256]; static int len, next_tid;
static int slim_alloc_txn_tid(struct slim_controller *c, struct slim_msg_txn *t)
{
	if (fails())
		return -ENOSPC;
	tids++;
	t->tid = 0x40 + next_tid++;
	return 0;
}
static void slim_free_txn_tid(struct slim_controller *c, struct slim_msg_txn *t) { tids--; }
static int qcom_slim_ngd_xfer_msg_sync(struct slim_controller *c, struct slim_msg_txn *t)
{
	sent[len++] = t->mc; sent[len++] = t->rl;
	memcpy(sent + len, t->msg->wbuf, t->msg->num_bytes); len += t->msg->num_bytes;
	if (fails())
		return -ETIMEDOUT;
	tids--;		/* the answer frees it */
	return 0;
}
""" + fn + """
EXPORT int run(int at, int ports, u8 *out, int *left, int *logged)
{
	struct slim_device d = { .laddr = 0xcf };
	struct slim_stream_runtime rt = { &d, ports };
	int i, ret;

	for (i = 0; i < ports; i++)
		rt.ports[i].ch.id = 159 + i;
	step = len = next_tid = tids = errors = 0; fail_at = at;
	ret = qcom_slim_ngd_disable_stream(&rt);
	memcpy(out, sent, len); *left = tids; *logged = errors;
	return ret ? ret : len;
}
"""
        path = os.path.join(self.tree, 'disable')
        with open(path + '.c', 'w') as f:
            f.write(c)
        r = subprocess.run(['cc', '-w', '-shared', '-fPIC', '-o', path + '.so', path + '.c'], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        lib = ctypes.CDLL(path + '.so')
        out, left, logged = (ctypes.c_ubyte * 256)(), ctypes.c_int(), ctypes.c_int()
        run = lambda at, ports: (lib.run(at, ports, out, ctypes.byref(left), ctypes.byref(logged)), left.value, logged.value)
        self.assertEqual(run(0, 1), (9, 0, 0))
        # remove (2 << 6) for the client 0xcf & 0x1f, the ID, the channel; then the ID and the whole address
        self.assertEqual(bytes(out[:9]), bytes([0x23, 7, 0x8f, 0x40, 159, 0x24, 6, 0x41, 0xcf]))
        self.assertEqual(run(0, 32)[0], 2 + 34 + 4)     # the most ports a stream can have fit the message
        for at in range(1, 5):
            ret, ids, errs = run(at, 1)
            self.assertLess(ret, 0, at)
            self.assertEqual((ids, errs), (0, 1), at)

    def test_no_message_buffer_ends_as_the_core_cleans_up(self):
        self.patch()
        fn = block(self.src(NGD), 'static int qcom_slim_ngd_xfer_msg(')
        i = fn.index('"Message buffer unavailable')
        self.assertIn('return -ETIMEDOUT;', fn[i:fn.index('}', i)])     # slim_do_transfer() frees the ID and the reference

    def test_refuses_unknown_source(self):
        with open(os.path.join(self.tree, BAM), 'w') as f:
            f.write('/* not bam_dma.c */\n')
        self.assertNotEqual(self.run_patch().returncode, 0)

    def test_build_sh_check_matches_the_patched_tree(self):
        check = re.search(r'cmp -s \$T/patch/slim-enum\.c drivers/slimbus/slim-enum\.c.*?\|\|', read('build.sh'), re.S).group(0)
        check = check.replace('$T', os.path.abspath(ROOT)).rstrip('|')
        run = lambda: subprocess.run(['sh', '-c', check], cwd=self.tree, capture_output=True).returncode
        self.assertNotEqual(run(), 0)
        self.patch()
        self.assertEqual(run(), 0)
        self.assertIn('python3 $T/patch/apply-slimbus-khaje.py /src/linux-$KVER\n', read('lts', 'fetch-kernel.sh'))

    def test_options(self):
        req = read('lts', 'kconfig-required.txt')
        for name in ('SLIMBUS', 'SLIM_QCOM_NGD_CTRL', 'QCOM_BAM_DMA', 'SLIM_ENUM_DEBUGFS'):
            self.assertRegex(req, rf'(?m)^CONFIG_{name}=y\b')


@unittest.skipUnless(os.path.exists(STOCK), f'{STOCK} missing')
class BoardSlimbus(unittest.TestCase):
    """The board DTS against the stock nodes (the stock live_fdt.dts, STOCK_FDT)."""

    def setUp(self):
        dts = read('lts', 'sm6225-toss-front2.dts')
        with open(STOCK) as f:
            stock = f.read()
        self.bam, self.slim = block(dts, 'slimbam: '), block(dts, 'slim: slim-ngd')
        self.stock_bam, self.stock_slim = block(stock, 'slimbam: '), block(stock, 'slim_msm: ')

    def test_registers_and_interrupts(self):
        for ours, theirs in ((self.bam, self.stock_bam), (self.slim, self.stock_slim)):
            r = cells(ours, 'reg')
            self.assertEqual(r[1::2], cells(theirs, 'reg'))    # two cells per address and size here, one there
            self.assertEqual(set(r[::2]), {0})
            self.assertEqual(int(re.search(r'GIC_SPI (\d+) IRQ_TYPE_LEVEL_HIGH', ours).group(1)), cells(theirs, 'interrupts')[1])
            names = r'reg-names = ([^;]*);'
            self.assertEqual(re.search(names, ours).group(1), re.search(names, theirs).group(1))
            self.assertEqual(re.search(r'compatible = "([^"]*)"', ours).group(1), re.search(r'compatible = "([^"]*)"', theirs).group(1))

    def test_bam_and_pipes(self):
        for prop in ('num-channels', 'qcom,ee', 'qcom,num-ees'):
            self.assertEqual(cells(self.bam, prop), cells(self.stock_bam, prop))
        self.assertIn('qcom,controlled-remotely;', self.bam)
        self.assertEqual([int(p) for p in re.findall(r'<&slimbam (\d+)>', self.slim)], cells(self.stock_slim, 'dmas')[1::2])
        self.assertIn('dma-names = "rx", "tx";', self.slim)

    def test_chip_addresses(self):
        generic, ifd = block(self.slim, 'wcn3988_slim: '), block(self.slim, 'wcn3988_ifd: ')
        stock = block(self.stock_slim, 'slimbus: ')
        # the chip enumerates as product 0x220, not as the 0x221 stock describes
        self.assertIn('compatible = "slim217,221";', stock)
        for n in (generic, ifd):
            self.assertIn('compatible = "slim217,220";', n)
        self.assertEqual(cells(generic, 'reg'), cells(stock, 'reg'))
        self.assertEqual(cells(ifd, 'reg'), [0, 0])


class Arming(unittest.TestCase):
    """tf2-slimbus against a fake sysfs, whose files are plain ones."""
    DEV = 'bus/platform/devices/a5c0000.slim-ngd'
    CHIP = 'bus/slimbus/devices/217:220:1:0'
    ARMED = 'module/slim_qcom_ngd_ctrl/parameters/armed'
    BIND = 'bus/platform/drivers/qcom,slim-ngd-ctrl/bind'

    def setUp(self):
        self.sys = tempfile.mkdtemp()
        for d in (self.DEV, 'class/remoteproc/remoteproc0', 'class/remoteproc/remoteproc1',
                  os.path.dirname(self.ARMED), os.path.dirname(self.BIND), os.path.dirname(self.CHIP)):
            os.makedirs(os.path.join(self.sys, d))
        for f, v in {'class/remoteproc/remoteproc0/name': 'modem', 'class/remoteproc/remoteproc0/state': 'running',
                     'class/remoteproc/remoteproc1/name': 'adsp', 'class/remoteproc/remoteproc1/state': 'running',
                     self.ARMED: 'N', self.BIND: ''}.items():
            self.put(f, v)

    def tearDown(self):
        shutil.rmtree(self.sys)

    def put(self, f, v):
        with open(os.path.join(self.sys, f), 'w') as h:
            h.write(v + '\n')

    def get(self, f):
        with open(os.path.join(self.sys, f)) as h:
            return h.read().strip()

    def run_script(self):
        s = read('rootfs', 'overlay', 'usr', 'local', 'sbin', 'tf2-slimbus')
        s = s.replace('/sys/', self.sys + '/').replace('TIMEOUT=10 ', 'TIMEOUT=0 ')
        return subprocess.run(['sh', '-c', s], capture_output=True, text=True)

    def test_arms_and_binds(self):
        os.mkdir(os.path.join(self.sys, self.CHIP))
        r = self.run_script()
        self.assertEqual((r.returncode, r.stdout), (0, 'tf2-slimbus: controller up\n'), r.stderr)
        self.assertEqual((self.get(self.ARMED), self.get(self.BIND)), ('1', 'a5c0000.slim-ngd'))

    def test_leaves_a_bound_controller_alone(self):
        os.mkdir(os.path.join(self.sys, self.CHIP))
        os.mkdir(os.path.join(self.sys, self.DEV, 'driver'))
        self.assertEqual(self.run_script().returncode, 0)
        self.assertEqual((self.get(self.ARMED), self.get(self.BIND)), ('N', ''))

    def test_not_armed_without_the_adsp(self):
        self.put('class/remoteproc/remoteproc1/state', 'offline')
        r = self.run_script()
        self.assertEqual(r.returncode, 1)
        self.assertIn('the ADSP is offline', r.stderr)
        self.assertEqual((self.get(self.ARMED), self.get(self.BIND)), ('N', ''))

    def test_not_armed_without_an_adsp_at_all(self):
        self.put('class/remoteproc/remoteproc1/name', 'cdsp')
        r = self.run_script()
        self.assertEqual(r.returncode, 1)
        self.assertIn('the ADSP is missing', r.stderr)
        self.assertEqual(self.get(self.ARMED), 'N')

    def test_fails_when_the_driver_refuses(self):
        os.mkdir(os.path.join(self.sys, self.CHIP))     # so that only the refusal can end the script
        os.unlink(os.path.join(self.sys, self.BIND))
        os.mkdir(os.path.join(self.sys, self.BIND))     # not writable
        r = self.run_script()
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn('controller up', r.stdout)
        self.assertNotIn('did not register', r.stderr)

    def test_reports_a_controller_that_does_not_register(self):
        r = self.run_script()
        self.assertEqual(r.returncode, 1)
        self.assertIn('did not register', r.stderr)

    def test_unit_is_optional(self):
        u = read('rootfs', 'overlay', 'etc', 'systemd', 'system', 'tf2-slimbus.service')
        self.assertIn('ConditionPathExists=!/etc/tf2-slimbus-off\n', u)
        self.assertIn('ConditionPathExists=/sys/module/slim_qcom_ngd_ctrl/parameters/armed\n', u)
        self.assertRegex(u, r'(?m)^After=.*\btf2-adsp\.service\b.*\btf2-bluetooth\.service\b')
        for word in ('ExecStop', 'Requires', 'Before='):
            self.assertNotIn(word, u)
        self.assertTrue(os.access(os.path.join(ROOT, 'rootfs/overlay/usr/local/sbin/tf2-slimbus'), os.X_OK))


if __name__ == '__main__':
    unittest.main()
