# SPDX-License-Identifier: BSD-3-Clause
# Copyright, Linaro Ltd, 2023
# Device sub-graph of a SLIMbus capture port: [SLIMBUS SOURCE EP] -> [LOG], for DEVICE_SG_ADD. The
# audioreach-topology macros' subgraph-device-codec-dma-capture.m4 with the SLIMbus source as endpoint:
# DEVICE_INTF_INDEX is the LPASS's SLIMbus block (slimbus_dev_id), DEVICE_INTF_TYPE is not used.
include(`audioreach/audioreach.m4') dnl
include(`util/pcm.m4') dnl
include(`audioreach/subgraph.m4') dnl
include(`audioreach/container.m4') dnl
include(`audioreach/module_log.m4') dnl
include(`util/mixer.m4') dnl
define(`MODULE_ID_SLIMBUS_SOURCE', `0x0700102A') dnl
define(`SLIMBUS_MODULE_IID', MOD_IID_START) dnl
define(`LOG_MODULE_IID', eval(MOD_IID_START + 1)) dnl

AR_SUBGRAPH(1, DEVICE_DAI_ID, SG_IID_START, APM_SG_PERF_MODE_LOW_LATENCY, APM_SUB_GRAPH_DIRECTION_TX, APM_SUB_GRAPH_SID_AUDIO_RECORD)

AR_CONTAINER(1, CONT_IID_START, APM_CONTAINER_CAP_ID_EP, 8192, APM_CONT_GRAPH_POS_GLOBAL_DEV, APM_PROC_DOMAIN_ID_ADSP)

SectionVendorTuples."NAME_PREFIX.slimbus_tx1_tuples" {
        tokens "audioreach_tokens"

        tuples."word.u32_data" {
                AR_TKN_U32_MODULE_INSTANCE_ID STR(SLIMBUS_MODULE_IID)
                AR_TKN_U32_MODULE_ID STR(MODULE_ID_SLIMBUS_SOURCE)
                AR_TKN_U32_MODULE_MAX_IP_PORTS "0"
                AR_TKN_U32_MODULE_MAX_OP_PORTS "1"
                AR_TKN_U32_MODULE_SRC_OP_PORT_ID "1"
                AR_TKN_U32_MODULE_DST_IN_PORT_ID "2"
                AR_TKN_U32_MODULE_SRC_INSTANCE_ID STR(SLIMBUS_MODULE_IID)
                AR_TKN_U32_MODULE_DST_INSTANCE_ID STR(LOG_MODULE_IID)
                AR_TKN_U32_MODULE_HW_IF_IDX STR(DEVICE_INTF_INDEX)
                AR_TKN_U32_MODULE_FMT_DATA STR(DEVICE_DATA_FORMAT)
        }
}

SectionData."NAME_PREFIX.slimbus_tx1_data" {
        tuples "NAME_PREFIX.slimbus_tx1_tuples"
}

SectionWidget."NAME_PREFIX.slimbus_tx1" {
        index "1"
        type "aif_out"
        no_pm "true"
        stream_name "DEVICE_NAME Capture"
        subseq "10"
        data [
                "NAME_PREFIX.sub_graph1_data"
                "NAME_PREFIX.container1_data"
                "NAME_PREFIX.slimbus_tx1_data"
        ]
}

AR_MODULE_LOG(1, 1, 1, LOG_MODULE_IID, 1, 1, 1, 2, 0x000019ab, 1, 0, NONE_IID)
DEVICE_CAPTURE_MIXER(1, `DEVICE_NAME')

SectionGraph."NAME_PREFIX.1 DEVICE_NAME Graph" {
        index "1"
        lines [
                "NAME_PREFIX.slimbus_tx1, , DEVICE_NAME Capture"
                "NAME_PREFIX.logger1, , NAME_PREFIX.slimbus_tx1"
        ]
}
