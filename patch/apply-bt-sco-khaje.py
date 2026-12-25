# SPDX-License-Identifier: GPL-2.0-only
"""Bluetooth SCO capture on khaje: from the WCN3988's SLIMbus port through the audio DSP to a PCM.

  python3 apply-bt-sco-khaje.py <tree>     tree: the kernel source, after apply-audio-khaje.py and
                                           apply-slimbus-khaje.py (lts/fetch-kernel.sh passes it)

AudioReach. MODULE_ID_SLIMBUS_SOURCE and its PARAM_ID_SLIMBUS_CONFIG (AudioReach's public slimbus_api.h): the
SLIMbus block of the LPASS and, for each audio channel, the SLIMbus channel it comes on. The block is the
topology's interface index, the channels are the DAI's channel map; the media format and the frame size factor
are those of the other hardware endpoints. The topology loads the module like a codec DMA endpoint.

SLIMBUS_7_TX. A back end DAI of q6apm-lpass-dais for the stock back end SLIM-DEV1-TX-7, numbered after the last
port ID mainline has. SLIMBUS_0 to SLIMBUS_6 are the ports of a WCD codec, with a SoundWire stream in the machine
driver (qcom_snd_is_sdw_dai).

sc8280xp.c: the link runs at 8 kHz mono, and the codec's SLIMbus channel goes to the DSP's DAI.

q6apm-dai.c: capture takes one channel (two or more before).

wcn3988-sco.c (SND_SOC_WCN3988_SCO): the codec side, "qcom,wcn3988-sco".

Running it again changes nothing.
"""
import os

from tf2patch import edit, tree

T = tree('apply-bt-sco-khaje.py')
SRC = os.path.dirname(os.path.abspath(__file__))
Q6 = T + 'sound/soc/qcom/qdsp6/'

# --- the port ID
edit(T + 'include/dt-bindings/sound/qcom,q6dsp-lpass-ports.h', '#define SENARY_MI2S_TX		148\n',
     '#define SENARY_MI2S_TX		148\n/* tf2: the Bluetooth chip\'s SCO capture */\n#define SLIMBUS_7_TX		149\n',
     '#define SLIMBUS_7_TX')
edit(T + 'sound/soc/qcom/common.h', '#define LPASS_MAX_PORT			(SENARY_MI2S_TX + 1)\n',
     '#define LPASS_MAX_PORT			(SLIMBUS_7_TX + 1)\n', '(SLIMBUS_7_TX + 1)')
edit(Q6 + 'q6dsp-lpass-ports.c', '	Q6AFE_CDC_DMA_RX_DAI(RX_CODEC_DMA_RX_7),\n};\n',
     '	Q6AFE_CDC_DMA_RX_DAI(RX_CODEC_DMA_RX_7),\n	Q6AFE_CDC_DMA_TX_DAI(SLIMBUS_7_TX),\n};\n',
     'Q6AFE_CDC_DMA_TX_DAI(SLIMBUS_7_TX)')
edit(Q6 + 'q6dsp-lpass-ports.c', '		case SLIMBUS_0_RX ... SLIMBUS_6_TX:\n',
     '		case SLIMBUS_0_RX ... SLIMBUS_6_TX:\n		case SLIMBUS_7_TX:\n', '		case SLIMBUS_7_TX:\n')

# --- the endpoint module
edit(Q6 + 'audioreach.h', '#define MODULE_ID_FLAC_DEC		0x0700102F\n',
     '#define MODULE_ID_SLIMBUS_SOURCE	0x0700102A\n#define MODULE_ID_FLAC_DEC		0x0700102F\n',
     '#define MODULE_ID_SLIMBUS_SOURCE')
A = '#define PARAM_ID_CODEC_DMA_INTF_CFG		0x08001063\n'
edit(Q6 + 'audioreach.h', A, '''#define PARAM_ID_SLIMBUS_CONFIG			0x08001068
#define SLIMBUS_MAX_CHANNELS			8
#define SLIMBUS_CHANNEL_UNUSED			128

struct param_id_slimbus_cfg {
	uint32_t slimbus_dev_id;	/* the LPASS's SLIMbus block, from 0 */
	uint8_t shared_channel_mapping[SLIMBUS_MAX_CHANNELS];
} __packed;

''' + A, '#define PARAM_ID_SLIMBUS_CONFIG')
A = 'struct apm_display_port_module_intf_cfg {\n'
edit(Q6 + 'audioreach.c', A, '''struct apm_slimbus_module_intf_cfg {
	struct apm_module_param_data param_data;
	struct param_id_slimbus_cfg cfg;
} __packed;

#define APM_SLIMBUS_INTF_CFG_PSIZE ALIGN(sizeof(struct apm_slimbus_module_intf_cfg), 8)

''' + A, 'struct apm_slimbus_module_intf_cfg {')
A = '''int audioreach_send_u32_param(struct q6apm_graph *graph, struct audioreach_module *module,
			      uint32_t param_id, uint32_t param_val)
{
'''
edit(Q6 + 'audioreach.c', A, '''/* LPASS SLIMbus port Module Media Format Setup */
static int audioreach_slimbus_set_media_format(struct q6apm_graph *graph,
					       struct audioreach_module *module,
					       struct audioreach_module_config *cfg)
{
	struct apm_module_frame_size_factor_cfg *fs_cfg;
	struct apm_slimbus_module_intf_cfg *intf_cfg;
	struct apm_module_param_data *param_data;
	struct apm_module_hw_ep_mf_cfg *hw_cfg;
	int ic_sz = APM_SLIMBUS_INTF_CFG_PSIZE;
	int ep_sz = APM_HW_EP_CFG_PSIZE;
	int fs_sz = APM_FS_CFG_PSIZE;
	struct gpr_pkt *pkt;
	int i, rc;
	void *p;

	if (cfg->num_channels > SLIMBUS_MAX_CHANNELS)
		return -EINVAL;

	pkt = audioreach_alloc_apm_cmd_pkt(ic_sz + ep_sz + fs_sz, APM_CMD_SET_CFG, 0);
	if (IS_ERR(pkt))
		return PTR_ERR(pkt);

	p = (void *)pkt + GPR_HDR_SIZE + APM_CMD_HDR_SIZE;

	intf_cfg = p;
	param_data = &intf_cfg->param_data;
	param_data->module_instance_id = module->instance_id;
	param_data->error_code = 0;
	param_data->param_id = PARAM_ID_SLIMBUS_CONFIG;
	param_data->param_size = ic_sz - APM_MODULE_PARAM_DATA_SIZE;
	intf_cfg->cfg.slimbus_dev_id = module->hw_interface_idx;
	for (i = 0; i < SLIMBUS_MAX_CHANNELS; i++)
		intf_cfg->cfg.shared_channel_mapping[i] =
			i < cfg->num_channels ? cfg->channel_map[i] : SLIMBUS_CHANNEL_UNUSED;
	p += ic_sz;

	hw_cfg = p;
	param_data = &hw_cfg->param_data;
	param_data->module_instance_id = module->instance_id;
	param_data->error_code = 0;
	param_data->param_id = PARAM_ID_HW_EP_MF_CFG;
	param_data->param_size = ep_sz - APM_MODULE_PARAM_DATA_SIZE;
	hw_cfg->mf.sample_rate = cfg->sample_rate;
	hw_cfg->mf.bit_width = cfg->bit_width;
	hw_cfg->mf.num_channels = cfg->num_channels;
	hw_cfg->mf.data_format = module->data_format;
	p += ep_sz;

	fs_cfg = p;
	param_data = &fs_cfg->param_data;
	param_data->module_instance_id = module->instance_id;
	param_data->error_code = 0;
	param_data->param_id = PARAM_ID_HW_EP_FRAME_SIZE_FACTOR;
	param_data->param_size = fs_sz - APM_MODULE_PARAM_DATA_SIZE;
	fs_cfg->frame_size_factor = 1;

	rc = q6apm_send_cmd_sync(graph->apm, pkt, 0);

	kfree(pkt);

	return rc;
}

''' + A, 'static int audioreach_slimbus_set_media_format(')
A = '''		rc = audioreach_codec_dma_set_media_format(graph, module, cfg);
		break;
'''
edit(Q6 + 'audioreach.c', A, A + '''	case MODULE_ID_SLIMBUS_SOURCE:
		rc = audioreach_slimbus_set_media_format(graph, module, cfg);
		break;
''', '	case MODULE_ID_SLIMBUS_SOURCE:\n')
A = '		audioreach_widget_dma_module_load(mod, mod_array);\n'
edit(Q6 + 'topology.c', '	case MODULE_ID_CODEC_DMA_SOURCE:\n' + A,
     '	case MODULE_ID_CODEC_DMA_SOURCE:\n	case MODULE_ID_SLIMBUS_SOURCE:\n' + A, '	case MODULE_ID_SLIMBUS_SOURCE:\n')

# --- the DSP's DAI: the channel map holds SLIMbus channels, so hw_params leaves it alone
DAIS = Q6 + 'q6apm-lpass-dais.c'
edit(DAIS, '''	case TX_CODEC_DMA_TX_5:
		if (!tx_ch_mask) {
''', '''	case TX_CODEC_DMA_TX_5:
	case SLIMBUS_7_TX:
		if (!tx_ch_mask) {
''', '	case SLIMBUS_7_TX:\n')
A = 'static void q6apm_lpass_dai_shutdown(struct snd_pcm_substream *substream, struct snd_soc_dai *dai)\n'
edit(DAIS, A, '''static int q6slim_hw_params(struct snd_pcm_substream *substream,
			    struct snd_pcm_hw_params *params, struct snd_soc_dai *dai)
{
	struct q6apm_lpass_dai_data *dai_data = dev_get_drvdata(dai->dev);
	struct audioreach_module_config *cfg = &dai_data->module_config[dai->id];

	cfg->bit_width = params_width(params);
	cfg->sample_rate = params_rate(params);
	cfg->num_channels = params_channels(params);

	return 0;
}

/* before the codec's shutdown takes the channel away */
static int q6slim_hw_free(struct snd_pcm_substream *substream, struct snd_soc_dai *dai)
{
	struct q6apm_lpass_dai_data *dai_data = dev_get_drvdata(dai->dev);

	if (!dai_data->is_port_started[dai->id])
		return 0;
	dai_data->is_port_started[dai->id] = false;

	return q6apm_graph_stop(dai_data->graph[dai->id]);
}

''' + A, 'static int q6slim_hw_params(')
A = 'static const struct snd_soc_dai_ops q6i2s_ops = {\n'
edit(DAIS, A, '''static const struct snd_soc_dai_ops q6slim_ops = {
	.prepare	= q6apm_lpass_dai_prepare,
	.startup	= q6apm_lpass_dai_startup,
	.shutdown	= q6apm_lpass_dai_shutdown,
	.set_channel_map  = q6dma_set_channel_map,
	.hw_params        = q6slim_hw_params,
	.hw_free	= q6slim_hw_free,
};

''' + A, 'static const struct snd_soc_dai_ops q6slim_ops = {')
edit(DAIS, '	cfg.q6dma_ops = &q6dma_ops;\n', '	cfg.q6dma_ops = &q6dma_ops;\n	cfg.q6slim_ops = &q6slim_ops;\n',
     'cfg.q6slim_ops = &q6slim_ops;')

# --- one capture channel at the front end
edit(Q6 + 'q6apm-dai.c', '''	.rates =                SNDRV_PCM_RATE_8000_48000,
	.rate_min =             8000,
	.rate_max =             48000,
	.channels_min =         2,
''', '''	.rates =                SNDRV_PCM_RATE_8000_48000,
	.rate_min =             8000,
	.rate_max =             48000,
	.channels_min =         1,
''', '''	.rate_max =             48000,
	.channels_min =         1,
''')

# --- the machine driver
CARD = T + 'sound/soc/qcom/sc8280xp.c'
A = 'static int sc8280xp_snd_init(struct snd_soc_pcm_runtime *rtd)\n'
edit(CARD, A, '''/* the SLIMbus channels of the Bluetooth chip, for the DSP's end of the link */
static int sc8280xp_slim_init(struct snd_soc_pcm_runtime *rtd)
{
	unsigned int tx_ch[8], rx_ch[8], tx_num = ARRAY_SIZE(tx_ch), rx_num = ARRAY_SIZE(rx_ch);
	int ret;

	ret = snd_soc_dai_get_channel_map(snd_soc_rtd_to_codec(rtd, 0), &tx_num, tx_ch, &rx_num, rx_ch);
	if (ret)
		return ret;
	return snd_soc_dai_set_channel_map(snd_soc_rtd_to_cpu(rtd, 0), tx_num, tx_ch, 0, NULL);
}

''' + A, 'static int sc8280xp_slim_init(')
edit(CARD, '''	switch (cpu_dai->id) {
	case PRIMARY_MI2S_RX...QUATERNARY_MI2S_TX:
''', '''	switch (cpu_dai->id) {
	case SLIMBUS_7_TX:
		return sc8280xp_slim_init(rtd);
	case PRIMARY_MI2S_RX...QUATERNARY_MI2S_TX:
''', 'return sc8280xp_slim_init(rtd);')
edit(CARD, '''	case TX_CODEC_DMA_TX_3:
		channels->min = 1;
		break;
''', '''	case TX_CODEC_DMA_TX_3:
		channels->min = 1;
		break;
	case SLIMBUS_7_TX:
		rate->min = rate->max = 8000;
		channels->min = channels->max = 1;
		break;
''', 'rate->min = rate->max = 8000;')

# --- the codec
with open(os.path.join(SRC, 'wcn3988-sco.c')) as f:
    text = f.read()
dst = T + 'sound/soc/codecs/wcn3988-sco.c'
if not os.path.exists(dst) or open(dst).read() != text:   # an unchanged copy keeps make from rebuilding it
    with open(dst, 'w') as f:
        f.write(text)
A = 'config SND_SOC_CHV3_CODEC\n'
edit(T + 'sound/soc/codecs/Kconfig', A, '''config SND_SOC_WCN3988_SCO
	tristate "Qualcomm WCN3988 Bluetooth SCO over SLIMbus"
	depends on OF && SLIMBUS

''' + A, 'config SND_SOC_WCN3988_SCO\n')
A = 'obj-$(CONFIG_SND_SOC_BT_SCO)	+= snd-soc-bt-sco.o\n'
edit(T + 'sound/soc/codecs/Makefile', A, A + 'obj-$(CONFIG_SND_SOC_WCN3988_SCO)	+= wcn3988-sco.o\n',
     'wcn3988-sco.o')
print('bt sco: SLIMbus endpoint in AudioReach, SLIMBUS_7_TX, 8 kHz mono link, wcn3988-sco')
