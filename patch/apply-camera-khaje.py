# SPDX-License-Identifier: GPL-2.0-only
"""The front cameras' pieces in the mainline LTS tree: the AW95016 expander, SM6115 in camss, the GC05A2's
powerdown line.

  python3 apply-camera-khaje.py <tree>     tree: the kernel source (lts/fetch-kernel.sh passes it)

drivers/gpio: adds gpio-aw95016.c (GPIO_AW95016, awinic,aw95016). The sensors' PWDN lines sit on the
AW95016 at CCI master 1 (stock aw95016-ex1@20 under qcom,cci0, gpio-standby of qcom,cam-sensor0/1), their
CAM_CUSTOM1 lines on the one behind the i2c-gpio bus (stock aw95016_ex3); 6.18 has no driver for the
part. The register map is the datasheet's (patch/gpio-aw95016.c).

camss.c: qcom,sm6115-camss. Khaje's CSID and TFE are qcm2290's (stock qcom,csid530 and qcom,tfe530 at the
qcm2290 addresses and interrupts), so CSID, TFE and bandwidth tables are qcm2290's. The CSIPHY table
differs in the rails: stock mipi-csi-vdd1 is pm6125_l4 at 0.88 V and mipi-csi-vdd2 pm6125_l18 at 1.2 V,
where qcm2290 has 1.2 V and 1.8 V, so it names them vdd-csiphy-0p9 and vdd-csiphy-1p2. Khaje's third
CSIPHY, CSID and TFE (stock qcom,csiphy2, tfe_csid2, tfe2) have no sensor on this board and are left out.

camss-csiphy-3ph-1-0.c: khaje's CSIPHYs are an older revision (stock qcom,csiphy-v1.2.1) than qcm2290's
(2PH v2.0.1 in 6.18's table). With qcm2290's D-PHY lane settings the CSID receives no packet. Under qcom,sm6115-camss the lanes take
the stock kernel's v1.2.1 D-PHY settings (cam_csiphy_1_2_1_hwreg.h: csiphy_common_reg_1_2_1 and
csiphy_2ph_v1_2_1_reg).

gc05a2.c: an optional "powerdown" GPIO. The stock power-up of the module
(/vendor/lib64/camera/com.qti.sensormodule.gc05a2_master.bin, powerSetting) is RESET low, STANDBY low,
CUSTOM1 high, VIO, MCLK 24 MHz, VANA, VDIG, RESET high, STANDBY high and 5 ms; power-down drops STANDBY
first. Mainline drives RESETB only. The pin is active low here (high while the sensor runs). The probe
also powers the sensor once and reads its chip ID, which mainline leaves to the first stream start, so a
sensor that does not answer never registers a subdev.
Running it again changes nothing; an edited driver source is copied again.
"""
import os
import shutil

from tf2patch import edit, tree

R = tree('apply-camera-khaje.py')
SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'gpio-aw95016.c')

# --- AW95016 GPIO expander
G = 'drivers/gpio/'
KCONFIG = '''config GPIO_AW95016
	tristate "Awinic AW95016 16-bit I2C GPIO expander"
	select GPIO_REGMAP
	select REGMAP_I2C
	help
	  Say yes here to support the Awinic AW95016 16-line I2C GPIO
	  expander, as GPIO lines only.

'''
K_ANCHOR = 'config GPIO_FXL6408\n'
M_ANCHOR = 'obj-$(CONFIG_GPIO_AMD8111)		+= gpio-amd8111.o\n'
edit(R + G + 'Kconfig', K_ANCHOR, KCONFIG + K_ANCHOR, 'config GPIO_AW95016\n')
edit(R + G + 'Makefile', M_ANCHOR, M_ANCHOR + 'obj-$(CONFIG_GPIO_AW95016)		+= gpio-aw95016.o\n',
     'CONFIG_GPIO_AW95016')
dst = R + G + 'gpio-aw95016.c'
if not os.path.exists(dst) or open(dst, 'rb').read() != open(SRC, 'rb').read():
    shutil.copyfile(SRC, dst)    # only when it differs: an unchanged copy keeps make from rebuilding it

# --- camss: qcom,sm6115-camss
C = R + 'drivers/media/platform/qcom/camss/camss.c'
CSIPHY_6115 = '''/* qcm2290's CSIPHYs with khaje's rails: 0.88 V (stock mipi-csi-vdd1) and 1.2 V (mipi-csi-vdd2) */
static const struct camss_subdev_resources csiphy_res_6115[] = {
	/* CSIPHY0 */
	{
		.regulators = { "vdd-csiphy-0p9", "vdd-csiphy-1p2" },
		.clock = { "top_ahb", "ahb", "csiphy0", "csiphy0_timer" },
		.clock_rate = { { 0 },
				{ 0 },
				{ 240000000, 341330000, 384000000 },
				{ 100000000, 200000000, 268800000 }  },
		.reg = { "csiphy0" },
		.interrupt = { "csiphy0" },
		.csiphy = {
			.id = 0,
			.hw_ops = &csiphy_ops_3ph_1_0,
			.formats = &csiphy_formats_sdm845
		}
	},

	/* CSIPHY1 */
	{
		.regulators = { "vdd-csiphy-0p9", "vdd-csiphy-1p2" },
		.clock = { "top_ahb", "ahb", "csiphy1", "csiphy1_timer" },
		.clock_rate = { { 0 },
				{ 0 },
				{ 240000000, 341330000, 384000000 },
				{ 100000000, 200000000, 268800000 }  },
		.reg = { "csiphy1" },
		.interrupt = { "csiphy1" },
		.csiphy = {
			.id = 1,
			.hw_ops = &csiphy_ops_3ph_1_0,
			.formats = &csiphy_formats_sdm845
		}
	}
};

'''
CSID_2290 = 'static const struct camss_subdev_resources csid_res_2290[] = {\n'
edit(C, CSID_2290, CSIPHY_6115 + CSID_2290, 'csiphy_res_6115[] = {')
RES_2290_END = '''	.csid_num = ARRAY_SIZE(csid_res_2290),
	.vfe_num = ARRAY_SIZE(vfe_res_2290),
};
'''
RES_6115 = '''
/* khaje (SM6225) and SM6115: the qcm2290 TFE block, two of its three CSIPHY/CSID/TFE sets */
static const struct camss_resources sm6115_resources = {
	.version = CAMSS_2290,
	.csiphy_res = csiphy_res_6115,
	.csid_res = csid_res_2290,
	.vfe_res = vfe_res_2290,
	.icc_res = icc_res_2290,
	.icc_path_num = ARRAY_SIZE(icc_res_2290),
	.csiphy_num = ARRAY_SIZE(csiphy_res_6115),
	.csid_num = ARRAY_SIZE(csid_res_2290),
	.vfe_num = ARRAY_SIZE(vfe_res_2290),
};
'''
edit(C, RES_2290_END, RES_2290_END + RES_6115, 'sm6115_resources = {')
MATCH_8250 = '	{ .compatible = "qcom,sm8250-camss", .data = &sm8250_resources },\n'
edit(C, MATCH_8250, '	{ .compatible = "qcom,sm6115-camss", .data = &sm6115_resources },\n' + MATCH_8250,
     '"qcom,sm6115-camss"')

# --- CSIPHY v1.2.1 D-PHY lane settings
P = R + 'drivers/media/platform/qcom/camss/camss-csiphy-3ph-1-0.c'


def lane(base, sub, clk):
    """One lane of the stock csiphy_2ph_v1_2_1_reg: its registers at base and its second block at sub."""
    rows = [(base + 0x30, 0x00), (sub, 0x05), (sub + 0x8, 0x10), (sub + 0x4, 0x00), (sub + 0x4, 0x07),
            (base + 0x04, 0x0c), (base + 0x2c, 0x01), (base + 0x34, 0x07), (base + 0x10, 0x02),
            (base + 0x1c, 0x08), (base + 0x3c, 0xb8), (base + 0x08, None), (base, 0x80 if clk else 0x8d)]
    if clk:
        rows += [(base + 0x0c, 0xa5), (base + 0x38, 0x1f), (base + 0x14, 0x80), (base + 0x28, 0x04)]
    else:
        rows += [(base + 0x38, 0xfe), (base + 0x14, 0x80)]
    return ''.join(f'\t{{0x{a:04x}, 0x10, 0x00, CSIPHY_SETTLE_CNT_LOWER_BYTE}},\n' if v is None else
                   f'\t{{0x{a:04x}, 0x{v:02x}, 0x00, CSIPHY_DEFAULT_PARAMS}},\n' for a, v in rows)


# data lanes 0 to 3 at 0x000, 0x200, 0x400 and 0x600 (second blocks 0x900, 0xa00, 0xb00, 0xc00), the clock
# lane at 0x700 (0xc80); the stock order: lane 0, clock, lanes 1 to 3
LANES = '\n'.join(lane(b, s, c) for b, s, c in ((0x000, 0x900, False), (0x700, 0xc80, True),
                                                 (0x200, 0xa00, False), (0x400, 0xb00, False),
                                                 (0x600, 0xc00, False)))
TABLE = ('/* SM6115 (khaje): CSIPHY v1.2.1 in D-PHY mode, the stock settings (cam_csiphy_1_2_1_hwreg.h) */\n'
         'static const struct\n'
         'csiphy_lane_regs lane_regs_sm6115[] = {\n'
         '\t{0x0800, 0x03, 1000, CSIPHY_DEFAULT_PARAMS},\n'
         '\t{0x0800, 0x02, 0x00, CSIPHY_DEFAULT_PARAMS},\n\n'
         + LANES +
         '\n\t{0x0800, 0x02, 0x00, CSIPHY_DEFAULT_PARAMS},\n'
         '\t{0x0884, 0x01, 0x00, CSIPHY_DEFAULT_PARAMS},\n'
         '};\n\n')
edit(P, '#include <linux/io.h>\n', '#include <linux/io.h>\n#include <linux/of.h>\n', '#include <linux/of.h>\n')
Q_ANCHOR = '/* 14nm 2PH v 2.0.1 2p5Gbps 4 lane DPHY mode */\nstatic const struct\ncsiphy_lane_regs lane_regs_qcm2290[] = {\n'
edit(P, Q_ANCHOR, TABLE + Q_ANCHOR, 'lane_regs_sm6115[] = {')
edit(P, '''	case CAMSS_2290:
		regs->lane_regs = &lane_regs_qcm2290[0];
		regs->lane_array_size = ARRAY_SIZE(lane_regs_qcm2290);
		break;
''', '''	case CAMSS_2290:
		if (of_device_is_compatible(dev->of_node, "qcom,sm6115-camss")) {
			regs->lane_regs = &lane_regs_sm6115[0];
			regs->lane_array_size = ARRAY_SIZE(lane_regs_sm6115);
			break;
		}
		regs->lane_regs = &lane_regs_qcm2290[0];
		regs->lane_array_size = ARRAY_SIZE(lane_regs_qcm2290);
		break;
''', 'regs->lane_regs = &lane_regs_sm6115[0];')

# --- gc05a2: powerdown line
S = R + 'drivers/media/i2c/gc05a2.c'
edit(S, '	struct gpio_desc *reset_gpio;\n',
     '	struct gpio_desc *reset_gpio;\n	struct gpio_desc *pwdn_gpio;\n', 'pwdn_gpio;\n')
edit(S, '''	fsleep(GC05A2_SLEEP_US);

	gpiod_set_value_cansleep(gc05a2->reset_gpio, 0);
	fsleep(GC05A2_SLEEP_US);
''', '''	fsleep(GC05A2_SLEEP_US);

	gpiod_set_value_cansleep(gc05a2->reset_gpio, 0);
	/* PWDN rises after RESETB, 5 ms before the first access (stock module power-up) */
	gpiod_set_value_cansleep(gc05a2->pwdn_gpio, 0);
	fsleep(gc05a2->pwdn_gpio ? 5 * USEC_PER_MSEC : GC05A2_SLEEP_US);
''', 'gpiod_set_value_cansleep(gc05a2->pwdn_gpio, 0);')
edit(S, '''	clk_disable_unprepare(gc05a2->xclk);
	gpiod_set_value_cansleep(gc05a2->reset_gpio, 1);
''', '''	gpiod_set_value_cansleep(gc05a2->pwdn_gpio, 1);
	clk_disable_unprepare(gc05a2->xclk);
	gpiod_set_value_cansleep(gc05a2->reset_gpio, 1);
''', 'gpiod_set_value_cansleep(gc05a2->pwdn_gpio, 1);')
edit(S, '''				     "failed to get gpio\\n");

	v4l2_i2c_subdev_init(''', '''				     "failed to get gpio\\n");

	gc05a2->pwdn_gpio = devm_gpiod_get_optional(dev, "powerdown", GPIOD_OUT_HIGH);
	if (IS_ERR(gc05a2->pwdn_gpio))
		return dev_err_probe(dev, PTR_ERR(gc05a2->pwdn_gpio),
				     "failed to get powerdown gpio\\n");

	v4l2_i2c_subdev_init(''', '"powerdown", GPIOD_OUT_HIGH')
edit(S, '''	gc05a2->cur_mode = &gc05a2_modes[0];
''', '''	gc05a2->cur_mode = &gc05a2_modes[0];

	ret = gc05a2_power_on(dev);
	if (ret)
		return dev_err_probe(dev, ret, "failed to power on\\n");
	ret = gc05a2_identify_module(gc05a2);
	gc05a2_power_off(dev);
	if (ret)
		return dev_err_probe(dev, ret, "failed to read the chip ID\\n");
	dev_info(dev, "chip ID 0x%04x\\n", GC05A2_CHIP_ID);
''', 'failed to read the chip ID')
print('gpio-aw95016 added, camss sm6115 with CSIPHY v1.2.1 lanes, gc05a2 powerdown')
