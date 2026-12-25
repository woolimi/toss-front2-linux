# SPDX-License-Identifier: GPL-2.0-only
# AudioReach topology of the Toss Front 2 sound card (model "Toss-Front2", qcom/khaje/Toss-Front2-tplg.bin),
# built from the audioreach-topology macros (rootfs/config.sh AUDIOREACH_TOPOLOGY_*):
#   MultiMedia1 playback -> RX_CODEC_DMA_RX_0 (RX macro -> WCD9370 -> AUX -> speaker amplifier)
#   MultiMedia2 capture  <- TX_CODEC_DMA_TX_3 (WCD9370 ADCs -> TX macro)
#   MultiMedia3 capture  <- SLIMBUS_7_TX (Bluetooth headset microphone, 8 kHz mono, WCN3988 over SLIMbus)
# Same graphs as QCM6490-IDP.m4's WCD9370 links. The containers use the capability ids of the SPF
# releases before LPASS 11 (no lpass-ver-compat argument), as sm8450 and sc8280xp.
# SLIMBUS_7_TX and the SLIMbus source module need the kernel's patch/apply-bt-sco-khaje.py: a kernel without it
# rejects this topology, and the card with it.
include(`audioreach/audioreach.m4')
include(`audioreach/stream-subgraph.m4')
include(`audioreach/device-subgraph.m4')
include(`util/route.m4')
include(`util/mixer.m4')
include(`audioreach/tokens.m4')
dnl
dnl Playback MultiMedia1: [WR_SH] -> [PCM DEC] -> [PCM CONV] -> [VOL] -> [LOG]
STREAM_SG_PCM_ADD(audioreach/subgraph-stream-vol-playback.m4, FRONTEND_DAI_MULTIMEDIA1,
	`S16_LE', 48000, 48000, 2, 2,
	0x00004001, 0x00004001, 0x00006001)
dnl
dnl Capture MultiMedia2: [LOG] -> [PCM CONV] -> [PCM ENC] -> [RD_SH]
STREAM_SG_PCM_ADD(audioreach/subgraph-stream-capture.m4, FRONTEND_DAI_MULTIMEDIA2,
	`S16_LE', 48000, 48000, 1, 2,
	0x00004002, 0x00004002, 0x00006020)
dnl
dnl WCD9370 RX: [LOG] -> [CODEC DMA RX0 EP]
DEVICE_SG_ADD(audioreach/subgraph-device-codec-dma-playback.m4, `RX_CODEC_DMA_RX_0', RX_CODEC_DMA_RX_0,
	`S16_LE', 48000, 48000, 2, 2,
	LPAIF_INTF_TYPE_RXTX, CODEC_INTF_IDX_RX0, 0, DATA_FORMAT_FIXED_POINT,
	0x00004007, 0x00004007, 0x00006110)
dnl
dnl WCD9370 TX: [CODEC DMA TX3 EP] -> [LOG]
DEVICE_SG_ADD(audioreach/subgraph-device-codec-dma-capture.m4, `TX_CODEC_DMA_TX_3', TX_CODEC_DMA_TX_3,
	`S16_LE', 48000, 48000, 1, 2,
	LPAIF_INTF_TYPE_RXTX, CODEC_INTF_IDX_TX3, 0, DATA_FORMAT_FIXED_POINT,
	0x00004008, 0x00004008, 0x00006130)
dnl
dnl Capture MultiMedia3: [LOG] -> [MFC] -> [PCM CONV] -> [PCM ENC] -> [RD_SH]
STREAM_SG_PCM_ADD(audioreach/subgraph-stream-capture.m4, FRONTEND_DAI_MULTIMEDIA3,
	`S16_LE', 8000, 8000, 1, 1,
	0x00004003, 0x00004003, 0x00006040)
dnl
dnl WCN3988 SCO TX: [SLIMBUS SOURCE EP] -> [LOG]; interface index 0 is stock's SLIM-DEV1 (SLIMBUS_DEVICE_1)
define(`SLIMBUS_7_TX', `149') dnl
DEVICE_SG_ADD(subgraph-device-slimbus-capture.m4, `SLIMBUS_7_TX', SLIMBUS_7_TX,
	`S16_LE', 8000, 8000, 1, 1,
	0, 0, 0, DATA_FORMAT_FIXED_POINT,
	0x00004009, 0x00004009, 0x00006150)
dnl
STREAM_DEVICE_PLAYBACK_MIXER(RX_CODEC_DMA_RX_0, ``RX_CODEC_DMA_RX_0'', ``MultiMedia1'')
STREAM_DEVICE_PLAYBACK_ROUTE(RX_CODEC_DMA_RX_0, ``RX_CODEC_DMA_RX_0 Audio Mixer'', ``MultiMedia1, stream0.logger1'')
STREAM_DEVICE_CAPTURE_MIXER(FRONTEND_DAI_MULTIMEDIA2, ``TX_CODEC_DMA_TX_3'')
STREAM_DEVICE_CAPTURE_ROUTE(FRONTEND_DAI_MULTIMEDIA2, ``MultiMedia2 Mixer'', ``TX_CODEC_DMA_TX_3, device120.logger1'')
STREAM_DEVICE_CAPTURE_MIXER(FRONTEND_DAI_MULTIMEDIA3, ``SLIMBUS_7_TX'')
STREAM_DEVICE_CAPTURE_ROUTE(FRONTEND_DAI_MULTIMEDIA3, ``MultiMedia3 Mixer'', ``SLIMBUS_7_TX, device149.logger1'')
