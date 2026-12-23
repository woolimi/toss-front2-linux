// SPDX-License-Identifier: GPL-2.0-only
/*
 * KD070D76 7" 800x1280 MIPI DSI video mode panel of the Toss Front 2.
 *
 * The controller runs from its OTP settings: the stock panel description
 * (qcom,mdss_dsi_kd070d76_720p_video) sends only exit sleep and display on,
 * and display off and enter sleep to turn it off. Power-up follows the stock
 * DT: vddio (1.8 V) and vdd (2.8 V) with 20 ms each, the 5 V boost, the reset
 * sequence high 10 ms, low 10 ms, high 10 ms with the DSI lanes already in
 * LP-11 (qcom,mdss-dsi-lp11-init), then the on commands in LP mode. The off
 * commands go in HS mode.
 */

#include <linux/delay.h>
#include <linux/gpio/consumer.h>
#include <linux/mod_devicetable.h>
#include <linux/module.h>
#include <linux/regulator/consumer.h>

#include <video/mipi_display.h>

#include <drm/drm_mipi_dsi.h>
#include <drm/drm_modes.h>
#include <drm/drm_panel.h>

struct kd070d76 {
	struct drm_panel panel;
	struct mipi_dsi_device *dsi;
	struct regulator_bulk_data *supplies;
	struct gpio_desc *reset_gpio;
	struct gpio_desc *boost_gpio;
};

static const struct regulator_bulk_data kd070d76_supplies[] = {
	{ .supply = "vddio" },
	{ .supply = "vdd" },
};

static inline struct kd070d76 *to_kd070d76(struct drm_panel *panel)
{
	return container_of(panel, struct kd070d76, panel);
}

static int kd070d76_prepare(struct drm_panel *panel)
{
	struct kd070d76 *ctx = to_kd070d76(panel);
	struct mipi_dsi_multi_context dsi_ctx = { .dsi = ctx->dsi };
	struct device *dev = &ctx->dsi->dev;
	int ret;

	/* stock qcom,supply-post-on-sleep: 20 ms after each supply */
	ret = regulator_enable(ctx->supplies[0].consumer);
	if (ret) {
		dev_err(dev, "failed to enable vddio: %d\n", ret);
		return ret;
	}
	msleep(20);

	ret = regulator_enable(ctx->supplies[1].consumer);
	if (ret) {
		dev_err(dev, "failed to enable vdd: %d\n", ret);
		goto err_vddio;
	}
	msleep(20);

	gpiod_set_value_cansleep(ctx->boost_gpio, 1);

	/* stock qcom,mdss-dsi-reset-sequence: line high 10 ms, low 10 ms, high 10 ms */
	gpiod_set_value_cansleep(ctx->reset_gpio, 0);
	usleep_range(10000, 11000);
	gpiod_set_value_cansleep(ctx->reset_gpio, 1);
	usleep_range(10000, 11000);
	gpiod_set_value_cansleep(ctx->reset_gpio, 0);
	usleep_range(10000, 11000);

	/* stock on commands in LP mode, sent before the DPU starts the video stream */
	ctx->dsi->mode_flags |= MIPI_DSI_MODE_LPM;
	mipi_dsi_dcs_exit_sleep_mode_multi(&dsi_ctx);
	mipi_dsi_msleep(&dsi_ctx, 120);
	mipi_dsi_dcs_set_display_on_multi(&dsi_ctx);
	mipi_dsi_msleep(&dsi_ctx, 20);
	if (dsi_ctx.accum_err) {
		ret = dsi_ctx.accum_err;
		goto err_reset;
	}

	return 0;

err_reset:
	gpiod_set_value_cansleep(ctx->reset_gpio, 1);
	gpiod_set_value_cansleep(ctx->boost_gpio, 0);
	regulator_disable(ctx->supplies[1].consumer);
err_vddio:
	regulator_disable(ctx->supplies[0].consumer);
	return ret;
}

/*
 * The off commands go out while the video stream still runs: the host sends them after a frame ends.
 * Once the DPU has stopped the stream (unprepare) no frame ends and the host would wait for one.
 */
static int kd070d76_disable(struct drm_panel *panel)
{
	struct kd070d76 *ctx = to_kd070d76(panel);
	struct mipi_dsi_multi_context dsi_ctx = { .dsi = ctx->dsi };

	/* stock qcom,mdss-dsi-off-command-state: dsi_hs_mode */
	ctx->dsi->mode_flags &= ~MIPI_DSI_MODE_LPM;
	mipi_dsi_dcs_set_display_off_multi(&dsi_ctx);
	mipi_dsi_msleep(&dsi_ctx, 50);
	mipi_dsi_dcs_enter_sleep_mode_multi(&dsi_ctx);
	mipi_dsi_msleep(&dsi_ctx, 120);
	ctx->dsi->mode_flags |= MIPI_DSI_MODE_LPM;

	return dsi_ctx.accum_err;
}

static int kd070d76_unprepare(struct drm_panel *panel)
{
	struct kd070d76 *ctx = to_kd070d76(panel);

	gpiod_set_value_cansleep(ctx->reset_gpio, 1);
	gpiod_set_value_cansleep(ctx->boost_gpio, 0);
	regulator_disable(ctx->supplies[1].consumer);
	regulator_disable(ctx->supplies[0].consumer);

	return 0;
}

/* stock timing@0: hfp 280, hbp 16, hsync 16, vfp 30, vbp 16, vsync 4, 60 Hz */
static const struct drm_display_mode kd070d76_mode = {
	.clock = (800 + 280 + 16 + 16) * (1280 + 30 + 4 + 16) * 60 / 1000,
	.hdisplay = 800,
	.hsync_start = 800 + 280,
	.hsync_end = 800 + 280 + 16,
	.htotal = 800 + 280 + 16 + 16,
	.vdisplay = 1280,
	.vsync_start = 1280 + 30,
	.vsync_end = 1280 + 30 + 4,
	.vtotal = 1280 + 30 + 4 + 16,
	/* 7" diagonal at 800:1280 */
	.width_mm = 94,
	.height_mm = 151,
	.type = DRM_MODE_TYPE_DRIVER | DRM_MODE_TYPE_PREFERRED,
};

static int kd070d76_get_modes(struct drm_panel *panel, struct drm_connector *connector)
{
	struct drm_display_mode *mode;

	mode = drm_mode_duplicate(connector->dev, &kd070d76_mode);
	if (!mode)
		return -ENOMEM;

	drm_mode_set_name(mode);
	connector->display_info.width_mm = mode->width_mm;
	connector->display_info.height_mm = mode->height_mm;
	drm_mode_probed_add(connector, mode);

	return 1;
}

static const struct drm_panel_funcs kd070d76_panel_funcs = {
	.prepare = kd070d76_prepare,
	.disable = kd070d76_disable,
	.unprepare = kd070d76_unprepare,
	.get_modes = kd070d76_get_modes,
};

static int kd070d76_probe(struct mipi_dsi_device *dsi)
{
	struct device *dev = &dsi->dev;
	struct kd070d76 *ctx;
	int ret;

	ctx = devm_drm_panel_alloc(dev, struct kd070d76, panel, &kd070d76_panel_funcs,
				   DRM_MODE_CONNECTOR_DSI);
	if (IS_ERR(ctx))
		return PTR_ERR(ctx);

	ret = devm_regulator_bulk_get_const(dev, ARRAY_SIZE(kd070d76_supplies),
					    kd070d76_supplies, &ctx->supplies);
	if (ret)
		return dev_err_probe(dev, ret, "failed to get regulators\n");

	/* the bootloader leaves the panel running: keep reset released and the boost on */
	ctx->reset_gpio = devm_gpiod_get(dev, "reset", GPIOD_OUT_LOW);
	if (IS_ERR(ctx->reset_gpio))
		return dev_err_probe(dev, PTR_ERR(ctx->reset_gpio), "failed to get reset gpio\n");

	ctx->boost_gpio = devm_gpiod_get(dev, "boost", GPIOD_OUT_HIGH);
	if (IS_ERR(ctx->boost_gpio))
		return dev_err_probe(dev, PTR_ERR(ctx->boost_gpio), "failed to get boost gpio\n");

	ctx->dsi = dsi;
	mipi_dsi_set_drvdata(dsi, ctx);

	dsi->lanes = 4;
	dsi->format = MIPI_DSI_FMT_RGB888;
	/* non-burst with sync pulses (and HSE), LP during HFP: the stock video host settings */
	dsi->mode_flags = MIPI_DSI_MODE_VIDEO | MIPI_DSI_MODE_VIDEO_SYNC_PULSE |
			  MIPI_DSI_MODE_VIDEO_HSE | MIPI_DSI_MODE_VIDEO_NO_HFP |
			  MIPI_DSI_MODE_LPM;

	ctx->panel.prepare_prev_first = true;

	ret = drm_panel_of_backlight(&ctx->panel);
	if (ret)
		return dev_err_probe(dev, ret, "failed to get backlight\n");

	drm_panel_add(&ctx->panel);

	ret = mipi_dsi_attach(dsi);
	if (ret) {
		drm_panel_remove(&ctx->panel);
		return dev_err_probe(dev, ret, "failed to attach to DSI host\n");
	}

	return 0;
}

static void kd070d76_remove(struct mipi_dsi_device *dsi)
{
	struct kd070d76 *ctx = mipi_dsi_get_drvdata(dsi);
	int ret;

	ret = mipi_dsi_detach(dsi);
	if (ret < 0)
		dev_err(&dsi->dev, "failed to detach from DSI host: %d\n", ret);

	drm_panel_remove(&ctx->panel);
}

static const struct of_device_id kd070d76_of_match[] = {
	{ .compatible = "toss,kd070d76" },
	{ /* sentinel */ }
};
MODULE_DEVICE_TABLE(of, kd070d76_of_match);

static struct mipi_dsi_driver kd070d76_driver = {
	.driver = {
		.name = "panel-kd070d76",
		.of_match_table = kd070d76_of_match,
	},
	.probe = kd070d76_probe,
	.remove = kd070d76_remove,
};
module_mipi_dsi_driver(kd070d76_driver);

MODULE_DESCRIPTION("DRM driver for the KD070D76 panel of the Toss Front 2");
MODULE_LICENSE("GPL");
