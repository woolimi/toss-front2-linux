# SPDX-License-Identifier: GPL-2.0-only
"""Audio on khaje: the RX macro's SM6115 compatible, the ADSP started from userspace, a sound card entry.

  python3 apply-audio-khaje.py <tree>     tree: the kernel source (lts/fetch-kernel.sh passes it)

lpass-rx-macro.c: "qcom,sm6115-lpass-rx-macro" with an NPL clock, as mainline has it after 6.18. Khaje's
RX macro (stock rx-macro@a600000) has its core and NPL clocks (stock rx_core_clk, rx_npl_clk); the
register layout follows the codec version the VA macro reads from the hardware.

qcom_q6v5_pas.c: "qcom,khaje-adsp-pas" (the stock compatible) is SM6115's ADSP without the automatic
start. The ADSP firmware is the device's own signed image on the root filesystem; started from the
driver's probe, during boot, it is not there yet and the start fails. tf2-adsp.service in the rootfs
starts the ADSP once the root filesystem is mounted, as the stock adsp-loader starts it from Android's
init.

sc8280xp.c: "qcom,khaje-sndcard" for the AudioReach machine driver, with "khaje" as the driver name:
q6apm loads the topology qcom/khaje/<card model>-tplg.bin, and ALSA's UCM finds the card under it.

soundwire/qcom.c: the controller probe brings its peripherals' status into the bus core once the
enumeration is done. The attach of a peripheral that enumerates during the probe raises no further
interrupt the handler acts on (it skips a status equal to the one it read while assigning the device
number), so the bus core kept the WCD9370 halves unattached until the controller's first runtime
resume, three seconds later, and the codec probe, which waits five seconds for the TX half, timed out
when that resume came late or never (a controller kept active).

q6apm-dai.c: playback buffers up to 384 KiB. The khaje DSP refuses to map a playback buffer of 448 KiB or
more (APM_CMD_SHARED_MEM_MAP_REGIONS returns an error, and the stream fails to prepare with -ENOMEM),
which the driver's 512 KiB limit allows: speaker-test asks for the largest buffer. Capture buffers map
at 512 KiB.

wcd937x.c: a "CLSH Switch" for the WCD9370's class-H port (RX port 2), as wcd938x and wcd939x have it.
wcd937x-sdw.c: the RX half's class-H port is a full data port, so the bus programs its DPn_HCtrl.
lpass-rx-macro.c: the AUX interpolator's delay-Z bit is set (the update used the value 1 under the bit-3 mask),
and its high-pass filter is on from probe (stock "AUX_HPF Enable").
soundwire/qcom.c (also): the stock master's SSP period in the frame control, 3 command retries, and its
interrupt enables. wcd937x.c (also): the stock AUX PDM watchdog setting and bandgap trim, and "RX HPH
Mode" names in enum wcd_clsh_mode order (index 0 still selects CLS_AB, as upstream). aw8738.c: the stock pulse train (5 us, no settle delay).
wcd-clsh-v2.c: on the v3 codecs POST_PA turns the class-H state off (it returned early because the
codec passes the state it holds), so buck and flyback go off after a stream. soundwire/qcom.c (also): no
master word length write for a port without a DT word length (stock); before, every stream wrote
0xffffffff to port 0's. wcd937x-sdw.c (also): the LO port's word length is read-only, as stock leaves it.

Running it again changes nothing.
"""
from tf2patch import edit, tree

T = tree('apply-audio-khaje.py')

edit(T + 'sound/soc/codecs/lpass-rx-macro.c', '''	}, {
		.compatible = "qcom,sm8250-lpass-rx-macro",
''', '''	}, {
		.compatible = "qcom,sm6115-lpass-rx-macro",
		.data = (void *)LPASS_MACRO_FLAG_HAS_NPL_CLOCK,
	}, {
		.compatible = "qcom,sm8250-lpass-rx-macro",
''', '"qcom,sm6115-lpass-rx-macro"')

PAS = T + 'drivers/remoteproc/qcom_q6v5_pas.c'
ADSP = '''static const struct qcom_pas_data adsp_resource_init = {
	.crash_reason_smem = 423,
	.firmware_name = "adsp.mdt",
	.pas_id = 1,
	.auto_boot = true,
	.ssr_name = "lpass",
	.sysmon_name = "adsp",
	.ssctl_id = 0x14,
};
'''
edit(PAS, ADSP, ADSP + '''
/* khaje: started from userspace once the firmware is reachable (stock adsp-loader) */
static const struct qcom_pas_data khaje_adsp_resource = {
	.crash_reason_smem = 423,
	.firmware_name = "adsp.mdt",
	.pas_id = 1,
	.auto_boot = false,
	.ssr_name = "lpass",
	.sysmon_name = "adsp",
	.ssctl_id = 0x14,
};
''', 'khaje_adsp_resource')
edit(PAS, '''	{ .compatible = "qcom,sm6115-adsp-pas", .data = &adsp_resource_init},
''', '''	{ .compatible = "qcom,khaje-adsp-pas", .data = &khaje_adsp_resource},
	{ .compatible = "qcom,sm6115-adsp-pas", .data = &adsp_resource_init},
''', '"qcom,khaje-adsp-pas"')

edit(T + 'sound/soc/qcom/sc8280xp.c', '''	{.compatible = "qcom,qcm6490-idp-sndcard", "qcm6490"},
''', '''	{.compatible = "qcom,khaje-sndcard", "khaje"},
	{.compatible = "qcom,qcm6490-idp-sndcard", "qcm6490"},
''', '"qcom,khaje-sndcard"')
edit(T + 'drivers/soundwire/qcom.c', '''	qcom_swrm_init(ctrl);
	wait_for_completion_timeout(&ctrl->enumeration,
				    msecs_to_jiffies(TIMEOUT_MS));
''', '''	qcom_swrm_init(ctrl);
	wait_for_completion_timeout(&ctrl->enumeration,
				    msecs_to_jiffies(TIMEOUT_MS));
	qcom_swrm_sync_status(ctrl);
''', 'qcom_swrm_sync_status(ctrl);')
edit(T + 'drivers/soundwire/qcom.c', '''static irqreturn_t qcom_swrm_irq_handler(int irq, void *dev_id)
{
''', '''/*
 * After the enumeration in probe: give the bus core the peripherals' status once they report at their
 * assigned device numbers, with the interrupt handler held off.
 */
static void qcom_swrm_sync_status(struct qcom_swrm_ctrl *ctrl)
{
	u32 val;
	int i;

	for (i = 0; i < 50; i++) {
		ctrl->reg_read(ctrl, SWRM_MCP_SLV_STATUS, &val);
		if (val >> SWRM_MCP_SLV_STATUS_SZ)
			break;
		usleep_range(1000, 1100);
	}
	if (!(val >> SWRM_MCP_SLV_STATUS_SZ))
		dev_warn(ctrl->dev, "no peripheral at an assigned device number after enumeration (status %#x)\\n", val);

	disable_irq(ctrl->irq);
	qcom_swrm_get_device_status(ctrl);
	sdw_handle_slave_status(&ctrl->bus, ctrl->status);
	enable_irq(ctrl->irq);
}

static irqreturn_t qcom_swrm_irq_handler(int irq, void *dev_id)
{
''', 'static void qcom_swrm_sync_status(')
# wcd937x.c: a "CLSH Switch" for the class-H port (RX port 2), as wcd938x and wcd939x have it. The RX
# macro's class-H controller drives the WCD9370's class-H and flyback through that port; stock has it in
# the stream of every RX path (AUX included), and without it the AUX PA stays silent.
edit(T + 'sound/soc/codecs/wcd937x.c', '''	SOC_SINGLE_EXT("LO Switch", WCD937X_LO, 0, 1, 0,
		       wcd937x_get_swr_port, wcd937x_set_swr_port),
''', '''	SOC_SINGLE_EXT("LO Switch", WCD937X_LO, 0, 1, 0,
		       wcd937x_get_swr_port, wcd937x_set_swr_port),
	SOC_SINGLE_EXT("CLSH Switch", WCD937X_CLSH, 0, 1, 0,
		       wcd937x_get_swr_port, wcd937x_set_swr_port),
''', '"CLSH Switch", WCD937X_CLSH')

# lpass-rx-macro.c: the AUX interpolator's delay-Z bit (RX2_RX_PATH_CFG0 bit 3) is set as stock sets it;
# the update wrote 1 under the bit-3 mask, which leaves the bit clear.
edit(T + 'sound/soc/codecs/lpass-rx-macro.c', '''				CDC_RX_RX2_DLY_Z_EN_MASK, 1);
''', '''				CDC_RX_RX2_DLY_Z_EN_MASK, CDC_RX_RX2_DLY_Z_EN_MASK);
''', 'CDC_RX_RX2_DLY_Z_EN_MASK, CDC_RX_RX2_DLY_Z_EN_MASK);')

# wcd937x-sdw.c: the RX half's class-H port (DP2) is a full data port, so the bus programs its
# DPn_HCtrl (stock: 0x36, the master's qcom,ports-hstart/hstop 3 and 6). As a simple port its HCtrl
# keeps the reset value 0x0f and the WCD9370 reads the class-H word from the wrong columns. The TX half
# keeps the shared table (its ports have no hstart/hstop).
# The LO port's (DP4) word length is read-only (DPn_BlockCtrl1 reads 0, stock never writes it); the bus
# wrote 0xff there, bps - 1 of a port without a DT word length.
SDW = T + 'sound/soc/codecs/wcd937x-sdw.c'
edit(SDW, '''static struct sdw_dpn_prop wcd937x_dpn_prop[WCD937X_MAX_SWR_PORTS] = {
''', '''/* RX: the class-H port (DP2) as a full port, for its DPn_HCtrl (khaje stock: hstart 3, hstop 6) */
static struct sdw_dpn_prop wcd937x_rx_dpn_prop[WCD937X_MAX_SWR_PORTS] = {
	{ .num = 1, .type = SDW_DPN_SIMPLE, .min_ch = 1, .max_ch = 8, .simple_ch_prep_sm = true, },
	{ .num = 2, .type = SDW_DPN_FULL, .min_ch = 1, .max_ch = 4, .simple_ch_prep_sm = true, },
	{ .num = 3, .type = SDW_DPN_SIMPLE, .min_ch = 1, .max_ch = 4, .simple_ch_prep_sm = true, },
	{ .num = 4, .type = SDW_DPN_SIMPLE, .min_ch = 1, .max_ch = 4, .simple_ch_prep_sm = true,
	  .read_only_wordlength = true, },
	{ .num = 5, .type = SDW_DPN_SIMPLE, .min_ch = 1, .max_ch = 4, .simple_ch_prep_sm = true, },
};

static struct sdw_dpn_prop wcd937x_dpn_prop[WCD937X_MAX_SWR_PORTS] = {
''', 'static struct sdw_dpn_prop wcd937x_rx_dpn_prop[')
edit(SDW, '''		pdev->prop.sink_dpn_prop = wcd937x_dpn_prop;
''', '''		pdev->prop.sink_dpn_prop = wcd937x_rx_dpn_prop;
''', 'pdev->prop.sink_dpn_prop = wcd937x_rx_dpn_prop;')

# soundwire/qcom.c, the stock khaje master's settings (swr_ctrl_dlkm, measured on slot b while playing):
# - MCP_FRAME_CTRL_BANK bits 23:16 hold the SSP period, one SSP every 4 kHz (stock swrm_get_ssp_period:
#   double-rate bus clock / (rows * cols * 4000) - 1; 5 at 50x16 and 9.6 MHz); mainline leaves 0.
# - the command FIFO retries a command 3 times (stock), not 7;
# - the CPU interrupt enable is stock's 0x1fdfd (no NEW_SLAVE_ATTACHED, no READ_EN_RD_VALID_MISMATCH;
#   the enumeration status comes through CHANGE_ENUM_SLAVE_STATUS) and qcom_swrm_init writes 0 to the
#   INTERRUPT_MASK register (a runtime resume with clock stop writes ctrl->intr_mask there).
QC = T + 'drivers/soundwire/qcom.c'
edit(QC, """#define SWRM_MCP_FRAME_CTRL_BANK_ROW_CTRL_BMSK			GENMASK(7, 3)
""", """#define SWRM_MCP_FRAME_CTRL_BANK_ROW_CTRL_BMSK			GENMASK(7, 3)
#define SWRM_MCP_FRAME_CTRL_BANK_SSP_PERIOD_BMSK		GENMASK(23, 16)
#define SWRM_SSP_RATE						4000
#define SWRM_STOCK_INTR_MASK	(SWRM_INTERRUPT_STATUS_RMSK & \\
				 ~(SWRM_INTERRUPT_STATUS_NEW_SLAVE_ATTACHED | \\
				   SWRM_INTERRUPT_STATUS_READ_EN_RD_VALID_MISMATCH))
""", 'SWRM_MCP_FRAME_CTRL_BANK_SSP_PERIOD_BMSK		GENMASK(23, 16)')
edit(QC, """#define SWRM_RD_WR_CMD_RETRIES					0x7
""", """#define SWRM_RD_WR_CMD_RETRIES					0x3
""", 'SWRM_RD_WR_CMD_RETRIES					0x3\n')
edit(QC, """static int qcom_swrm_init(struct qcom_swrm_ctrl *ctrl)
{
	u32 val;

	/* Clear Rows and Cols */
	val = FIELD_PREP(SWRM_MCP_FRAME_CTRL_BANK_ROW_CTRL_BMSK, ctrl->rows_index);
	val |= FIELD_PREP(SWRM_MCP_FRAME_CTRL_BANK_COL_CTRL_BMSK, ctrl->cols_index);
""", """static u32 qcom_swrm_ssp_period(struct qcom_swrm_ctrl *ctrl)
{
	return 2 * DEFAULT_CLK_FREQ / (sdw_rows[ctrl->rows_index] * sdw_cols[ctrl->cols_index] *
				       SWRM_SSP_RATE) - 1;
}

static int qcom_swrm_init(struct qcom_swrm_ctrl *ctrl)
{
	u32 val;

	/* Clear Rows and Cols */
	val = FIELD_PREP(SWRM_MCP_FRAME_CTRL_BANK_ROW_CTRL_BMSK, ctrl->rows_index);
	val |= FIELD_PREP(SWRM_MCP_FRAME_CTRL_BANK_COL_CTRL_BMSK, ctrl->cols_index);
	val |= FIELD_PREP(SWRM_MCP_FRAME_CTRL_BANK_SSP_PERIOD_BMSK, qcom_swrm_ssp_period(ctrl));
""", 'val |= FIELD_PREP(SWRM_MCP_FRAME_CTRL_BANK_SSP_PERIOD_BMSK, qcom_swrm_ssp_period(ctrl));')
edit(QC, """	ctrl->intr_mask = SWRM_INTERRUPT_STATUS_RMSK;
	/* Mask soundwire interrupts */
	if (ctrl->version < SWRM_VERSION_2_0_0)
		ctrl->reg_write(ctrl, ctrl->reg_layout[SWRM_REG_INTERRUPT_MASK_ADDR],
				SWRM_INTERRUPT_STATUS_RMSK);
""", """	ctrl->intr_mask = SWRM_STOCK_INTR_MASK;
	/* Mask soundwire interrupts */
	if (ctrl->version < SWRM_VERSION_2_0_0)
		ctrl->reg_write(ctrl, ctrl->reg_layout[SWRM_REG_INTERRUPT_MASK_ADDR], 0);
""", 'ctrl->intr_mask = SWRM_STOCK_INTR_MASK;')
edit(QC, """		ctrl->reg_write(ctrl, ctrl->reg_layout[SWRM_REG_INTERRUPT_CPU_EN],
				SWRM_INTERRUPT_STATUS_RMSK);
	}
""", """		ctrl->reg_write(ctrl, ctrl->reg_layout[SWRM_REG_INTERRUPT_CPU_EN],
				ctrl->intr_mask);
	}
""", '[SWRM_REG_INTERRUPT_CPU_EN],\n\t\t\t\tctrl->intr_mask);\n\t}\n')
edit(QC, """	u32p_replace_bits(&val, ctrl->rows_index, SWRM_MCP_FRAME_CTRL_BANK_ROW_CTRL_BMSK);

	return ctrl->reg_write(ctrl, reg, val);
""", """	u32p_replace_bits(&val, ctrl->rows_index, SWRM_MCP_FRAME_CTRL_BANK_ROW_CTRL_BMSK);
	u32p_replace_bits(&val, qcom_swrm_ssp_period(ctrl), SWRM_MCP_FRAME_CTRL_BANK_SSP_PERIOD_BMSK);

	return ctrl->reg_write(ctrl, reg, val);
""", 'u32p_replace_bits(&val, qcom_swrm_ssp_period(ctrl), SWRM_MCP_FRAME_CTRL_BANK_SSP_PERIOD_BMSK);')

# lpass-rx-macro.c: the AUX interpolator's high-pass filter on at probe (RX2_RX_PATH_CFG1 bit 2, stock
# "AUX_HPF Enable" On). The bit's reset value is 1; the driver clears it on power-up while "AUX_HPF Switch"
# is 0 (upstream's initial value).
edit(T + 'sound/soc/codecs/lpass-rx-macro.c', """	rx->dev = dev;

	/* set MCLK and NPL rates */
""", """	rx->dev = dev;
	rx->is_aux_hpf_on = 1;

	/* set MCLK and NPL rates */
""", 'rx->is_aux_hpf_on = 1;')

# wcd937x.c: the AUX PDM watchdog as stock programs it (enable and hold-off, no timeout select: 0x05), and
# the bandgap fine adjustment left at 0x8x as on the stock khaje image (no +5 mV override from eFuse 16).
W = T + 'sound/soc/codecs/wcd937x.c'
edit(W, """		val = WCD937X_DIGITAL_PDM_WD_CTL2_EN |
		      WCD937X_DIGITAL_PDM_WD_CTL2_TIMEOUT_SEL |
		      WCD937X_DIGITAL_PDM_WD_CTL2_HOLD_OFF;
""", """		val = WCD937X_DIGITAL_PDM_WD_CTL2_EN |
		      WCD937X_DIGITAL_PDM_WD_CTL2_HOLD_OFF;
""", 'val = WCD937X_DIGITAL_PDM_WD_CTL2_EN |\n\t\t      WCD937X_DIGITAL_PDM_WD_CTL2_HOLD_OFF;')
edit(W, """	if (val == 0x01) {
		regmap_update_bits(regmap, WCD937X_BIAS_VBG_FINE_ADJ, 0xF0, 0xB0);
	} else if (val == 0x02) {
		regmap_update_bits(regmap, WCD937X_HPH_NEW_INT_RDAC_HD2_CTL_L, 0x1F, 0x04);
		regmap_update_bits(regmap, WCD937X_HPH_NEW_INT_RDAC_HD2_CTL_R, 0x1F, 0x04);
		regmap_update_bits(regmap, WCD937X_BIAS_VBG_FINE_ADJ, 0xF0, 0xB0);
""", """	if (val == 0x01) {
		/* khaje: stock keeps the bandgap at 0x8x */
	} else if (val == 0x02) {
		regmap_update_bits(regmap, WCD937X_HPH_NEW_INT_RDAC_HD2_CTL_L, 0x1F, 0x04);
		regmap_update_bits(regmap, WCD937X_HPH_NEW_INT_RDAC_HD2_CTL_R, 0x1F, 0x04);
""", '/* khaje: stock keeps the bandgap at 0x8x */')
# wcd937x.c: the "RX HPH Mode" names follow enum wcd_clsh_mode (the put handler still turns index 0 into
# CLS_AB). The list carried the downstream
# "CLS_H_INVALID" at index 1, so every name from there on selected the next mode ("CLS_H_ULP", stock's
# mode, set CLS_AB_HIFI: RX_SUPPLIES 0xcf and FLYBACK_VNEG_CTRL_4 0x8x instead of stock's 0xc1 / 0x7x).
edit(W, """	"CLS_H_NORMAL", "CLS_H_INVALID", "CLS_H_HIFI", "CLS_H_LP", "CLS_AB",
	"CLS_H_LOHIFI", "CLS_H_ULP", "CLS_AB_LP", "CLS_AB_HIFI",
""", """	"CLS_H_NORMAL", "CLS_H_HIFI", "CLS_H_LP", "CLS_AB", "CLS_H_LOHIFI",
	"CLS_H_ULP", "CLS_AB_HIFI", "CLS_AB_LP",
""", '"CLS_H_NORMAL", "CLS_H_HIFI", "CLS_H_LP", "CLS_AB", "CLS_H_LOHIFI",')

# aw8738.c: the stock khaje pulse train (machine_dlkm ext_spk_switch_put): 5 us low/high per edge and the
# pin left high with no settle delay.
AW = T + 'sound/soc/codecs/aw8738.c'
edit(AW, """			gpiod_set_value_cansleep(aw->gpiod_mode, 0);
			udelay(2);
			gpiod_set_value_cansleep(aw->gpiod_mode, 1);
			udelay(2);
		}
		msleep(40);
""", """			gpiod_set_value_cansleep(aw->gpiod_mode, 0);
			udelay(5);
			gpiod_set_value_cansleep(aw->gpiod_mode, 1);
			udelay(5);
		}
""", 'udelay(5);\n\t\t\tgpiod_set_value_cansleep(aw->gpiod_mode, 1);\n\t\t\tudelay(5);')


# wcd-clsh-v2.c: class-H off at the end of a stream on the v3 codecs (wcd937x, wcd938x, wcd939x). They pass
# the state they turn off with POST_PA (wcd937x: WCD_CLSH_STATE_AUX), which is the state already held, so
# the early return for an unchanged state skipped the disable: buck and flyback stayed on after the first
# stream (stock: RX_SUPPLIES 0xc1 -> 0x41 -> 0x01 -> 0x00) and every later PRE_DAC returned early as well.
# On these codecs each state has one widget, so every PRE_DAC has its POST_PA; POST_PA now always turns
# the given state off and leaves the controller idle. The older codecs (wcd9335, wcd934x), whose lineouts
# share one state, keep the early return.
CLSH = T + 'sound/soc/codecs/wcd-clsh-v2.c'
edit(CLSH, """	if (nstate == ctrl->state)
		return 0;

	if (!wcd_clsh_is_state_valid(nstate)) {""", """	if (nstate == ctrl->state &&
	    (clsh_event == WCD_CLSH_EVENT_PRE_DAC || ctrl->codec_version < WCD937X))
		return 0;

	if (!wcd_clsh_is_state_valid(nstate)) {""", '(clsh_event == WCD_CLSH_EVENT_PRE_DAC || ctrl->codec_version < WCD937X))')
edit(CLSH, """		_wcd_clsh_ctrl_set_state(ctrl, nstate, CLSH_REQ_DISABLE, mode);
		break;
	}

	ctrl->state = nstate;""", """		_wcd_clsh_ctrl_set_state(ctrl, nstate, CLSH_REQ_DISABLE, mode);
		if (ctrl->codec_version >= WCD937X)
			nstate = WCD_CLSH_STATE_IDLE;
		break;
	}

	ctrl->state = nstate;""", 'if (ctrl->codec_version >= WCD937X)\n\t\t\tnstate = WCD_CLSH_STATE_IDLE;')

# soundwire/qcom.c: a port without qcom,ports-word-length (0xff: RX ports 4 and 5, TX ports 1 and 3) has
# no port parameters (number and width 0), and the bus wrote bps - 1 = 0xffffffff to SWRM_DP_BLOCK_CTRL_1
# of port number 0 (0x102c) on every stream. Such a port now gets no master word length write, as on stock.
edit(QC, """	return ctrl->reg_write(ctrl, SWRM_DP_BLOCK_CTRL_1(p_params->num),
			       p_params->bps - 1);
""", """	/* a port without a DT word length has no port parameters */
	if (!p_params->bps)
		return 0;

	return ctrl->reg_write(ctrl, SWRM_DP_BLOCK_CTRL_1(p_params->num),
			       p_params->bps - 1);
""", '/* a port without a DT word length has no port parameters */')


DAI = T + 'sound/soc/qcom/qdsp6/q6apm-dai.c'
edit(DAI, '''#define BUFFER_BYTES_MIN (PLAYBACK_MIN_NUM_PERIODS * PLAYBACK_MIN_PERIOD_SIZE)
''', '''#define BUFFER_BYTES_MIN (PLAYBACK_MIN_NUM_PERIODS * PLAYBACK_MIN_PERIOD_SIZE)
/* khaje: the DSP maps playback buffers below 448 KiB only */
#define PLAYBACK_BUFFER_BYTES_MAX (384 * 1024)
''', 'PLAYBACK_BUFFER_BYTES_MAX (384 * 1024)')
edit(DAI, '''		ret = snd_pcm_hw_constraint_minmax(runtime, SNDRV_PCM_HW_PARAM_BUFFER_BYTES,
						   BUFFER_BYTES_MIN, BUFFER_BYTES_MAX);
''', '''		ret = snd_pcm_hw_constraint_minmax(runtime, SNDRV_PCM_HW_PARAM_BUFFER_BYTES,
						   BUFFER_BYTES_MIN, PLAYBACK_BUFFER_BYTES_MAX);
''', 'BUFFER_BYTES_MIN, PLAYBACK_BUFFER_BYTES_MAX);')
print('audio: sm6115 RX macro, khaje ADSP without automatic start, khaje sound card, SoundWire status after enumeration, 384 KiB playback buffers, WCD9370 class-H port switch and full port, RX2 delay-Z and HPF bits, stock SoundWire SSP/retries/IRQs, AUX PDM watchdog, bandgap, HPH mode names, amplifier pulses')
