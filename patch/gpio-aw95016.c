// SPDX-License-Identifier: GPL-2.0-only
/*
 * Awinic AW95016 16-bit I2C GPIO expander.
 *
 * Register map from the AW95016QNR datasheet (V1.2, June 2023): input state P0DI/P1DI at 0x00/0x01,
 * output state P0DO/P1DO at 0x02/0x03, direction P0DIR/P1DIR at 0x06/0x07 (1 = output), chip ID at
 * 0x70 (reads 0x80; writing 0x00 there resets the registers). Lines 0-7 are port 0, 8-15 port 1.
 * After a reset every line is a high-impedance input, outputs are push-pull.
 *
 * GPIO only: the interrupt output, pull-ups, drive strength and open-drain mode are left at their
 * reset values. RESETN is an optional "reset" line; the chip ignores I2C while it is held low.
 */
#include <linux/bits.h>
#include <linux/delay.h>
#include <linux/err.h>
#include <linux/gpio/consumer.h>
#include <linux/gpio/regmap.h>
#include <linux/i2c.h>
#include <linux/mod_devicetable.h>
#include <linux/module.h>
#include <linux/regmap.h>

#define AW95016_P0DI		0x00
#define AW95016_P0DO		0x02
#define AW95016_P0DIR		0x06
#define AW95016_ID		0x70
#define AW95016_ID_VALUE	0x80
#define AW95016_NGPIO		16

static const struct regmap_config aw95016_regmap = {
	.reg_bits = 8,
	.val_bits = 8,
	.max_register = AW95016_ID,	/* no cache: reading the input state clears the interrupt latch */
};

static int aw95016_probe(struct i2c_client *client)
{
	struct gpio_regmap_config config = { };
	struct device *dev = &client->dev;
	struct gpio_desc *reset;
	struct regmap *regmap;
	unsigned int id;
	int ret;

	/* with a reset line, held in reset first, so the lines start from the reset state (all inputs) */
	reset = devm_gpiod_get_optional(dev, "reset", GPIOD_OUT_HIGH);
	if (IS_ERR(reset))
		return dev_err_probe(dev, PTR_ERR(reset), "failed to get reset gpio\n");
	if (reset) {
		fsleep(20);
		gpiod_set_value_cansleep(reset, 0);
		fsleep(20);	/* datasheet: registers are configurable 10 us after RESETN rises */
	}

	regmap = devm_regmap_init_i2c(client, &aw95016_regmap);
	if (IS_ERR(regmap))
		return dev_err_probe(dev, PTR_ERR(regmap), "failed to init regmap\n");

	ret = regmap_read(regmap, AW95016_ID, &id);
	if (ret)
		return dev_err_probe(dev, ret, "failed to read chip ID\n");
	if (id != AW95016_ID_VALUE)
		return dev_err_probe(dev, -ENODEV, "chip ID 0x%02x, expected 0x%02x\n",
				     id, AW95016_ID_VALUE);

	config.parent = dev;
	config.regmap = regmap;
	config.ngpio = AW95016_NGPIO;
	config.ngpio_per_reg = 8;
	config.reg_stride = 1;
	config.reg_dat_base = GPIO_REGMAP_ADDR(AW95016_P0DI);
	config.reg_set_base = GPIO_REGMAP_ADDR(AW95016_P0DO);
	config.reg_dir_out_base = GPIO_REGMAP_ADDR(AW95016_P0DIR);

	return PTR_ERR_OR_ZERO(devm_gpio_regmap_register(dev, &config));
}

static const struct of_device_id aw95016_of_match[] = {
	{ .compatible = "awinic,aw95016" },
	{ }
};
MODULE_DEVICE_TABLE(of, aw95016_of_match);

static const struct i2c_device_id aw95016_id[] = {
	{ "aw95016" },
	{ }
};
MODULE_DEVICE_TABLE(i2c, aw95016_id);

static struct i2c_driver aw95016_driver = {
	.driver = {
		.name = "gpio-aw95016",
		.of_match_table = aw95016_of_match,
	},
	.probe = aw95016_probe,
	.id_table = aw95016_id,
};
module_i2c_driver(aw95016_driver);

MODULE_DESCRIPTION("Awinic AW95016 I2C GPIO expander");
MODULE_LICENSE("GPL");
