# SPDX-License-Identifier: GPL-2.0-only
"""Audio on the LTS kernel: patch/apply-audio-khaje.py against excerpts of 6.18's lpass-rx-macro.c,
qcom_q6v5_pas.c, sc8280xp.c, soundwire/qcom.c, q6apm-dai.c, wcd937x*.c and aw8738.c, the build.sh check and fetch step that go with it, the board DTS's ADSP,
LPASS, SoundWire, WCD9370, amplifier and sound card nodes against the stock ones, the kernel options,
and the rootfs side (ALSA, the topology, the UCM boot routing, tf2-adsp)."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
SCRIPT = os.path.join(ROOT, 'patch', 'apply-audio-khaje.py')
FIXTURES = os.path.join(ROOT, 'tests', 'fixtures')
STOCK = subprocess.run(['sh', '-c', '. rootfs/config.sh; printf %s "$STOCK_FDT"'], cwd=ROOT,
                       capture_output=True, text=True, check=True).stdout   # the stock device tree
SOURCES = {'sound/soc/codecs/lpass-rx-macro.c': 'lpass-rx-macro-6.18-excerpt.c',
           'drivers/remoteproc/qcom_q6v5_pas.c': 'qcom_q6v5_pas-6.18-excerpt.c',
           'sound/soc/qcom/sc8280xp.c': 'sc8280xp-6.18-excerpt.c',
           'drivers/soundwire/qcom.c': 'soundwire-qcom-6.18-excerpt.c',
           'sound/soc/qcom/qdsp6/q6apm-dai.c': 'q6apm-dai-6.18-excerpt.c',
           'sound/soc/codecs/wcd937x.c': 'wcd937x-6.18-excerpt.c',
           'sound/soc/codecs/wcd937x-sdw.c': 'wcd937x-sdw-6.18-excerpt.c',
           'sound/soc/codecs/aw8738.c': 'aw8738-6.18-excerpt.c',
           'sound/soc/codecs/wcd-clsh-v2.c': 'wcd-clsh-v2-6.18-excerpt.c'}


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


def config(*names):
    return subprocess.run(['sh', '-c', '. rootfs/config.sh; echo ' + ' '.join(f'"${n}"' for n in names)],
                          cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()


class ApplyAudioKhaje(unittest.TestCase):
    def setUp(self):
        self.tree = tempfile.mkdtemp()
        for path, fixture in SOURCES.items():
            os.makedirs(os.path.dirname(os.path.join(self.tree, path)), exist_ok=True)
            shutil.copy(os.path.join(FIXTURES, fixture), os.path.join(self.tree, path))

    def tearDown(self):
        shutil.rmtree(self.tree)

    def run_patch(self):
        return subprocess.run([sys.executable, SCRIPT, self.tree], capture_output=True, text=True)

    def src(self, path):
        with open(os.path.join(self.tree, path)) as f:
            return f.read()

    def all_sources(self):
        return {p: self.src(p) for p in SOURCES}

    def test_rx_macro_sm6115_with_npl(self):
        self.assertEqual(self.run_patch().returncode, 0)
        self.assertIn('\t}, {\n\t\t.compatible = "qcom,sm6115-lpass-rx-macro",\n'
                      '\t\t.data = (void *)LPASS_MACRO_FLAG_HAS_NPL_CLOCK,\n'
                      '\t}, {\n\t\t.compatible = "qcom,sm8250-lpass-rx-macro",\n',
                      self.src('sound/soc/codecs/lpass-rx-macro.c'))

    def test_khaje_adsp_is_sm6115s_without_auto_boot(self):
        self.assertEqual(self.run_patch().returncode, 0)
        s = self.src('drivers/remoteproc/qcom_q6v5_pas.c')
        base = block(s, s.index('adsp_resource_init = {'))
        khaje = block(s, s.index('khaje_adsp_resource = {'))
        self.assertIn('.auto_boot = true,', base)
        self.assertEqual(khaje, base.replace('.auto_boot = true,', '.auto_boot = false,'))
        self.assertIn('\t{ .compatible = "qcom,khaje-adsp-pas", .data = &khaje_adsp_resource},\n'
                      '\t{ .compatible = "qcom,sm6115-adsp-pas", .data = &adsp_resource_init},\n', s)

    def test_khaje_sound_card(self):
        self.assertEqual(self.run_patch().returncode, 0)
        s = self.src('sound/soc/qcom/sc8280xp.c')
        self.assertIn('\t{.compatible = "qcom,khaje-sndcard", "khaje"},\n', s)

    def test_soundwire_status_synced_after_enumeration(self):
        self.assertEqual(self.run_patch().returncode, 0)
        s = self.src('drivers/soundwire/qcom.c')
        sync = block(s, s.index('static void qcom_swrm_sync_status('))
        # defined before use, after the status helper it calls
        self.assertLess(s.index('static void qcom_swrm_get_device_status('), s.index('static void qcom_swrm_sync_status('))
        self.assertLess(s.index('static void qcom_swrm_sync_status('), s.index('static irqreturn_t qcom_swrm_irq_handler('))
        # the interrupt handler is held off while the status goes to the bus core
        self.assertRegex(sync, r'disable_irq\(ctrl->irq\);\n\tqcom_swrm_get_device_status\(ctrl\);\n'
                               r'\tsdw_handle_slave_status\(&ctrl->bus, ctrl->status\);\n\tenable_irq\(ctrl->irq\);')
        # waits up to 50 ms for a peripheral at an assigned number (status above device 0), warns if none
        self.assertIn('if (val >> SWRM_MCP_SLV_STATUS_SZ)\n\t\t\tbreak;', sync)
        self.assertRegex(sync, r'if \(!\(val >> SWRM_MCP_SLV_STATUS_SZ\)\)\n\t\tdev_warn\(ctrl->dev, "[^"\n]*\\n", val\);\n')
        # the names it relies on are the 6.18 driver's
        for name in ('#define SWRM_MCP_SLV_STATUS_SZ', '\tint irq;\n', 'static void qcom_swrm_get_device_status('):
            self.assertIn(name, s)
        self.assertIn('msecs_to_jiffies(TIMEOUT_MS));\n\tqcom_swrm_sync_status(ctrl);\n\tret = qcom_swrm_register_dais(ctrl);', s)

    def test_class_h_turns_off_at_post_pa_on_v3_codecs(self):
        self.assertEqual(self.run_patch().returncode, 0)
        s = self.src('sound/soc/codecs/wcd-clsh-v2.c')
        fn = block(s, s.index('int wcd_clsh_ctrl_set_state('))
        # the held state returns early for PRE_DAC, and for POST_PA only on the older codecs
        self.assertIn('if (nstate == ctrl->state &&\n'
                      '\t    (clsh_event == WCD_CLSH_EVENT_PRE_DAC || ctrl->codec_version < WCD937X))\n'
                      '\t\treturn 0;', fn)
        self.assertEqual(fn.count('nstate == ctrl->state'), 1)
        post = fn[fn.index('case WCD_CLSH_EVENT_POST_PA:'):]
        self.assertRegex(post, r'_wcd_clsh_ctrl_set_state\(ctrl, nstate, CLSH_REQ_DISABLE, mode\);\n'
                               r'\t\tif \(ctrl->codec_version >= WCD937X\)\n\t\t\tnstate = WCD_CLSH_STATE_IDLE;\n'
                               r'\t\tbreak;\n\t}\n\n\tctrl->state = nstate;')
        # PRE_DAC still enables and records the state
        self.assertIn('_wcd_clsh_ctrl_set_state(ctrl, nstate, CLSH_REQ_ENABLE, mode);', fn)

    def test_port_without_word_length_gets_no_word_length_write(self):
        self.assertEqual(self.run_patch().returncode, 0)
        s = self.src('drivers/soundwire/qcom.c')
        # the ports keep upstream's port parameters (none without a DT word length)
        cp = block(s, s.index('static int qcom_swrm_compute_params('))
        self.assertEqual(cp.count('if (pcfg->word_length != SWR_INVALID_PARAM) {'), 2)
        # no master word length write for a port without parameters (bps 0)
        pp = block(s, s.index('static int qcom_swrm_port_params('))
        self.assertIn('if (!p_params->bps)\n\t\treturn 0;\n\n'
                      '\treturn ctrl->reg_write(ctrl, SWRM_DP_BLOCK_CTRL_1(p_params->num),', pp)
        # the peripheral's LO port word length is read-only (RX table only)
        w = self.src('sound/soc/codecs/wcd937x-sdw.c')
        rx = block(w, w.index('wcd937x_rx_dpn_prop[WCD937X_MAX_SWR_PORTS] = {'))
        lo = rx[rx.index('.num = 4,'):]
        self.assertIn('.read_only_wordlength = true, },', lo[:lo.index('}')+3])
        self.assertEqual(w.count('read_only_wordlength'), 1)

    def test_playback_buffer_below_the_dsp_map_limit(self):
        self.assertEqual(self.run_patch().returncode, 0)
        s = self.src('sound/soc/qcom/qdsp6/q6apm-dai.c')
        # the khaje DSP maps 442368 bytes of playback buffer, not 458752 (measured on the device)
        limit = int(eval(re.search(r'#define PLAYBACK_BUFFER_BYTES_MAX \(([^)]+)\)', s).group(1)))
        self.assertLess(limit, 458752)
        self.assertEqual(limit % 4096, 0)
        self.assertIn('BUFFER_BYTES_MIN, PLAYBACK_BUFFER_BYTES_MAX);', s)
        # the string build.sh checks for: the script's last edit
        m = re.search(r"grep -q '([^']+)' sound/soc/qcom/qdsp6/q6apm-dai\.c", read('build.sh'))
        self.assertIsNotNone(m)
        self.assertIn(m.group(1), s)
        script = read('patch', 'apply-audio-khaje.py')
        self.assertIn(m.group(1), script[script.rindex('\nedit('):])
        # capture keeps the driver's limit (512 KiB maps)
        self.assertIn('#define BUFFER_BYTES_MAX (PLAYBACK_MAX_NUM_PERIODS * PLAYBACK_MAX_PERIOD_SIZE)', s)

    def test_wcd9370_class_h_port_switch(self):
        self.assertEqual(self.run_patch().returncode, 0)
        s = self.src('sound/soc/codecs/wcd937x.c')
        # as wcd938x's: the class-H channel's port through the same port handlers as LO
        self.assertIn('SOC_SINGLE_EXT("CLSH Switch", WCD937X_CLSH, 0, 1, 0,\n'
                      '\t\t       wcd937x_get_swr_port, wcd937x_set_swr_port),', s)
        self.assertEqual(s.count('"CLSH Switch"'), 1)

    def test_wcd9370_rx_class_h_port_is_full(self):
        self.assertEqual(self.run_patch().returncode, 0)
        s = self.src('sound/soc/codecs/wcd937x-sdw.c')
        rx = block(s, s.index('wcd937x_rx_dpn_prop[WCD937X_MAX_SWR_PORTS] = {'))
        ports = re.findall(r'\.num = (\d), \.type = (SDW_DPN_\w+)', rx)
        self.assertEqual(ports, [('1', 'SDW_DPN_SIMPLE'), ('2', 'SDW_DPN_FULL'), ('3', 'SDW_DPN_SIMPLE'),
                                 ('4', 'SDW_DPN_SIMPLE'), ('5', 'SDW_DPN_SIMPLE')])
        # only the RX half uses it; the TX half keeps the shared all-simple table
        self.assertIn('pdev->prop.sink_dpn_prop = wcd937x_rx_dpn_prop;', s)
        self.assertIn('pdev->prop.src_dpn_prop = wcd937x_dpn_prop;', s)
        # the hstart/hstop the bus writes come from the RX master's port 2
        dts = read('lts', 'sm6225-toss-front2.dts')
        swr1 = block(dts, dts.index('swr1: soundwire'))
        self.assertIn('qcom,ports-hstart =\t\t/bits/ 8 <0xff 0x03 ', swr1)
        self.assertIn('qcom,ports-hstop =\t\t/bits/ 8 <0xff 0x06 ', swr1)

    def test_aux_delay_z_bit_set(self):
        self.assertEqual(self.run_patch().returncode, 0)
        s = self.src('sound/soc/codecs/lpass-rx-macro.c')
        aux = s[s.index('case INTERP_AUX:'):]
        self.assertIn('CDC_RX_RX2_DLY_Z_EN_MASK, CDC_RX_RX2_DLY_Z_EN_MASK);', aux)
        self.assertNotIn('CDC_RX_RX2_DLY_Z_EN_MASK, 1);', aux)

    def test_soundwire_stock_ssp_period_retries_and_interrupts(self):
        self.assertEqual(self.run_patch().returncode, 0)
        s = self.src('drivers/soundwire/qcom.c')
        self.assertIn('#define SWRM_MCP_FRAME_CTRL_BANK_SSP_PERIOD_BMSK\t\tGENMASK(23, 16)', s)
        self.assertIn('#define SWRM_SSP_RATE\t\t\t\t\t\t4000', s)
        # the stock formula: 5 at 50 rows x 16 columns and a 9.6 MHz clock
        self.assertIn('return 2 * DEFAULT_CLK_FREQ / (sdw_rows[ctrl->rows_index] * sdw_cols[ctrl->cols_index] *\n'
                      '\t\t\t\t       SWRM_SSP_RATE) - 1;', s)
        clk = int(re.search(r'#define DEFAULT_CLK_FREQ\s+(\d+)', s).group(1))
        v16 = block(s, s.index('swrm_v1_6_data = {'))
        rows = int(re.search(r'\.default_rows = (\d+)', v16).group(1))
        cols = int(re.search(r'\.default_cols = (\d+)', v16).group(1))
        self.assertEqual(2 * clk // (rows * cols * 4000) - 1, 5)
        init = block(s, s.index('static int qcom_swrm_init('))
        self.assertIn('FIELD_PREP(SWRM_MCP_FRAME_CTRL_BANK_SSP_PERIOD_BMSK, qcom_swrm_ssp_period(ctrl))', init)
        pre = block(s, s.index('static int qcom_swrm_pre_bank_switch('))
        self.assertIn('u32p_replace_bits(&val, qcom_swrm_ssp_period(ctrl), SWRM_MCP_FRAME_CTRL_BANK_SSP_PERIOD_BMSK);', pre)
        self.assertRegex(s, r'#define SWRM_RD_WR_CMD_RETRIES\t+0x3\n')
        self.assertNotRegex(s, r'SWRM_RD_WR_CMD_RETRIES\t+0x7')
        # CPU interrupt enable is the stock mask; the INTERRUPT_MASK register stays 0
        self.assertIn('#define SWRM_STOCK_INTR_MASK\t(SWRM_INTERRUPT_STATUS_RMSK & \\\n'
                      '\t\t\t\t ~(SWRM_INTERRUPT_STATUS_NEW_SLAVE_ATTACHED | \\\n'
                      '\t\t\t\t   SWRM_INTERRUPT_STATUS_READ_EN_RD_VALID_MISMATCH))', s)
        self.assertIn('ctrl->intr_mask = SWRM_STOCK_INTR_MASK;', init)
        self.assertIn('ctrl->reg_layout[SWRM_REG_INTERRUPT_MASK_ADDR], 0);', init)
        self.assertNotIn('SWRM_INTERRUPT_STATUS_RMSK);\n\n\t/* Configure number', init)
        self.assertIn('[SWRM_REG_INTERRUPT_CPU_EN],\n\t\t\t\tctrl->intr_mask);', init)

    def test_aux_hpf_on_from_probe(self):
        self.assertEqual(self.run_patch().returncode, 0)
        s = self.src('sound/soc/codecs/lpass-rx-macro.c')
        self.assertIn('\trx->dev = dev;\n\trx->is_aux_hpf_on = 1;\n\n\t/* set MCLK and NPL rates */', s)
        # the AUX power-up path itself is unchanged apart from the delay-Z bit: "AUX_HPF Switch" 0 still clears it
        self.assertNotIn('CDC_RX_RXn_RX_PATH_CFG1(rx, 2), BIT(2), BIT(2)', s)

    def test_wcd9370_pdm_watchdog_efuse_and_hph_mode_names(self):
        self.assertEqual(self.run_patch().returncode, 0)
        s = self.src('sound/soc/codecs/wcd937x.c')
        self.assertIn('val = WCD937X_DIGITAL_PDM_WD_CTL2_EN |\n\t\t      WCD937X_DIGITAL_PDM_WD_CTL2_HOLD_OFF;', s)
        self.assertNotIn('PDM_WD_CTL2_TIMEOUT_SEL', s)
        # the bandgap trim is gone from both eFuse branches; the HD2 and RDAC gain writes stay
        efuse = s[s.index('if (val == 0x01) {'):]
        efuse = efuse[:efuse.index('\n\t}\n') + 3]
        one, two = efuse.split('} else if (val == 0x02) {')
        self.assertNotIn('BIAS_VBG_FINE_ADJ', one)
        self.assertNotIn('regmap_update_bits', one)
        self.assertNotIn('WCD937X_BIAS_VBG_FINE_ADJ', two)
        self.assertEqual(two.count('WCD937X_HPH_NEW_INT_RDAC_HD2_CTL_'), 2)
        self.assertIn('WCD937X_HPH_NEW_INT_RDAC_GAIN_CTL', two)
        # the names follow enum wcd_clsh_mode: index 5 is CLS_H_ULP
        names = re.findall(r'"(CLS_\w+)"', block(s, s.index('rx_hph_mode_mux_text[] =')))
        self.assertEqual(names, ['CLS_H_NORMAL', 'CLS_H_HIFI', 'CLS_H_LP', 'CLS_AB', 'CLS_H_LOHIFI',
                                 'CLS_H_ULP', 'CLS_AB_HIFI', 'CLS_AB_LP'])
        self.assertEqual(names.index('CLS_H_ULP'), 5)
        self.assertNotIn('CLS_H_INVALID', s)

    def test_aw8738_stock_pulse_train(self):
        self.assertEqual(self.run_patch().returncode, 0)
        s = self.src('sound/soc/codecs/aw8738.c')
        self.assertEqual(s.count('udelay(5);'), 2)
        self.assertNotIn('udelay(2)', s)
        self.assertNotIn('msleep(40)', s)

    def test_second_run_changes_nothing(self):
        self.run_patch()
        once = self.all_sources()
        self.assertEqual(self.run_patch().returncode, 0)
        self.assertEqual(self.all_sources(), once)

    def test_refuses_unknown_source(self):
        for path in SOURCES:
            with self.subTest(path=path):
                shutil.rmtree(self.tree)
                self.setUp()
                with open(os.path.join(self.tree, path), 'w') as f:
                    f.write('/* not the 6.18 source */\n')
                r = self.run_patch()
                self.assertNotEqual(r.returncode, 0)
                self.assertIn('not the source this patch is for', r.stderr)

    def test_fetch_kernel_applies_it(self):
        self.assertIn('python3 $T/patch/apply-audio-khaje.py /src/linux-$KVER\n', read('lts', 'fetch-kernel.sh'))


class BoardAudio(unittest.TestCase):
    """The board DTS against the stock audio nodes (the stock live_fdt.dts, STOCK_FDT)."""

    def setUp(self):
        self.dts = read('lts', 'sm6225-toss-front2.dts')
        self.adsp = block(self.dts, self.dts.index('&remoteproc_adsp {'))
        self.lpi = block(self.dts, self.dts.index('&lpass_tlmm {'))
        self.sound = block(self.dts, self.dts.index('\tsound {'))
        self.wcd = block(self.dts, self.dts.index('wcd9370: audio-codec {'))

    def node(self, label):
        return block(self.dts, self.dts.index(label + ': '))

    def test_adsp_runs_audioreach_on_the_device_firmware(self):
        self.assertIn('compatible = "qcom,khaje-adsp-pas";', self.adsp)
        self.assertIn('status = "okay";', self.adsp)
        fw = re.search(r'firmware-name = "([^"]+)";', self.adsp).group(1)
        self.assertEqual(fw, 'qcom/sm6225/toss-front2/adsp.mdt')
        self.assertRegex(read('rootfs', 'scripts', 'check-image.sh'), r'for f in [^;]*\badsp\.mdt adsp\.b00\b[^;]*; do')
        self.assertIn('/delete-node/ apr;', self.adsp)
        gpr = block(self.adsp, self.adsp.index('gpr {'))
        self.assertIn('qcom,glink-channels = "adsp_apps";', gpr)
        for service, iid in (('q6apm', 'GPR_APM_MODULE_IID'), ('q6prm', 'GPR_PRM_MODULE_IID')):
            node = block(gpr, gpr.index(f'{service}: service@'))
            self.assertIn(f'compatible = "qcom,{service}";', node)
            self.assertIn(f'reg = <{iid}>;', node)
            # the audio PD of the PD mapper's sm6115 table
            self.assertIn('qcom,protection-domain = "avs/audio", "msm/adsp/audio_pd";', node)
        self.assertIn('&adsp_audio_pd,', read('tests', 'fixtures', 'qcom_pd_mapper-6.18-excerpt.c'))
        self.assertIn('iommus = <&apps_smmu 0x1c1 0x0>;', gpr)
        self.assertIn('#include <dt-bindings/soc/qcom,gpr.h>\n', self.dts)

    def test_lpass_pins_on_with_the_stock_swr_states(self):
        self.assertNotIn('status = "disabled";', self.lpi)
        # stock votes only the codec (DCODEC) hardware resource; the khaje DSP refuses the macro vote
        self.assertIn('clock-names = "audio";', self.lpi)
        self.assertNotIn('LPASS_HW_MACRO_VOTE', self.dts)
        for state, clk, data in (('tx-swr-active-state', 'gpio0', '"gpio1", "gpio2"'),
                                 ('rx-swr-active-state', 'gpio3', '"gpio4", "gpio5"')):
            st = block(self.lpi, self.lpi.index(state))
            clk_pins = block(st, st.index('clk-pins'))
            data_pins = block(st, st.index('data-pins'))
            self.assertIn(f'pins = "{clk}";', clk_pins)
            self.assertIn(f'pins = {data};', data_pins)
            for p, bias in ((clk_pins, 'bias-disable;'), (data_pins, 'bias-bus-hold;')):
                self.assertIn('drive-strength = <10>;', p)
                self.assertIn('slew-rate = <3>;', p)
                self.assertIn(bias, p)

    def test_macros_and_soundwire_at_the_stock_addresses(self):
        for label, compat, addr in (('rxmacro', 'qcom,sm6115-lpass-rx-macro', '0x0a600000'),
                                    ('txmacro', 'qcom,sm6115-lpass-tx-macro', '0x0a620000'),
                                    ('vamacro', 'qcom,sm6115-lpass-va-macro', '0x0a730000'),
                                    ('swr1', 'qcom,soundwire-v1.6.0', '0x0a610000'),
                                    ('swr0', 'qcom,soundwire-v1.6.0', '0x0a740000')):
            with self.subTest(node=label):
                n = self.node(label)
                self.assertIn(f'compatible = "{compat}";', n)
                self.assertIn(f'reg = <0x0 {addr} ', n)
        self.assertIn('interrupts = <GIC_SPI 297 IRQ_TYPE_LEVEL_HIGH>;', self.node('swr1'))
        self.assertIn('interrupts = <GIC_SPI 296 IRQ_TYPE_LEVEL_HIGH>,\n\t\t\t     <GIC_SPI 79 IRQ_TYPE_LEVEL_HIGH>;',
                      self.node('swr0'))
        # clock-gating control: stock qcom,swrm-hctl-reg 0xa6a9098 (RX) and 0xa7ec100 (TX), bit 1
        self.assertIn('resets = <&lpass_audiocc LPASS_AUDIO_SWR_RX_CGCR>;\n\t\treset-names = "swr_audio_cgcr";',
                      self.node('swr1'))
        self.assertIn('resets = <&lpasscc LPASS_SWR_TX_CONFIG_CGCR>;\n\t\treset-names = "swr_audio_cgcr";',
                      self.node('swr0'))
        self.assertIn('compatible = "qcom,sm6115-lpassaudiocc";\n\t\treg = <0x0 0x0a6a9000 0x0 0x1000>;',
                      self.node('lpass_audiocc'))
        self.assertIn('compatible = "qcom,sm6115-lpasscc";\n\t\treg = <0x0 0x0a7e0000 0x0 0x12000>;',
                      self.node('lpasscc'))
        # no power domains: their deferred-probe timeout would give up before the ADSP starts
        for label in ('rxmacro', 'txmacro', 'vamacro', 'swr0', 'swr1'):
            self.assertNotIn('power-domains', self.node(label), label)

    def test_wcd9370_ports_as_stock(self):
        rx, tx = self.node('wcd937x_rx'), self.node('wcd937x_tx')
        self.assertIn('reg = <0 4>;', rx)
        self.assertIn('qcom,rx-port-mapping = <1 2 3 4 5>;', rx)
        self.assertIn('reg = <0 3>;', tx)
        self.assertIn('qcom,tx-port-mapping = <1 2 3 3>;', tx)
        # ADC1 -> master port 1 channel 1 (SWR_MIC0), ADC2 -> port 2 channel 1 (SWR_MIC4)
        self.assertIn('qcom,tx-channel-mapping = /bits/ 8 <1 1 2 ', tx)
        self.assertIn('"TX SWR_INPUT0", "ADC1_OUTPUT",', self.sound)
        self.assertIn('"TX SWR_INPUT4", "ADC2_OUTPUT";', self.sound)

    def test_rx_port_parameters_as_stock(self):
        # the stock machine driver's rx_frame_params_default (bengal machine_dlkm.ko), ports HPH, CLSH,
        # COMP, LO: sample interval, offsets, hstart/hstop, word length, block packing, lane
        stock = ((0x03, 0x00, 0x00, 0xff, 0xff, 0x01, 0xff, 0x01),
                 (0x1f, 0x00, 0x00, 0x03, 0x06, 0x07, 0x00, 0x00),
                 (0x1f, 0x0b, 0x0b, 0xff, 0xff, 0x04, 0x01, 0x00),
                 (0x07, 0x01, 0x00, 0xff, 0xff, 0xff, 0xff, 0x00))
        swr = self.node('swr1')
        props = ('sinterval-low', 'offset1', 'offset2', 'hstart', 'hstop', 'word-length', 'block-pack-mode',
                 'lane-control')
        got = {}
        for prop in props:
            m = re.search(r'qcom,ports-%s =\s*/bits/ 8 <([^>]*)>;' % prop, swr)
            self.assertIsNotNone(m, prop)
            got[prop] = [int(v, 16) for v in m.group(1).split()]
            self.assertEqual(len(got[prop]), 5, prop)
        for port, want in enumerate(stock):
            with self.subTest(port=port + 1):
                self.assertEqual(tuple(got[prop][port] for prop in props), want)

    def test_codec_reset_and_supplies(self):
        self.assertIn('reset-gpios = <&tlmm 92 GPIO_ACTIVE_LOW>;', self.wcd)
        self.assertIn('vdd-buck-supply = <&pm6125_l14>;', self.wcd)
        self.assertIn('vdd-rxtx-supply = <&pm6125_l9>;', self.wcd)
        self.assertIn('vdd-px-supply = <&pm6125_l9>;', self.wcd)
        regs = self.dts[self.dts.index('&rpm_requests {'):]
        for ldo in ('l9', 'l14'):
            r = block(regs, regs.index(f'pm6125_{ldo}: {ldo} {{'))
            self.assertIn('regulator-min-microvolt = <1800000>;', r)
            self.assertIn('regulator-max-microvolt = <1800000>;', r)
        for n in (1, 2, 3):
            self.assertIn(f'qcom,micbias{n}-microvolt = <1800000>;', self.wcd)

    def test_speaker_amplifier_on_gpio107_in_the_stock_mode(self):
        amp = self.node('speaker_amp')
        self.assertIn('compatible = "awinic,aw8738";', amp)
        self.assertIn('mode-gpios = <&tlmm 107 GPIO_ACTIVE_HIGH>;', amp)
        # stock Ext_Spk_Switch: four rising edges on gpio107 select the amplifier's mode
        self.assertIn('awinic,mode = <4>;', amp)
        self.assertIn('aux-devs = <&speaker_amp>;', self.sound)
        self.assertIn('"Speaker Amp IN", "AUX",', self.sound)
        # the pad as the stock idle state leaves it: out low, 2 mA, pull-down
        pin = block(read('lts', 'sm6225-toss-front2.dts'), read('lts', 'sm6225-toss-front2.dts').index('spkr_amp_en_default:'))
        self.assertIn('pins = "gpio107";', pin)
        self.assertIn('drive-strength = <2>;', pin)
        self.assertIn('bias-pull-down;', pin)
        self.assertNotIn('bias-disable', pin)

    def test_codec_supplies_carry_the_stock_system_load(self):
        dts = read('lts', 'sm6225-toss-front2.dts')
        l14 = block(dts, dts.index('pm6125_l14: l14'))
        self.assertIn('regulator-allow-set-load;', l14)
        self.assertIn('regulator-system-load = <712000>;', l14)
        l9 = block(dts, dts.index('pm6125_l9: l9'))
        self.assertIn('regulator-system-load = <30000>;', l9)

    def test_dmic_rate_and_mbhc_thresholds(self):
        va = self.node('vamacro')
        self.assertIn('qcom,dmic-sample-rate = <600000>;', va)  # stock qcom,va-dmic-sample-rate 0x927c0
        self.assertIn('qcom,mbhc-buttons-vthreshold-microvolt = <75000 150000 237000 500000', self.wcd)

    def test_sound_card_names_match_the_topology_and_ucm(self):
        self.assertIn('compatible = "qcom,khaje-sndcard";', self.sound)
        model = re.search(r'model = "([^"]+)";', self.sound).group(1)
        # q6apm: qcom/<driver name>/<model>-tplg.bin; the driver name is the patch's "khaje"
        self.assertEqual(config('TOPOLOGY_FIRMWARE'), [f'qcom/khaje/{model}-tplg.bin'])
        self.assertTrue(os.path.exists(os.path.join(ROOT, 'rootfs', 'topology', f'{model}.m4')))
        self.assertTrue(os.path.exists(os.path.join(ROOT, 'rootfs/overlay/usr/share/alsa/ucm2/conf.d/khaje/khaje.conf')))
        self.assertIn('sound-dai = <&q6apmbedai RX_CODEC_DMA_RX_0>;', self.sound)
        self.assertIn('sound-dai = <&q6apmbedai TX_CODEC_DMA_TX_3>;', self.sound)

    def test_stock_nodes_match(self):
        if not os.path.exists(STOCK):
            self.skipTest(f'{STOCK} missing')
        with open(STOCK) as f:
            s = f.read()
        adsp = block(s, s.index('adsp_pas: remoteproc-adsp@ab00000 {'))
        self.assertIn('compatible = "qcom,khaje-adsp-pas";', adsp)
        self.assertIn('qcom,glink-channels = "adsp_apps";', block(adsp, adsp.index('audio_gpr: qcom,gpr {')))
        self.assertIn('iommus = <0x7e 0x1c1 0x00>;', block(s, s.index('msm_audio_ion: qcom,msm-audio-ion {')))
        rx = block(s, s.index('swr1: rx_swr_master {'))
        self.assertIn('interrupts = <0x00 0x129 0x04>;', rx)                 # SPI 297
        self.assertIn('swrm-io-base = <0xa610000 0x00>;', rx)
        self.assertIn('qcom,swr-master-version = <0x1060000>;', rx)
        self.assertIn('reg = <0x0a 0x1170224>;', rx)                         # WCD9370 RX, unique id 4
        tx = block(s, s.index('swr0: va_swr_master {'))
        self.assertIn('interrupts = <0x00 0x128 0x04 0x00 0x4f 0x04>;', tx)  # SPI 296, wake SPI 79
        self.assertIn('swrm-io-base = <0xa740000 0x00>;', tx)
        self.assertIn('qcom,swr-master-version = <0x1060000>;', tx)
        self.assertIn('reg = <0x0a 0x1170223>;', tx)                         # WCD9370 TX, unique id 3
        wcd = block(s, s.index('wcd937x-codec {'))
        for n in (1, 2, 3):
            self.assertIn(f'qcom,cdc-micbias{n}-mv = <0x708>;', wcd)         # 1800 mV
        # stock TX channel map: ADC1 (0x1e) -> master 0x2e (port 1 ch 1), ADC2 (0x1f) -> 0x32 (port 2 ch 1)
        self.assertIn('qcom,tx_swr_ch_map = <0x00 0x1e 0x01 0x493e00 0x2e 0x01 0x1f 0x01 0x493e00 0x32 ', wcd)
        reset = block(s, s.index('wcd937x_reset_active: wcd937x_reset_active {'))
        self.assertIn('pins = "gpio92";', reset)
        self.assertIn('output-high;', reset)                                 # active-low reset released
        card = block(s, s.index('bengal_snd: sound {'))
        self.assertIn('qcom,msm-spk-ext-pa = <0x82 0x6b 0x00>;', card)       # tlmm 107, active high
        self.assertIn('qcom,wsa-max-devs = <0x00>;', card)
        self.assertIn('"IN3_AUX", "AUX_OUT"', card)
        for name, bias in (('tx_swr_clk_active', 'bias-disable;'), ('tx_swr_data1_active', 'bias-bus-hold;'),
                           ('tx_swr_data2_active', 'bias-bus-hold;'), ('rx_swr_clk_active', 'bias-disable;'),
                           ('rx_swr_data_active', 'bias-bus-hold;'), ('rx_swr_data1_active', 'bias-bus-hold;')):
            with self.subTest(state=name):
                st = block(s, s.index(name + ': '))
                self.assertIn('drive-strength = <0x0a>;', st)
                self.assertIn('slew-rate = <0x03>;', st)
                self.assertIn(bias, st)

    def test_kconfig(self):
        req = dict(re.findall(r'^(CONFIG_\w+)=(\w+)', read('lts', 'kconfig-required.txt'), re.M))
        for opt in ('SND_SOC_SC8280XP', 'QCOM_APR', 'SND_SOC_QDSP6_APM', 'SND_SOC_QDSP6_PRM', 'SND_SOC_TOPOLOGY',
                    'PINCTRL_SM6115_LPASS_LPI', 'SOUNDWIRE_QCOM', 'SND_SOC_LPASS_RX_MACRO',
                    'SND_SOC_LPASS_TX_MACRO', 'SND_SOC_LPASS_VA_MACRO', 'SND_SOC_WCD937X_SDW',
                    'SND_SOC_AW8738', 'QCOM_Q6V5_PAS', 'QCOM_PD_MAPPER', 'SM_LPASSCC_6115', 'SND_USB_AUDIO'):
            self.assertEqual(req.get('CONFIG_' + opt), 'y', opt)
        self.assertEqual(req.get('CONFIG_SND_SOC_SM8250'), 'n')


class RootfsAudio(unittest.TestCase):
    UCM = os.path.join('rootfs', 'overlay', 'usr', 'share', 'alsa', 'ucm2')

    def test_sound_servers(self):
        packages = config('PACKAGES')
        for p in ('alsa-utils', 'alsa-ucm-conf'):
            self.assertIn(p, packages)
        for p in packages:
            self.assertNotRegex(p, r'^(pipewire|pulseaudio|wireplumber)')

    def test_topology_macros_pinned(self):
        commit, url, sha = config('AUDIOREACH_TOPOLOGY_COMMIT', 'AUDIOREACH_TOPOLOGY_URL', 'AUDIOREACH_TOPOLOGY_SHA256')
        self.assertRegex(commit, r'^[0-9a-f]{40}$')
        self.assertEqual(url, f'https://codeload.github.com/linux-msm/audioreach-topology/tar.gz/{commit}')
        self.assertRegex(sha, r'^[0-9a-f]{64}$')
        mk = read('rootfs', 'scripts', 'mkimage.sh')
        self.assertIn('sha256sum -c --quiet || die "audioreach-topology sha256 mismatch"', mk)
        self.assertIn('install -D -m 0644 "$STAGE/tplg.bin" "$TREE/usr/lib/firmware/$TOPOLOGY_FIRMWARE"', mk)
        self.assertRegex(read('rootfs', 'docker', 'Dockerfile'), r'\bm4 alsa-utils\b')

    def test_topology_streams_and_backends(self):
        m4 = read('rootfs', 'topology', 'Toss-Front2.m4')
        self.assertRegex(m4, r'STREAM_SG_PCM_ADD\(audioreach/subgraph-stream-vol-playback\.m4, FRONTEND_DAI_MULTIMEDIA1,')
        self.assertRegex(m4, r'STREAM_SG_PCM_ADD\(audioreach/subgraph-stream-capture\.m4, FRONTEND_DAI_MULTIMEDIA2,')
        self.assertIn("`RX_CODEC_DMA_RX_0', RX_CODEC_DMA_RX_0,", m4)
        self.assertIn("`TX_CODEC_DMA_TX_3', TX_CODEC_DMA_TX_3,", m4)
        self.assertIn('LPAIF_INTF_TYPE_RXTX, CODEC_INTF_IDX_RX0,', m4)
        self.assertIn('LPAIF_INTF_TYPE_RXTX, CODEC_INTF_IDX_TX3,', m4)

    def test_ucm_boot_routing_matches_the_topology(self):
        conf = read(self.UCM, 'conf.d', 'khaje', 'khaje.conf')
        fixed = conf[conf.index('FixedBootSequence ['):]
        fixed = fixed[:fixed.index(']')]
        # the mixers the topology's routes create
        self.assertIn("cset \"name='RX_CODEC_DMA_RX_0 Audio Mixer MultiMedia1' 1\"", fixed)
        self.assertIn("cset \"name='MultiMedia2 Mixer TX_CODEC_DMA_TX_3' 1\"", fixed)
        # last: alsactl stops at a control that an older topology does not have
        self.assertTrue(fixed.rstrip().endswith("cset \"name='MultiMedia3 Mixer SLIMBUS_7_TX' 1\""))
        # the speaker path reaches the WCD9370's AUX output, the microphone path starts at ADC1 (SWR_MIC0)
        # the class-H port goes with the LO port, as stock streams it
        for c in ("'RX INT2_1 MIX1 INP0' RX0", "'AUX_RDAC Switch' 1", "'LO Switch' 1", "'CLSH Switch' 1",
                  "'ADC1_MIXER Switch' 1", "'TX SMIC MUX0' SWR_MIC0", "'TX_AIF1_CAP Mixer DEC0' 1"):
            self.assertIn(f'cset "name={c}"', fixed)
        # the HPH mode the stock card runs, named by its enum position; after the class-H port
        self.assertIn("cset \"name='RX HPH Mode' CLS_H_ULP\"", fixed)
        self.assertGreater(fixed.index("'RX HPH Mode'"), fixed.index("'CLSH Switch'"))
        self.assertIn('File "/Qualcomm/khaje/HiFi.conf"', conf)
        hifi = read(self.UCM, 'Qualcomm', 'khaje', 'HiFi.conf')
        self.assertIn('PlaybackPCM "hw:${CardId},0"', hifi)        # MultiMedia1
        self.assertIn('CapturePCM "hw:${CardId},1"', hifi)         # MultiMedia2

    def test_speaker_starts_at_a_moderate_level(self):
        conf = read(self.UCM, 'conf.d', 'khaje', 'khaje.conf')
        gain = int(re.search(r"cset \"name='RX_RX2 Digital Volume' (\d+)\"", conf).group(1))
        # 84 = 0 dB, 1 dB steps; a tone 18 dB below full scale after this gain is very loud, so a
        # full-scale file stays at least 12 dB under it
        self.assertLessEqual(gain - 84, -30)
        self.assertIn(f"RX_RX2 Digital Volume' {gain}\\\"", read('rootfs', 'scripts', 'check-image.sh'))
        # a level of the first boot only: a stored state keeps what the user set
        boot = conf[re.search(r'(?m)^BootSequence \[', conf).start():]
        self.assertIn("'RX_RX2 Digital Volume'", boot[:boot.index(']')])

    def test_adsp_unit(self):
        u = read('rootfs', 'overlay', 'etc', 'systemd', 'system', 'tf2-adsp.service')
        self.assertIn('ExecStart=/usr/local/sbin/tf2-adsp\n', u)
        self.assertIn('ConditionPathExists=/sys/firmware/devicetree/base/soc@0/remoteproc@a400000/glink-edge/gpr\n', u)
        self.assertRegex(u, r'(?m)^After=.*\blocal-fs\.target\b')
        self.assertIn('tf2-adsp.service', read('rootfs', 'scripts', 'customize.sh'))
        script = os.path.join(ROOT, 'rootfs', 'overlay', 'usr', 'local', 'sbin', 'tf2-adsp')
        self.assertTrue(os.access(script, os.X_OK))
        self.assertIn('[ "$(cat "$d/name")" = adsp ]', read('rootfs', 'overlay', 'usr', 'local', 'sbin', 'tf2-adsp'))


if __name__ == '__main__':
    unittest.main()
