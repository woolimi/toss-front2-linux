/* SPDX-License-Identifier: GPL-2.0-only */
/* What patch/wcn3988-sco.c needs of the SLIMbus and ASoC headers, after slimbus-stubs.h. */
#define SNDRV_PCM_STREAM_CAPTURE	1
#define SNDRV_PCM_RATE_8000		1
#define SNDRV_PCM_RATE_16000		2
#define SNDRV_PCM_FMTBIT_S16_LE		4
#define GFP_KERNEL			0
#define SND_SOC_DAPM_INPUT(n)		{ n }
#define MODULE_DEVICE_TABLE(a, b)
#define MODULE_DESCRIPTION(s)
#define MODULE_LICENSE(s)
#define module_platform_driver(d)	EXPORT void *driver_of_the_module = &d
#define ARRAY_SIZE(a)			(sizeof(a) / sizeof((a)[0]))
#define msecs_to_jiffies(ms)		(ms)
#define time_after(a, b)		((long)((b) - (a)) < 0)
#define msleep(ms)			(jiffies += (ms))
#define devm_kzalloc(dev, size, gfp)	((void)(dev), calloc(1, size))
#include <stdlib.h>

struct slim_device { struct device dev; bool is_laddr_valid; };
struct slim_stream_runtime { int unused; };
struct slim_stream_config { unsigned int rate, bps, ch_count; unsigned int *chs; unsigned long port_mask; int direction; };
struct snd_pcm_substream { int unused; };
struct snd_pcm_hw_params { unsigned int rate; };
struct snd_soc_dai { void *data; };
struct snd_soc_dai_ops {
	int (*hw_params)(struct snd_pcm_substream *, struct snd_pcm_hw_params *, struct snd_soc_dai *);
	void (*shutdown)(struct snd_pcm_substream *, struct snd_soc_dai *);
	int (*get_channel_map)(const struct snd_soc_dai *, unsigned int *, unsigned int *, unsigned int *, unsigned int *);
};
struct snd_soc_pcm_stream { const char *stream_name; unsigned int channels_min, channels_max, rates; unsigned long formats; };
struct snd_soc_dai_driver { const char *name; struct snd_soc_pcm_stream capture; const struct snd_soc_dai_ops *ops; };
struct snd_soc_dapm_widget { const char *name; };
struct snd_soc_dapm_route { const char *sink, *control, *source; };
struct snd_soc_component_driver {
	const struct snd_soc_dapm_widget *dapm_widgets; int num_dapm_widgets;
	const struct snd_soc_dapm_route *dapm_routes; int num_dapm_routes;
	unsigned int idle_bias_on, use_pmdown_time, endianness;
};
struct platform_device { struct device dev; };
struct of_device_id { const char *compatible; };
struct platform_driver {
	int (*probe)(struct platform_device *);
	struct { const char *name; const struct of_device_id *of_match_table; bool suppress_bind_attrs; } driver;
};

static struct device bus;
static struct slim_device chip[2] = { { .dev = { .parent = &bus } }, { .dev = { .parent = &bus } } };
static struct slim_stream_runtime stream_one;
static struct device_node nodes[2];
static int slimbus_bus, wrong_read;
static u8 regs[0x1000];

#define platform_set_drvdata(p, d)	((p)->dev.data = (d))
#define snd_soc_dai_get_drvdata(d)	((d)->data)
#define params_rate(p)			((p)->rate)
#define to_slim_device(d)		((struct slim_device *)(d))
#define of_node_put(np)			((void)(np))

static int devm_snd_soc_register_component(struct device *dev, const struct snd_soc_component_driver *c,
					   struct snd_soc_dai_driver *dai, int n) { return 0; }
static struct device_node *of_parse_phandle(struct device_node *np, const char *prop, int i)
{
	return &nodes[!strcmp(prop, "slim-codec-dev")];
}
static struct device *bus_find_device_by_of_node(int *b, struct device_node *np)
{
	if (!bus_present || fails())
		return NULL;
	dev_refs++;
	return &chip[np - nodes].dev;
}
static void put_device(struct device *dev) { dev_refs--; }
static int pm_runtime_resume_and_get(struct device *dev)
{
	if (fails())
		return -EIO;
	pm_refs++;
	return 0;
}
static void pm_runtime_put_sync_suspend(struct device *dev) { pm_refs--; }
/* an address query that fails goes on failing until the caller gives up */
static int slim_get_logical_addr(struct slim_device *d)
{
	if (step + 1 == fail_at)
		return -ENXIO;
	step++;
	d->is_laddr_valid = true;
	return 0;
}
static int slim_writeb(struct slim_device *d, u32 reg, u8 val)
{
	if (fails())
		return -ETIMEDOUT;
	regs[reg] = val;
	return 0;
}
static int slim_readb(struct slim_device *d, u32 reg)
{
	return fails() ? (wrong_read ? regs[reg] ^ 1 : -ETIMEDOUT) : regs[reg];
}
static struct slim_stream_runtime *slim_stream_allocate(struct slim_device *d, const char *name)
{
	if (fails())
		return ERR_PTR(-ENOMEM);
	streams++;
	return &stream_one;
}
static int slim_stream_prepare(struct slim_stream_runtime *s, struct slim_stream_config *cfg) { return fails() ? -EIO : 0; }
static int slim_stream_enable(struct slim_stream_runtime *s) { return fails() ? -EIO : (channel_on = 1, 0); }
static int slim_stream_disable(struct slim_stream_runtime *s) { channel_on = 0; return 0; }
static int slim_stream_unprepare(struct slim_stream_runtime *s) { return 0; }
static int slim_stream_free(struct slim_stream_runtime *s) { streams--; return 0; }
