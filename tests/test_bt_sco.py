# SPDX-License-Identifier: GPL-2.0-only
"""Bluetooth SCO capture on the LTS kernel: patch/apply-bt-sco-khaje.py against excerpts of 6.18's AudioReach, card
and codec build files, the build.sh check and fetch step that go with it, the board DTS's codec and link, and the
topology's SLIMbus graph against the kernel's IDs and the stock parameters."""
import ctypes
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
SCRIPT = os.path.join(ROOT, 'patch', 'apply-bt-sco-khaje.py')
Q6 = 'sound/soc/qcom/qdsp6/'
PORTS_H = 'include/dt-bindings/sound/qcom,q6dsp-lpass-ports.h'
SOURCES = {PORTS_H: 'q6dsp-lpass-ports-6.18-excerpt.h',
           'sound/soc/qcom/common.h': 'qcom-common-6.18-excerpt.h',
           'sound/soc/qcom/sc8280xp.c': 'sc8280xp-6.18-excerpt.c',
           Q6 + 'q6dsp-lpass-ports.c': 'q6dsp-lpass-ports-6.18-excerpt.c',
           Q6 + 'audioreach.h': 'audioreach-6.18-excerpt.h',
           Q6 + 'audioreach.c': 'audioreach-6.18-excerpt.c',
           Q6 + 'topology.c': 'q6apm-topology-6.18-excerpt.c',
           Q6 + 'q6apm-lpass-dais.c': 'q6apm-lpass-dais-6.18-excerpt.c',
           Q6 + 'q6apm-dai.c': 'q6apm-dai-6.18-excerpt.c',
           'sound/soc/codecs/Kconfig': 'codecs-Kconfig-6.18-excerpt',
           'sound/soc/codecs/Makefile': 'codecs-Makefile-6.18-excerpt'}


def read(*path):
    with open(os.path.join(ROOT, *path)) as f:
        return f.read()


def block(text, header):
    """The brace block that opens at or after `header`."""
    i = text.index('{', text.index(header))
    depth = 0
    for j in range(i, len(text)):
        depth += {'{': 1, '}': -1}.get(text[j], 0)
        if depth == 0:
            return text[i:j + 1]
    raise ValueError('unbalanced braces')


class ApplyBtSco(unittest.TestCase):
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

    def run_patch(self, script=SCRIPT):
        return subprocess.run([sys.executable, script, self.tree], capture_output=True, text=True)

    def patch(self):
        r = self.run_patch()
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_port_id_is_new_and_inside_the_arrays(self):
        self.patch()
        ports = {n: int(v) for n, v in re.findall(r'#define (\w+_MI2S_\w+|SLIMBUS_\w+)\s+(\d+)', self.src(PORTS_H))}
        self.assertEqual(ports['SLIMBUS_7_TX'], ports['SENARY_MI2S_TX'] + 1)
        self.assertIn('#define LPASS_MAX_PORT			(SLIMBUS_7_TX + 1)\n', self.src('sound/soc/qcom/common.h'))

    def test_dai_has_the_slimbus_ops(self):
        self.patch()
        s = self.src(Q6 + 'q6dsp-lpass-ports.c')
        self.assertIn('	Q6AFE_CDC_DMA_TX_DAI(SLIMBUS_7_TX),\n};\n', s)
        self.assertRegex(s, r'case SLIMBUS_7_TX:\n\t+q6dsp_audio_fe_dais\[i\]\.ops = cfg->q6slim_ops;')
        self.assertIn('cfg.q6slim_ops = &q6slim_ops;', self.src(Q6 + 'q6apm-lpass-dais.c'))

    def test_hw_params_keeps_the_slimbus_channels(self):
        self.patch()
        s = self.src(Q6 + 'q6apm-lpass-dais.c')
        self.assertIn('.hw_params        = q6slim_hw_params', block(s, 'struct snd_soc_dai_ops q6slim_ops'))
        self.assertNotIn('channel_map', block(s, 'static int q6slim_hw_params('))
        self.assertRegex(block(s, 'static int q6dma_set_channel_map('), r'case SLIMBUS_7_TX:\n\t\tif \(!tx_ch_mask\)')

    def test_module_parameters(self):
        self.patch()
        h, c = self.src(Q6 + 'audioreach.h'), self.src(Q6 + 'audioreach.c')
        # AudioReach's slimbus_api.h: source module, its parameter, device id then eight channel bytes
        self.assertIn('#define MODULE_ID_SLIMBUS_SOURCE	0x0700102A\n', h)
        self.assertRegex(h, r'#define PARAM_ID_SLIMBUS_CONFIG\s+0x08001068\n')
        self.assertRegex(block(h, 'struct param_id_slimbus_cfg'),
                         r'uint32_t slimbus_dev_id;.*\n\tuint8_t shared_channel_mapping\[SLIMBUS_MAX_CHANNELS\];')
        fn = block(c, 'static int audioreach_slimbus_set_media_format(')
        for name in ('PARAM_ID_SLIMBUS_CONFIG', 'PARAM_ID_HW_EP_MF_CFG', 'PARAM_ID_HW_EP_FRAME_SIZE_FACTOR'):
            self.assertIn(f'param_id = {name};', fn)
        self.assertRegex(c, r'case MODULE_ID_SLIMBUS_SOURCE:\n\t\trc = audioreach_slimbus_set_media_format\(')
        self.assertRegex(self.src(Q6 + 'topology.c'),
                         r'case MODULE_ID_SLIMBUS_SOURCE:\n\t\taudioreach_widget_dma_module_load\(')

    def test_link_is_8_khz_mono_and_the_others_keep_theirs(self):
        self.patch()
        s = self.src('sound/soc/qcom/sc8280xp.c')
        fixup = block(s, 'static int sc8280xp_be_hw_params_fixup(')
        self.assertRegex(fixup, r'case SLIMBUS_7_TX:\n\t\trate->min = rate->max = 8000;\n'
                                r'\t\tchannels->min = channels->max = 1;\n\t\tbreak;')
        self.assertLess(fixup.index('rate->min = rate->max = 48000;'), fixup.index('switch (cpu_dai->id)'))
        self.assertRegex(block(s, 'static int sc8280xp_snd_init('), r'case SLIMBUS_7_TX:\n\t\treturn sc8280xp_slim_init\(rtd\);')

    def test_mono_capture_only(self):
        self.patch()
        s = self.src(Q6 + 'q6apm-dai.c')
        self.assertRegex(block(s, 'q6apm_dai_hardware_capture ='), r'\.channels_min =\s+1,')
        self.assertRegex(block(s, 'q6apm_dai_hardware_playback ='), r'\.channels_min =\s+2,')

    def test_goes_on_top_of_the_audio_patch(self):
        self.patch()
        # apply-audio-khaje.py edits two of the same files, at other places
        audio = read('patch', 'apply-audio-khaje.py')
        for anchor in ('SLIMBUS', 'channels_min'):
            self.assertNotIn(anchor, audio)
        fetch = read('lts', 'fetch-kernel.sh')
        steps = [fetch.index(f'python3 $T/patch/apply-{n}-khaje.py /src/linux-$KVER\n') for n in ('audio', 'slimbus', 'bt-sco')]
        self.assertEqual(steps, sorted(steps))

    def test_second_run_changes_nothing(self):
        self.patch()
        once = {p: self.src(p) for p in SOURCES}
        self.patch()
        self.assertEqual({p: self.src(p) for p in SOURCES}, once)
        self.assertEqual(self.src('sound/soc/codecs/wcn3988-sco.c'), read('patch', 'wcn3988-sco.c'))

    def test_build_sh_check_matches_the_patched_tree(self):
        check = re.search(r'cmp -s \$T/patch/wcn3988-sco\.c .*?\|\|', read('build.sh'), re.S).group(0)
        check = check.replace('$T', os.path.abspath(ROOT)).rstrip('|')
        run = lambda: subprocess.run(['sh', '-c', check], cwd=self.tree, capture_output=True).returncode
        self.assertNotEqual(run(), 0)
        self.patch()
        self.assertEqual(run(), 0)
        self.assertRegex(read('lts', 'kconfig-required.txt'), r'(?m)^CONFIG_SND_SOC_WCN3988_SCO=y\b')
        self.assertIn('config SND_SOC_WCN3988_SCO\n', self.src('sound/soc/codecs/Kconfig'))


class Codec(unittest.TestCase):
    def setUp(self):
        self.src = read('patch', 'wcn3988-sco.c')

    def define(self, name):
        return re.search(rf'#define {re.escape(name)}\s+(.*)', self.src).group(1)

    def test_registers_are_the_vendors(self):
        # btfm_slim_slave.h: SLAVE_SB_PGD_PORT_TX_CFGN, _TX_PORTn_MULTI_CHNL_0, _PORT_TX_OR_UR_CFGN; offset 0x800
        self.assertTrue(self.define('REG(x)').startswith('(0x800 + (x))'))
        self.assertEqual(self.define('PORT_TX_CFG(n)'), 'REG(0x50 + (n))')
        self.assertEqual(self.define('PORT_TX_MULTI_CHNL(n)'), 'REG(0x100 + 4 * (n))')
        self.assertEqual(self.define('PORT_TX_OR_UR_CFG(n)'), 'REG(0x1f0 + (n))')

    def test_card_registers_without_the_bus(self):
        probe = block(self.src, 'static int wcn3988_sco_probe(')
        self.assertNotIn('slim', probe.replace('wcn3988_sco', ''))
        self.assertIn('platform_driver', self.src)

    def test_channel_is_active_before_the_graph_starts(self):
        # the CPU DAI starts the graph in its prepare, before the codec's; codecs get their parameters first
        ops = block(self.src, 'struct snd_soc_dai_ops wcn3988_sco_dai_ops')
        self.assertNotIn('.prepare', ops)
        self.assertNotIn('.hw_free', ops)
        self.assertIn('wcn3988_sco_start(sco)', block(self.src, 'static int wcn3988_sco_hw_params('))
        self.assertIn('wcn3988_sco_stop(', block(self.src, 'static void wcn3988_sco_shutdown('))
        patch = read('patch', 'apply-bt-sco-khaje.py')
        self.assertIn('q6apm_graph_stop(', block(patch, 'static int q6slim_hw_free('))
        self.assertIn('.hw_free	= q6slim_hw_free', patch)

    def test_port_before_connection_before_channel(self):
        start = block(self.src, 'static int wcn3988_sco_start(')
        order = [start.index(f) for f in ('pm_runtime_resume_and_get(', 'wcn3988_sco_address(ifd)', 'wcn3988_sco_port_on(sco)',
                                          'slim_stream_prepare(', 'slim_stream_enable(')]
        self.assertEqual(order, sorted(order))


@unittest.skipUnless(shutil.which('cc'), 'needs a C compiler')
class CodecReferences(unittest.TestCase):
    """patch/wcn3988-sco.c on this machine, over functions that count references: no failure leaves one behind."""
    HARNESS = """
static struct wcn3988_sco sco;
EXPORT int start(int at, int present, int wrong)
{
	struct snd_pcm_hw_params params = { 8000 };
	struct snd_soc_dai dai = { &sco };
	static struct device dev;

	sco.dev = &dev;
	step = errors = 0; fail_at = at; bus_present = present; wrong_read = wrong;
	return wcn3988_sco_dai_ops.hw_params(NULL, &params, &dai);
}
EXPORT void stop(void)
{
	struct snd_soc_dai dai = { &sco };

	step = fail_at = 0;
	wcn3988_sco_dai_ops.shutdown(NULL, &dai);
}
EXPORT int steps(void) { return step; }
EXPORT const char *error(void) { return errors ? last_error : ""; }
EXPORT int held(void) { return dev_refs + 10 * pm_refs + 100 * streams + 1000 * channel_on; }
EXPORT int reg(int r) { return regs[r]; }
"""
    HELD = 1112     # both devices, one PM reference, one stream, the channel

    def setUp(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        fixtures = [read('tests', 'fixtures', f) for f in ('slimbus-stubs.h', 'wcn3988-sco-stubs.h')]
        with open(os.path.join(d, 'sco.c'), 'w') as f:
            f.write('\n'.join(fixtures + [re.sub(r'#include <.*\n', '', read('patch', 'wcn3988-sco.c')), self.HARNESS]))
        r = subprocess.run(['cc', '-w', '-shared', '-fPIC', '-o', os.path.join(d, 'sco.so'), os.path.join(d, 'sco.c')],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.lib = ctypes.CDLL(os.path.join(d, 'sco.so'))
        self.lib.error.restype = ctypes.c_char_p

    def test_start_and_stop(self):
        self.assertEqual(self.lib.start(0, 1, 0), 0)
        self.assertEqual(self.lib.held(), self.HELD)
        self.assertEqual([self.lib.reg(r) for r in (0x900, 0x9f0, 0x850)], [1, 3, 3])
        # new parameters without a shutdown in between
        self.assertEqual(self.lib.start(0, 1, 0), 0)
        self.assertEqual(self.lib.held(), self.HELD)
        self.lib.stop()
        self.assertEqual((self.lib.held(), self.lib.reg(0x850)), (0, 0))
        self.lib.stop()
        self.assertEqual(self.lib.held(), 0)

    def test_every_failure_is_logged_and_leaves_nothing_behind(self):
        self.assertEqual(self.lib.start(0, 1, 0), 0)
        n = self.lib.steps()
        self.lib.stop()
        self.assertEqual(n, 14)     # 2 devices, wake-up, 2 addresses, 3 writes with their reads, 3 stream calls
        for wrong in (0, 1):
            for at in range(1, n + 1):
                with self.subTest(at=at, wrong=wrong):
                    self.assertLess(self.lib.start(at, 1, wrong), 0)
                    self.assertEqual(self.lib.held(), 0)
                    self.assertTrue(self.lib.error())
        self.assertEqual(self.lib.start(0, 1, 0), 0)    # and the next one works
        self.lib.stop()

    def test_without_the_controller(self):
        self.assertEqual(self.lib.start(0, 0, 0), -19)  # ENODEV
        self.assertIn(b'not armed', self.lib.error())
        self.assertEqual(self.lib.held(), 0)


class BoardAndTopology(unittest.TestCase):
    def setUp(self):
        self.dts = read('lts', 'sm6225-toss-front2.dts')
        self.m4 = read('rootfs', 'topology', 'Toss-Front2.m4')
        self.sub = read('rootfs', 'topology', 'subgraph-device-slimbus-capture.m4')

    def test_link_and_codec_nodes(self):
        link = block(self.dts, 'bt-sco-capture-dai-link ')
        self.assertIn('sound-dai = <&bt_sco_codec>;', link)
        self.assertIn('sound-dai = <&q6apmbedai SLIMBUS_7_TX>;', link)
        codec = block(self.dts, 'bt_sco_codec: ')
        self.assertIn(re.search(r'\.compatible = ("[^"]*")', read('patch', 'wcn3988-sco.c')).group(1), codec)
        self.assertIn('slim-codec-dev = <&wcn3988_slim>;', codec)
        self.assertIn('slim-ifc-dev = <&wcn3988_ifd>;', codec)

    def test_topology_ids_are_the_kernels(self):
        patch = read('patch', 'apply-bt-sco-khaje.py')
        port = re.search(r'#define SLIMBUS_7_TX\t+(\d+)', patch).group(1)
        self.assertIn(f"define(`SLIMBUS_7_TX', `{port}')", self.m4)
        self.assertIn(f'device{port}.logger1', self.m4)
        module = re.search(r'#define MODULE_ID_SLIMBUS_SOURCE\t(0x\w+)', patch).group(1)
        self.assertIn(f"define(`MODULE_ID_SLIMBUS_SOURCE', `{module}')", self.sub)

    def test_stock_parameters(self):
        # resource manager: SLIM-DEV1-TX-7, 8 kHz, 1 channel, 16 bit; agm sends SLIM-DEV1 as slimbus_dev_id 0, whatever
        # the ACDB's default (1) says; ACDB, sub-graph 0xb0000015: channel 0x9f
        dev = self.m4[self.m4.index('DEVICE_SG_ADD(subgraph-device-slimbus-capture.m4'):]
        args = [a.strip() for a in dev[dev.index('(') + 1:dev.index(')')].split(',')]
        self.assertEqual(args[3:12], ["`S16_LE'", '8000', '8000', '1', '1', '0', '0', '0', 'DATA_FORMAT_FIXED_POINT'])
        self.assertIn('#define SCO_TX_CHANNEL\t\t%d\n' % 0x9f, read('patch', 'wcn3988-sco.c'))

    def test_image_build_finds_the_local_macros(self):
        self.assertIn('m4 -I "$STAGE/art" -I /tf2/rootfs/topology /tf2/rootfs/topology/Toss-Front2.m4', read('rootfs', 'scripts', 'mkimage.sh'))


if __name__ == '__main__':
    unittest.main()
