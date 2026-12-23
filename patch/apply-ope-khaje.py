# SPDX-License-Identifier: GPL-2.0-only
"""The camera's offline processing engine (OPE): a memory-to-memory ISP, raw Bayer in, YUV out.

  python3 apply-ope-khaje.py <tree>     tree: the kernel source (lts/fetch-kernel.sh passes it)

6.18 has no OPE driver. patch/ope/ holds the sources of two origins, unedited:

  core.c params.c params.h pipeline.c pipeline.h Kconfig Makefile camss-config.h
      "media: qcom: camss: CAMSS Offline Processing Engine support", v14, Loic Poulain, linux-media,
      message ID 20261106-camss-isp-ope-v14-0-49c426cd2715@oss.qualcomm.com (GPL-2.0-only)
  v4l2-isp.c media-v4l2-isp.h uapi-v4l2-isp.h
      the V4L2 ISP parameter buffers the driver takes, from Linux 7.4 (GPL-2.0-or-later)

split.h (GPL-2.0-only) is this port's own: how a scaled frame is cut into stripes.

The script puts them at their places in the tree, hooks them into Kconfig and the Makefiles and adds the
parameter buffers' format (V4L2_META_FMT_QCOM_ISP_PARAMS). It changes in the driver:

- the subdevice pad operations lose the client_info argument, which 6.18's do not have
- qcom,khaje-camss-ope. Khaje's OPE has the registers of the qcm2290 one the driver is for (stock
  ope_hw_100.h), its clocks differ in what they may run at: the stock kernel pairs the 200 MHz core clock
  with 150 MHz on the camera AXI and 171.4 MHz on the OPE AHB, and 300 MHz AXI with a nominal VDD_CX. The
  AXI clock also carries the raw streams of camss. On khaje the two bus clocks go to the stock rates only
  while a frame stream runs, after the VDD_CX vote, and back before the vote is dropped or the driver
  unbound; the core clock runs at 200 MHz or more with them and goes back to 19.2 MHz after them. Elsewhere the driver keeps 300 MHz AXI from its probe on.
- an unbind leaves runtime PM disabled once and not twice, so that the driver can be bound again
- the stripes come from split.h. The driver cuts the input into equal stripes and then searches for a scale at
  which their rounded outputs add up to the output width: the picture comes out stretched, up to a stripe's
  rounding error per stripe, and loses its right edge (2592 to 648: 1.2 %). split.h keeps the scale and
  moves the cuts to where input and output positions meet. Where a scale has no such places in reach, a
  stripe starts up to 4 input pixels early and the horizontal scalers start at that offset. Their phase
  resolution comes from the scale too, so that it is the same in every stripe.
- the module parameter "armed" (/sys/module/qcom_camss_ope/parameters/armed), off by default: at
  boot the driver binds without touching the hardware, and /dev/video0 and /dev/media0 stay camss's
  whatever the probe order. With it on, an unbind and a bind of 5c42000.isp bring the OPE up.
- the driver's debug messages can be switched on in /proc/dynamic_debug/control with only
  DYNAMIC_DEBUG_CORE in the kernel
Running it again changes nothing; an edited source is copied again.
"""
import os

from tf2patch import edit, tree

R = tree('apply-ope-khaje.py')
SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'ope')
OPE = 'drivers/media/platform/qcom/camss/ope/'
CORE = 'drivers/media/v4l2-core/'

COPIES = {
    'Kconfig': OPE + 'Kconfig',
    'Makefile': OPE + 'Makefile',
    'params.c': OPE + 'params.c',
    'params.h': OPE + 'params.h',
    'pipeline.c': OPE + 'pipeline.c',
    'pipeline.h': OPE + 'pipeline.h',
    'core.c': OPE + 'core.c',
    'split.h': OPE + 'split.h',
    'camss-config.h': 'include/uapi/linux/media/qcom/camss-config.h',
    'uapi-v4l2-isp.h': 'include/uapi/linux/media/v4l2-isp.h',
    'media-v4l2-isp.h': 'include/media/v4l2-isp.h',
    'v4l2-isp.c': CORE + 'v4l2-isp.c',
}

# file: (start, end, new): the text from start up to end is replaced
CUTS = {'core.c': (
    ('static unsigned int ope_split_stripes(', 'static unsigned int ope_calc_v_scale(', ''),
    ('	height = crop->height;\n', '	v_scale = ope_calc_v_scale(', '''	height = crop->height;
	v4l_bound_align_image(&width, OPE_STRIPE_MIN_W, OPE_MAX_W, 0,
			      &height, OPE_STRIPE_MIN_H, OPE_STRIPE_MAX_H, OPE_ALIGN_H, 0);

	num_stripes = ope_split(crop->width, compose->width, max(2u, 1u << fi->fmt->align), c_hsub,
				OPE_STRIPE_MIN_W, OPE_STRIPE_MAX_W, spans, OPE_MAX_STRIPE);
	if (!num_stripes) {
		ret = -ERANGE;
		goto out;
	}

	h_scale = DS_Q21(crop->width, compose->width);
'''),
    ('	x_out = x_out_c = 0;\n', '	for (unsigned int i = 0; i < num_stripes; i++) {\n', ''),
    ('		/* Last-stripe adjustment: compute', '		ope_gen_stripe_chroma_dsc(ctx, stripe);\n', ''),
    ('		x_out += stripe->dsc', '		/* Width in bytes for the fetch engine */\n', ''),
    ('	if (x_out != compose->width ||', 'out:\n	v4l2_subdev_unlock_state(sd_state);\n', ''),
)}

# file: (old, new, how often old occurs)
EDITS = {'core.c': (
    ('#include "pipeline.h"\n', '#include "pipeline.h"\n#include "split.h"\n', 1),
    ('	u32 phase_step_h;\n', '	u32 phase_init_h;\n	u32 phase_step_h;\n', 1),
    ('			       unsigned int h_scale, unsigned int v_scale)\n',
     '			       const struct ope_span *span, unsigned int h_scale, unsigned int v_scale)\n', 1),
    ('''	unsigned int sw = stripe->src.width;
	unsigned int sw_c = stripe->dsc[OPE_DS_C_PRE].output_width;
''', '''	unsigned int c_hsub = ctx->fmt_out.fmt->c_hsub;
''', 1),
    ('''	dsc_c->phase_step_h = dsc_y->phase_step_h = h_scale;
''', '''	dsc_y->phase_init_h = span->phase;
	dsc_c->phase_init_h = span->phase / c_hsub;
	dsc_c->phase_step_h = dsc_y->phase_step_h = h_scale;
''', 1),
    ('	dsc_y->output_width  = DS_OUTPUT_PIX(sw, 0, h_scale);\n', '	dsc_y->output_width  = span->dst_w;\n', 1),
    ('	dsc_c->output_width  = DS_OUTPUT_PIX(sw_c, 0, h_scale);\n', '	dsc_c->output_width  = span->dst_w / c_hsub;\n', 1),
    ('	unsigned int h_scale, v_scale, num_stripes, x_out, x_out_c;\n',
     '	unsigned int h_scale, v_scale, num_stripes, width = OPE_STRIPE_MAX_W;\n', 1),
    ('	unsigned int widths[OPE_MAX_STRIPE];\n', '	struct ope_span spans[OPE_MAX_STRIPE];\n', 1),
    ('		stripe->src.addr = src;\n		stripe->src.width = widths[i];\n',
     '		stripe->src.addr = src + spans[i].src_x * fi->fmt->depth / 8;\n		stripe->src.width = spans[i].src_w;\n', 1),
    ('		src += stripe->src.width * fi->fmt->depth / 8;\n\n', '', 1),
    ('		ope_gen_stripe_dsc(ctx, stripe, h_scale, v_scale);\n',
     '		ope_gen_stripe_dsc(ctx, stripe, &spans[i], h_scale, v_scale);\n', 1),
    ('''				DS_RESOLUTION(dsc->input_width,
					      dsc->output_width) << 30;
''', '''				DS_RESOLUTION(dsc->phase_step_h & GENMASK(29, 0),
					      1U << 21) << 30;
''', 1),
    ('''		ope_write_pp(ope, OPE_PP_DOWNSCALE_MN_DS_MN_V_CFG(base),
''', '''		ope_write_pp(ope, OPE_PP_DOWNSCALE_MN_DS_MN_H_PHASE_CFG(base),
			     dsc->phase_init_h);
		ope_write_pp(ope, OPE_PP_DOWNSCALE_MN_DS_MN_V_CFG(base),
''', 1),
    ('''		dev_dbg(ope->dev, "DS[%d] cfg=0x%x in=%ux%u out=%ux%u\\n",
			i, cfg, dsc->input_width, dsc->input_height,
			dsc->output_width, dsc->output_height);
''', '''		dev_dbg(ope->dev, "DS[%d] cfg=0x%x in=%ux%u out=%ux%u phase=%u\\n",
			i, cfg, dsc->input_width, dsc->input_height,
			dsc->output_width, dsc->output_height, dsc->phase_init_h);
''', 1),
    ('			    const struct v4l2_subdev_client_info *info,\n', '', 2),
    ('				  const struct v4l2_subdev_client_info *info,\n', '', 2),
    ('''#define OPE_AXI_CLK_RATE	(300 * HZ_PER_MHZ)
''', '''#define OPE_AXI_CLK_RATE	(300 * HZ_PER_MHZ)

/* Bus clock rates that need the VDD_CX vote of a running stream; without them the AXI rate is fixed */
struct ope_bus_rates {
	unsigned long		axi;
	unsigned long		iface;
	unsigned long		min_core;	/* the lowest core rate whose vote covers them */
};

/* the stock kernel's rates at its lowest OPE level (200 MHz core clock) */
static const struct ope_bus_rates ope_khaje_bus_rates = {
	.axi	= 150 * HZ_PER_MHZ,
	.iface	= 171428571,
	.min_core = 200 * HZ_PER_MHZ,
};
''', 1),
    ('''	struct clk_bulk_data	*clks;
	int			nclks;
''', '''	struct clk_bulk_data	*clks;
	int			nclks;

	/* Bus clocks that follow the streams, protected by mutex */
	const struct ope_bus_rates *bus_rates;
	struct ope_bus_rates	idle_rates;
	struct clk		*axi_clk;
	struct clk		*iface_clk;
	bool			bus_raised;
''', 1),
    ('''static void ope_adjust_power(struct ope_dev *ope)
{
''', '''static void ope_raise_bus(struct ope_dev *ope)
{
	int ret;

	if (!ope->bus_rates || ope->bus_raised)
		return;

	ope->bus_raised = true;

	/* The AXI clock is shared with the raw streams: never slow it down */
	if (ope->idle_rates.axi < ope->bus_rates->axi) {
		ret = clk_set_rate(ope->axi_clk, ope->bus_rates->axi);
		if (ret)
			dev_warn(ope->dev, "Failed to raise the AXI clock: %d\\n", ret);
	}

	ret = clk_set_rate(ope->iface_clk, ope->bus_rates->iface);
	if (ret)
		dev_warn(ope->dev, "Failed to raise the AHB clock: %d\\n", ret);
}

static void ope_lower_clocks(struct ope_dev *ope)
{
	unsigned long core_rate = 0;
	struct dev_pm_opp *opp;
	int ret;

	if (!ope->bus_rates || !ope->bus_raised)
		return;

	/* The bus clocks first: the lowest OPP comes with a lower vote */
	ret = clk_set_rate(ope->iface_clk, ope->idle_rates.iface);
	if (ret)
		dev_warn(ope->dev, "Failed to lower the AHB clock: %d\\n", ret);
	if (ope->idle_rates.axi < ope->bus_rates->axi) {
		ret = clk_set_rate(ope->axi_clk, ope->idle_rates.axi);
		if (ret)
			dev_warn(ope->dev, "Failed to lower the AXI clock: %d\\n", ret);
	}
	ope->bus_raised = false;

	opp = dev_pm_opp_find_freq_ceil(ope->dev, &core_rate);
	if (!IS_ERR(opp)) {
		dev_pm_opp_put(opp);
		ret = dev_pm_opp_set_rate(ope->dev, core_rate);
		if (ret)
			dev_warn(ope->dev, "Failed to lower the core clock: %d\\n", ret);
	}
}

static void ope_adjust_power(struct ope_dev *ope)
{
''', 1),
    ('''static int ope_init_power(struct ope_dev *ope)
''', '''/* ope_unregister() leaves runtime PM disabled; disabling it twice would keep it off after the next bind */
static void ope_disable_runtime_pm(void *dev)
{
	if (pm_runtime_enabled(dev))
		pm_runtime_disable(dev);
}

static int ope_init_power(struct ope_dev *ope)
''', 1),
    ('''	ret = devm_pm_runtime_enable(dev);
''', '''	pm_runtime_enable(dev);
	ret = devm_add_action_or_reset(dev, ope_disable_runtime_pm, dev);
''', 1),
    ('''	/* Keep the rate at zero when idle, so that the OPP vote is released */
	if (pixclk) {
''', '''	if (pixclk && ope->bus_rates)
		pixclk = max(pixclk, ope->bus_rates->min_core);

	/* Keep the rate at zero when idle, so that the OPP vote is released */
	if (pixclk) {
''', 1),
    ('''	ope_sched_pause(ope);
	ope_flush_hw(ope);

	ret = pm_runtime_force_suspend(ope->dev);
''', '''	ope_sched_pause(ope);
	ope_flush_hw(ope);

	/* The suspend can release the power domain that holds the VDD_CX vote */
	scoped_guard(mutex, &ope->mutex)
		ope_lower_clocks(ope);

	ret = pm_runtime_force_suspend(ope->dev);
''', 1),
    ('''		cpu_latency_qos_update_request(&ope->qos_req, PM_QOS_DEFAULT_VALUE);
		v4l2_device_unregister(&ope->v4l2_dev);
''', '''		cpu_latency_qos_update_request(&ope->qos_req, PM_QOS_DEFAULT_VALUE);
		/* For a stream started meanwhile: it cannot do it once the device is gone */
		ope_lower_clocks(ope);
		dev_pm_opp_set_rate(ope->dev, 0);
		v4l2_device_unregister(&ope->v4l2_dev);
''', 1),
    ('''	ret = dev_pm_opp_set_rate(ope->dev, pixclk);
	if (ret)
		dev_warn(ope->dev, "Failed to set OPP rate: %d\\n", ret);
''', '''	if (!pixclk)
		ope_lower_clocks(ope);

	ret = dev_pm_opp_set_rate(ope->dev, pixclk);
	if (ret)
		dev_warn(ope->dev, "Failed to set OPP rate: %d\\n", ret);
	else if (pixclk)
		ope_raise_bus(ope);
''', 1),
    ('''	ret = clk_set_rate(axi_clk, OPE_AXI_CLK_RATE);
	if (ret)
		return dev_err_probe(dev, ret, "failed to set AXI clock rate\\n");
''', '''	ope->bus_rates = of_device_get_match_data(dev);
	if (ope->bus_rates) {
		ope->axi_clk = axi_clk;
		ope->iface_clk = devm_clk_get(dev, "iface");
		if (IS_ERR(ope->iface_clk))
			return dev_err_probe(dev, PTR_ERR(ope->iface_clk), "failed to get AHB clock\\n");
		ope->idle_rates.axi = clk_get_rate(ope->axi_clk);
		ope->idle_rates.iface = clk_get_rate(ope->iface_clk);
	} else {
		ret = clk_set_rate(axi_clk, OPE_AXI_CLK_RATE);
		if (ret)
			return dev_err_probe(dev, ret, "failed to set AXI clock rate\\n");
	}
''', 1),
    ('''	{ .compatible = "qcom,qcm2290-camss-ope" },
''', '''	{ .compatible = "qcom,qcm2290-camss-ope" },
	{ .compatible = "qcom,khaje-camss-ope", .data = &ope_khaje_bus_rates },
''', 1),
    ('''static int ope_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	struct ope_dev *ope;
	int ret, irq;

''', '''static bool armed;
module_param(armed, bool, 0644);
MODULE_PARM_DESC(armed, "Touch the hardware when the driver binds (default: no)");

static int ope_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	struct ope_dev *ope;
	int ret, irq;

	/* Bound without drvdata: a failed probe would hold back the sync_state of the OPE's suppliers */
	if (!armed)
		return 0;

''', 1),
    ('''	struct ope_dev *ope = platform_get_drvdata(pdev);

	disable_irq(ope->irq);
''', '''	struct ope_dev *ope = platform_get_drvdata(pdev);

	if (!ope)
		return;

	disable_irq(ope->irq);
''', 1),
    ('''	int ret;

	ret = pm_runtime_force_suspend(dev);
''', '''	int ret;

	if (!ope)
		return 0;

	ret = pm_runtime_force_suspend(dev);
''', 1),
    ('''	int ret;

	ret = pm_runtime_force_resume(dev);
''', '''	int ret;

	if (!ope)
		return 0;

	ret = pm_runtime_force_resume(dev);
''', 1),
), 'Makefile': (
    ('obj-$(CONFIG_VIDEO_QCOM_CAMSS_OPE) += qcom-camss-ope.o\n',
     'obj-$(CONFIG_VIDEO_QCOM_CAMSS_OPE) += qcom-camss-ope.o\n\nccflags-$(CONFIG_DYNAMIC_DEBUG_CORE) += -DDYNAMIC_DEBUG_MODULE\n', 1),
)}

for name, path in COPIES.items():
    with open(os.path.join(SRC, name)) as f:
        text = f.read()
    for start, end, new in CUTS.get(name, ()):
        assert text.count(start) == 1, start
        a = text.index(start)
        text = text[:a] + new + text[text.index(end, a):]
    for old, new, count in EDITS.get(name, ()):
        assert text.count(old) == count, old
        text = text.replace(old, new)
    dst = R + path
    # only when it differs: an unchanged copy keeps make from rebuilding it
    if not os.path.exists(dst) or open(dst).read() != text:
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(dst, 'w') as f:
            f.write(text)

FMT = 'V4L2_META_FMT_QCOM_ISP_PARAMS'
A = '#define V4L2_META_FMT_RPI_FE_STATS	v4l2_fourcc(\'R\', \'P\', \'F\', \'S\') /* PiSP FE stats */\n'
edit(R + 'include/uapi/linux/videodev2.h', A, A + f'''
/* Vendor specific - used for Qualcomm CAMSS ISP */
#define {FMT}	v4l2_fourcc('Q', 'C', 'I', 'P') /* Qualcomm CAMSS ISP Parameters */
''', FMT)
A = '	case V4L2_META_FMT_C3ISP_STATS:		descr = "Amlogic C3 ISP Statistics"; break;\n'
edit(R + CORE + 'v4l2-ioctl.c', A, A + f'	case {FMT}:	descr = "Qualcomm CAMSS ISP Parameters"; break;\n', FMT)

A = '# Used by drivers that need v4l2-vp9.ko\nconfig V4L2_VP9\n'
edit(R + CORE + 'Kconfig', A, 'config V4L2_ISP\n	tristate\n	depends on VIDEOBUF2_CORE\n\n' + A, 'config V4L2_ISP\n')
A = 'obj-$(CONFIG_V4L2_JPEG_HELPER) += v4l2-jpeg.o\n'
edit(R + CORE + 'Makefile', A, 'obj-$(CONFIG_V4L2_ISP) += v4l2-isp.o\n' + A, 'CONFIG_V4L2_ISP')

A = '	select VIDEOBUF2_DMA_SG\n	select V4L2_FWNODE\n'
edit(R + 'drivers/media/platform/qcom/camss/Kconfig', A,
     A + '\nsource "drivers/media/platform/qcom/camss/ope/Kconfig"\n', 'camss/ope/Kconfig')
A = 'obj-$(CONFIG_VIDEO_QCOM_CAMSS) += qcom-camss.o\n'
edit(R + 'drivers/media/platform/qcom/camss/Makefile', A, A + '\nobj-$(CONFIG_VIDEO_QCOM_CAMSS_OPE) += ope/\n',
     'CONFIG_VIDEO_QCOM_CAMSS_OPE')
print('camss ope: driver, v4l2-isp and the parameter format, qcom,khaje-camss-ope')
