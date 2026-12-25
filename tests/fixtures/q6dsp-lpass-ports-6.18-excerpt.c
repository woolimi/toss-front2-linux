// SPDX-License-Identifier: GPL-2.0
/* Excerpt of sound/soc/qcom/qdsp6/q6dsp-lpass-ports.c, Linux 6.18.69: the blocks patch/apply-bt-sco-khaje.py edits. */

	Q6AFE_CDC_DMA_RX_DAI(RX_CODEC_DMA_RX_5),
	Q6AFE_CDC_DMA_TX_DAI(TX_CODEC_DMA_TX_5),
	Q6AFE_CDC_DMA_RX_DAI(RX_CODEC_DMA_RX_6),
	Q6AFE_CDC_DMA_RX_DAI(RX_CODEC_DMA_RX_7),
};

/* ... */

		case SLIMBUS_0_RX ... SLIMBUS_6_TX:
			q6dsp_audio_fe_dais[i].ops = cfg->q6slim_ops;
			break;
