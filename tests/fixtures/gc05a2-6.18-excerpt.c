// SPDX-License-Identifier: GPL-2.0
/*
 * Driver for GalaxyCore gc05a2 image sensor
 *
 * Copyright 2024 MediaTek
 *
 * Zhi Mao <zhi.mao@mediatek.com>
 */
#include <linux/array_size.h>
#include <linux/bits.h>
#include <linux/clk.h>
#include <linux/container_of.h>
#include <linux/delay.h>
#include <linux/device.h>
#include <linux/err.h>
#include <linux/gpio/consumer.h>
#include <linux/math64.h>
#include <linux/mod_devicetable.h>
#include <linux/pm_runtime.h>
#include <linux/property.h>
#include <linux/regulator/consumer.h>
#include <linux/types.h>
#include <linux/units.h>

#include <media/v4l2-cci.h>
#include <media/v4l2-ctrls.h>
#include <media/v4l2-fwnode.h>
#include <media/v4l2-subdev.h>

#define GC05A2_REG_TEST_PATTERN_EN CCI_REG8(0x008c)
#define GC05A2_REG_TEST_PATTERN_IDX CCI_REG8(0x008d)
#define GC05A2_TEST_PATTERN_EN 0x01

#define GC05A2_STREAMING_REG CCI_REG8(0x0100)

#define GC05A2_FLIP_REG CCI_REG8(0x0101)
#define GC05A2_FLIP_H_MASK BIT(0)
#define GC05A2_FLIP_V_MASK BIT(1)

#define GC05A2_EXP_REG CCI_REG16(0x0202)
#define GC05A2_EXP_MARGIN 16
#define GC05A2_EXP_MIN 4
#define GC05A2_EXP_STEP 1

#define GC05A2_AGAIN_REG CCI_REG16(0x0204)
#define GC05A2_AGAIN_MIN 1024
#define GC05A2_AGAIN_MAX (1024 * 16)
#define GC05A2_AGAIN_STEP 1

#define GC05A2_FRAME_LENGTH_REG CCI_REG16(0x0340)
#define GC05A2_VTS_MAX 0xffff

#define GC05A2_REG_CHIP_ID CCI_REG16(0x03f0)
#define GC05A2_CHIP_ID 0x05a2

#define GC05A2_NATIVE_WIDTH 2592
#define GC05A2_NATIVE_HEIGHT 1944

#define GC05A2_DEFAULT_CLK_FREQ (24 * HZ_PER_MHZ)
#define GC05A2_MBUS_CODE MEDIA_BUS_FMT_SGRBG10_1X10
#define GC05A2_DATA_LANES 2
#define GC05A2_RGB_DEPTH 10
#define GC05A2_SLEEP_US  (2 * USEC_PER_MSEC)

static const char *const gc05a2_test_pattern_menu[] = {
	"No Pattern",  "Fade_to_gray_Color Bar", "Color Bar",
	"PN9",	       "Horizontal_gradient",    "Checkboard Pattern",
	"Slant",       "Resolution",	         "Solid Black",
	"Solid White",
};

static const s64 gc05a2_link_freq_menu_items[] = {
	(448 * HZ_PER_MHZ),
	(224 * HZ_PER_MHZ),
};

static const char *const gc05a2_supply_name[] = {
	"avdd",
	"dvdd",
	"dovdd",
};

struct gc05a2 {
	struct device *dev;
	struct v4l2_subdev sd;
	struct media_pad pad;

	struct clk *xclk;
	struct regulator_bulk_data supplies[ARRAY_SIZE(gc05a2_supply_name)];
	struct gpio_desc *reset_gpio;

	struct v4l2_ctrl_handler ctrls;
	struct v4l2_ctrl *pixel_rate;
	struct v4l2_ctrl *link_freq;
	struct v4l2_ctrl *exposure;
	struct v4l2_ctrl *vblank;
	struct v4l2_ctrl *hblank;
	struct v4l2_ctrl *hflip;
	struct v4l2_ctrl *vflip;

	struct regmap *regmap;
	unsigned long link_freq_bitmap;

	/* True if the device has been identified */
	bool identified;
	const struct gc05a2_mode *cur_mode;
};

/* ... */

static int gc05a2_power_on(struct device *dev)
{
	struct v4l2_subdev *sd = dev_get_drvdata(dev);
	struct gc05a2 *gc05a2 = to_gc05a2(sd);
	int ret;

	ret = regulator_bulk_enable(ARRAY_SIZE(gc05a2_supply_name),
				    gc05a2->supplies);
	if (ret < 0) {
		dev_err(gc05a2->dev, "failed to enable regulators: %d\n", ret);
		return ret;
	}

	ret = clk_prepare_enable(gc05a2->xclk);
	if (ret < 0) {
		regulator_bulk_disable(ARRAY_SIZE(gc05a2_supply_name),
				       gc05a2->supplies);
		dev_err(gc05a2->dev, "clk prepare enable failed\n");
		return ret;
	}

	fsleep(GC05A2_SLEEP_US);

	gpiod_set_value_cansleep(gc05a2->reset_gpio, 0);
	fsleep(GC05A2_SLEEP_US);

	return 0;
}

static int gc05a2_power_off(struct device *dev)
{
	struct v4l2_subdev *sd = dev_get_drvdata(dev);
	struct gc05a2 *gc05a2 = to_gc05a2(sd);

	clk_disable_unprepare(gc05a2->xclk);
	gpiod_set_value_cansleep(gc05a2->reset_gpio, 1);
	regulator_bulk_disable(ARRAY_SIZE(gc05a2_supply_name),
			       gc05a2->supplies);

	return 0;
}

/* ... */

static int gc05a2_identify_module(struct gc05a2 *gc05a2)
{
	u64 val;
	int ret;

	if (gc05a2->identified)
		return 0;

	ret = cci_read(gc05a2->regmap, GC05A2_REG_CHIP_ID, &val, NULL);
	if (ret)
		return ret;

	if (val != GC05A2_CHIP_ID) {
		dev_err(gc05a2->dev, "chip id mismatch: 0x%x!=0x%llx",
			GC05A2_CHIP_ID, val);
		return -ENXIO;
	}

	gc05a2->identified = true;

	return 0;
}
/* ... */

static int gc05a2_probe(struct i2c_client *client)
{
	struct device *dev = &client->dev;
	struct gc05a2 *gc05a2;
	int ret;

	gc05a2 = devm_kzalloc(dev, sizeof(*gc05a2), GFP_KERNEL);
	if (!gc05a2)
		return -ENOMEM;

	gc05a2->dev = dev;

	ret = gc05a2_parse_fwnode(gc05a2);
	if (ret)
		return ret;

	gc05a2->regmap = devm_cci_regmap_init_i2c(client, 16);
	if (IS_ERR(gc05a2->regmap))
		return dev_err_probe(dev, PTR_ERR(gc05a2->regmap),
				     "failed to init CCI\n");

	gc05a2->xclk = devm_v4l2_sensor_clk_get_legacy(dev, NULL, true,
						       GC05A2_DEFAULT_CLK_FREQ);
	if (IS_ERR(gc05a2->xclk))
		return dev_err_probe(dev, PTR_ERR(gc05a2->xclk),
				     "failed to get xclk\n");

	ret = gc05a2_get_regulators(dev, gc05a2);
	if (ret < 0)
		return dev_err_probe(dev, ret,
				     "failed to get regulators\n");

	gc05a2->reset_gpio = devm_gpiod_get(dev, "reset", GPIOD_OUT_LOW);
	if (IS_ERR(gc05a2->reset_gpio))
		return dev_err_probe(dev, PTR_ERR(gc05a2->reset_gpio),
				     "failed to get gpio\n");

	v4l2_i2c_subdev_init(&gc05a2->sd, client, &gc05a2_subdev_ops);
	gc05a2->sd.internal_ops = &gc05a2_internal_ops;
	gc05a2->cur_mode = &gc05a2_modes[0];

	ret = gc05a2_init_controls(gc05a2);
	if (ret)
		return dev_err_probe(dev, ret,
				     "failed to init controls\n");

	gc05a2->sd.flags |= V4L2_SUBDEV_FL_HAS_DEVNODE;
	gc05a2->pad.flags = MEDIA_PAD_FL_SOURCE;
	gc05a2->sd.dev = &client->dev;
	gc05a2->sd.entity.function = MEDIA_ENT_F_CAM_SENSOR;

	ret = media_entity_pads_init(&gc05a2->sd.entity, 1, &gc05a2->pad);
	if (ret < 0) {
		dev_err_probe(dev, ret, "could not register media entity\n");
		goto err_v4l2_ctrl_handler_free;
	}

	gc05a2->sd.state_lock = gc05a2->ctrls.lock;
	ret = v4l2_subdev_init_finalize(&gc05a2->sd);
	if (ret < 0) {
		dev_err_probe(dev, ret, "v4l2 subdev init error\n");
		goto err_media_entity_cleanup;
	}

	pm_runtime_enable(gc05a2->dev);
	pm_runtime_set_autosuspend_delay(gc05a2->dev, 1000);
	pm_runtime_use_autosuspend(gc05a2->dev);
	pm_runtime_idle(gc05a2->dev);

	ret = v4l2_async_register_subdev_sensor(&gc05a2->sd);
	if (ret < 0) {
		dev_err_probe(dev, ret, "could not register v4l2 device\n");
		goto err_rpm;
	}

	return 0;

err_rpm:
	pm_runtime_disable(gc05a2->dev);
	v4l2_subdev_cleanup(&gc05a2->sd);

err_media_entity_cleanup:
	media_entity_cleanup(&gc05a2->sd.entity);

err_v4l2_ctrl_handler_free:
	v4l2_ctrl_handler_free(&gc05a2->ctrls);

	return ret;
}

