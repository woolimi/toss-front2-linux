// SPDX-License-Identifier: GPL-2.0-only
/*
 * WCN3988 Bluetooth SCO capture over SLIMbus: the chip's TX port 0 carries the headset's microphone, 16 bit mono,
 * on SLIMbus channel 159 to the audio DSP.
 *
 * The codec component is a platform device that is always there, not a SLIMbus driver: the chip is on the bus only
 * while Bluetooth is on, the bus only while its controller is armed (patch/apply-slimbus-khaje.py), and the sound
 * card has to register without either. A stream looks both of the chip's SLIMbus devices up when it gets its
 * parameters and fails if they are not there. The chip also has to be awake: with the UART asleep it answers no register.
 *
 * The channel is active from hw_params to shutdown. The DSP's graph starts in the CPU DAI's prepare, which comes
 * before a codec's, and attaches to the channel at that moment only.
 *
 * The port's registers, their values and the order (port, connection, channel) follow the vendor's
 * drivers/bluetooth/btfm_slim.c, btfm_slim_slave.c and btfm_slim_slave.h (GPL-2.0-only, copyright The Linux
 * Foundation, msm-4.19); the channel is the one of its machine driver and of the stock ACDB.
 */
#include <linux/delay.h>
#include <linux/jiffies.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/platform_device.h>
#include <linux/pm_runtime.h>
#include <linux/slimbus.h>
#include <sound/pcm_params.h>
#include <sound/soc.h>

#define REG(x)			(0x800 + (x))	/* the interface device's registers */
#define PORT_TX_CFG(n)		REG(0x50 + (n))
#define PORT_ENABLE		BIT(0)
#define PORT_WATERMARK_1	BIT(1)
#define PORT_TX_MULTI_CHNL(n)	REG(0x100 + 4 * (n))
#define PORT_TX_OR_UR_CFG(n)	REG(0x1f0 + (n))
#define PORT_AUTO_RECOVERY	(BIT(1) | BIT(0))	/* overrun, underrun */

#define SCO_TX_PORT		0
#define SCO_TX_CHANNEL		159
#define PRESENT_TIMEOUT_MS	1000	/* the chip enumerates within 0.7 s of the bus or its own power-up */

struct wcn3988_sco {
	struct device *dev;
	struct slim_device *ifd;	/* interface device: registers */
	struct slim_device *codec;	/* generic device: ports */
	struct slim_stream_runtime *stream;
	unsigned int rate;
};

static struct slim_device *wcn3988_sco_find(struct wcn3988_sco *sco, const char *prop)
{
	struct device_node *np = of_parse_phandle(sco->dev->of_node, prop, 0);
	struct device *dev;

	if (!np)
		return NULL;
	dev = bus_find_device_by_of_node(&slimbus_bus, np);
	of_node_put(np);
	return dev ? to_slim_device(dev) : NULL;
}

static int wcn3988_sco_address(struct slim_device *sbdev)
{
	unsigned long end = jiffies + msecs_to_jiffies(PRESENT_TIMEOUT_MS);
	int ret;

	/* the chip may have been off since the last stream, and the manager may give it another address */
	sbdev->is_laddr_valid = false;
	for (;;) {
		ret = slim_get_logical_addr(sbdev);
		if (!ret || time_after(jiffies, end))
			return ret;
		msleep(20);
	}
}

static int wcn3988_sco_write(struct wcn3988_sco *sco, u32 reg, u8 val)
{
	int ret = slim_writeb(sco->ifd, reg, val);

	if (ret)
		return ret;
	ret = slim_readb(sco->ifd, reg);
	if (ret < 0)
		return ret;
	dev_dbg(sco->dev, "register 0x%03x: wrote 0x%02x, reads 0x%02x\n", reg, val, ret);
	return ret == val ? 0 : -EIO;
}

static int wcn3988_sco_port_on(struct wcn3988_sco *sco)
{
	int ret;

	ret = wcn3988_sco_write(sco, PORT_TX_MULTI_CHNL(SCO_TX_PORT), BIT(SCO_TX_PORT));
	if (!ret)
		ret = wcn3988_sco_write(sco, PORT_TX_OR_UR_CFG(SCO_TX_PORT), PORT_AUTO_RECOVERY);
	if (!ret)
		ret = wcn3988_sco_write(sco, PORT_TX_CFG(SCO_TX_PORT), PORT_ENABLE | PORT_WATERMARK_1);
	return ret;
}

static void wcn3988_sco_stop(struct wcn3988_sco *sco)
{
	struct device *bus;	/* the controller, the parent of its devices */

	if (!sco->codec)
		return;
	bus = sco->codec->dev.parent;
	if (sco->stream) {
		slim_stream_disable(sco->stream);
		slim_stream_unprepare(sco->stream);
		slim_stream_free(sco->stream);
		sco->stream = NULL;
	}
	/* nobody listens when Bluetooth went off first, and then the port is off as well */
	if (sco->ifd->is_laddr_valid)
		slim_writeb(sco->ifd, PORT_TX_CFG(SCO_TX_PORT), 0);
	/*
	 * Down at once, not after the autosuspend delay: the port's registers go back to their reset values with the
	 * bus, so a stream that follows at once does not start on a port that still has the status "closed".
	 */
	pm_runtime_put_sync_suspend(bus);
	put_device(&sco->ifd->dev);
	put_device(&sco->codec->dev);
	sco->ifd = NULL;
	sco->codec = NULL;
}

static int wcn3988_sco_start(struct wcn3988_sco *sco)
{
	unsigned int channel = SCO_TX_CHANNEL;
	struct slim_stream_config cfg = {
		.rate = sco->rate,
		.bps = 16,
		.ch_count = 1,
		.chs = &channel,
		.port_mask = BIT(SCO_TX_PORT),
		.direction = SNDRV_PCM_STREAM_CAPTURE,
	};
	struct slim_stream_runtime *stream;
	struct slim_device *ifd, *codec;
	int ret;

	ifd = wcn3988_sco_find(sco, "slim-ifc-dev");
	codec = wcn3988_sco_find(sco, "slim-codec-dev");
	if (!ifd || !codec) {
		dev_err(sco->dev, "SLIMbus controller not armed\n");
		ret = -ENODEV;
		goto put;
	}

	ret = pm_runtime_resume_and_get(codec->dev.parent);
	if (ret) {
		dev_err(sco->dev, "SLIMbus does not wake up (%d)\n", ret);
		goto put;
	}
	/* from here on wcn3988_sco_stop() undoes everything */
	sco->ifd = ifd;
	sco->codec = codec;

	ret = wcn3988_sco_address(ifd);
	if (!ret)
		ret = wcn3988_sco_address(codec);
	if (ret) {
		dev_err(sco->dev, "the chip is not on SLIMbus (%d): is Bluetooth on?\n", ret);
		goto stop;
	}
	ret = wcn3988_sco_port_on(sco);
	if (ret) {
		dev_err(sco->dev, "TX port %d not set up (%d)%s\n", SCO_TX_PORT, ret,
			ret == -ETIMEDOUT ? ": no Bluetooth link, or Bluetooth is off" : "");
		goto stop;
	}

	stream = slim_stream_allocate(codec, "bt-sco-tx");
	if (IS_ERR(stream)) {
		ret = PTR_ERR(stream);
		dev_err(sco->dev, "no SLIMbus stream (%d)\n", ret);
		goto stop;
	}
	sco->stream = stream;
	ret = slim_stream_prepare(stream, &cfg);
	if (!ret)
		ret = slim_stream_enable(stream);
	if (ret) {
		dev_err(sco->dev, "SLIMbus channel %u not started (%d)\n", channel, ret);
		goto stop;
	}
	dev_info(sco->dev, "SLIMbus channel %u on, %u Hz\n", channel, sco->rate);
	return 0;

stop:
	wcn3988_sco_stop(sco);
	return ret;
put:
	if (ifd)
		put_device(&ifd->dev);
	if (codec)
		put_device(&codec->dev);
	return ret;
}

static int wcn3988_sco_hw_params(struct snd_pcm_substream *substream, struct snd_pcm_hw_params *params,
				 struct snd_soc_dai *dai)
{
	struct wcn3988_sco *sco = snd_soc_dai_get_drvdata(dai);

	/* new parameters without a shutdown in between */
	wcn3988_sco_stop(sco);
	sco->rate = params_rate(params);
	return wcn3988_sco_start(sco);
}

static void wcn3988_sco_shutdown(struct snd_pcm_substream *substream, struct snd_soc_dai *dai)
{
	wcn3988_sco_stop(snd_soc_dai_get_drvdata(dai));
}

static int wcn3988_sco_get_channel_map(const struct snd_soc_dai *dai, unsigned int *tx_num, unsigned int *tx_slot,
				       unsigned int *rx_num, unsigned int *rx_slot)
{
	*tx_num = 1;
	tx_slot[0] = SCO_TX_CHANNEL;
	*rx_num = 0;
	return 0;
}

static const struct snd_soc_dai_ops wcn3988_sco_dai_ops = {
	.hw_params = wcn3988_sco_hw_params,
	.shutdown = wcn3988_sco_shutdown,
	.get_channel_map = wcn3988_sco_get_channel_map,
};

static struct snd_soc_dai_driver wcn3988_sco_dai = {
	.name = "wcn3988-sco",
	.capture = {
		.stream_name = "BT SCO Capture",
		.channels_min = 1,
		.channels_max = 1,
		.rates = SNDRV_PCM_RATE_8000 | SNDRV_PCM_RATE_16000,
		.formats = SNDRV_PCM_FMTBIT_S16_LE,
	},
	.ops = &wcn3988_sco_dai_ops,
};

static const struct snd_soc_dapm_widget wcn3988_sco_widgets[] = {
	SND_SOC_DAPM_INPUT("BT Headset Mic"),
};

static const struct snd_soc_dapm_route wcn3988_sco_routes[] = {
	{ "BT SCO Capture", NULL, "BT Headset Mic" },
};

static const struct snd_soc_component_driver wcn3988_sco_component = {
	.dapm_widgets = wcn3988_sco_widgets,
	.num_dapm_widgets = ARRAY_SIZE(wcn3988_sco_widgets),
	.dapm_routes = wcn3988_sco_routes,
	.num_dapm_routes = ARRAY_SIZE(wcn3988_sco_routes),
	.idle_bias_on = 1,
	.use_pmdown_time = 1,
	.endianness = 1,
};

static int wcn3988_sco_probe(struct platform_device *pdev)
{
	struct wcn3988_sco *sco = devm_kzalloc(&pdev->dev, sizeof(*sco), GFP_KERNEL);

	if (!sco)
		return -ENOMEM;
	sco->dev = &pdev->dev;
	platform_set_drvdata(pdev, sco);
	return devm_snd_soc_register_component(&pdev->dev, &wcn3988_sco_component, &wcn3988_sco_dai, 1);
}

static const struct of_device_id wcn3988_sco_of_match[] = {
	{ .compatible = "qcom,wcn3988-sco" },
	{}
};
MODULE_DEVICE_TABLE(of, wcn3988_sco_of_match);

static struct platform_driver wcn3988_sco_driver = {
	.probe = wcn3988_sco_probe,
	.driver = {
		.name = "wcn3988-sco",
		.of_match_table = wcn3988_sco_of_match,
		.suppress_bind_attrs = true,
	},
};
module_platform_driver(wcn3988_sco_driver);

MODULE_DESCRIPTION("WCN3988 Bluetooth SCO over SLIMbus");
MODULE_LICENSE("GPL");
