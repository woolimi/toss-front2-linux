// SPDX-License-Identifier: GPL-2.0-only
/*
 * /sys/kernel/debug/slim-enum: every read asks the bus manager (the audio DSP) again for the logical address of
 * each SLIMbus device of the device tree, and reads the hardware revision registers of those that have one.
 *
 * The addresses are not asked for by a driver bound to the devices, because the SLIMbus core defers the probe of
 * a device that has not enumerated, and the WCN3988 enumerates only while Bluetooth is on. The register numbers
 * (SLAVE_SB_SLAVE_HW_REV_MSB, _LSB) are those of the downstream driver drivers/bluetooth/btfm_slim_slave.h
 * (GPL-2.0-only, The Linux Foundation, msm-4.19), which reads them from the interface device.
 *
 * /sys/kernel/debug/slim-scan, for a device that is not where the device tree says. Results go to the kernel log.
 *   echo ea <manufacturer> <index> <first product> <last product>   asks the manager for each enumeration address
 *   echo la <first> <last>   asks each logical address for its device class, which every SLIMbus device has
 *   echo rd <logical address> <register>            reads one register byte (Qualcomm's codecs: 0x800 + register)
 *   echo wr <logical address> <register> <value>    writes it and reads it back
 */
#include <linux/cleanup.h>
#include <linux/debugfs.h>
#include <linux/init.h>
#include <linux/kernel.h>
#include <linux/sched/signal.h>
#include <linux/seq_file.h>
#include <linux/slab.h>
#include <linux/slimbus.h>
#include <linux/uaccess.h>

#include "slimbus.h"

#define HW_REV_MSB	0x01
#define HW_REV_LSB	0x02
#define HIGH_OFFSET	0x800	/* where Qualcomm's SLIMbus codecs keep their registers */
#define DEVICE_CLASS	0x9fc	/* core information element of the SLIMbus specification */

struct slim_enum {
	struct seq_file *s;
	int devices;
};

static void slim_enum_reg(struct seq_file *s, struct slim_device *sbdev, u32 reg)
{
	int val = slim_readb(sbdev, reg);

	if (val < 0)
		seq_printf(s, " reg 0x%03x: error %d", reg, val);
	else
		seq_printf(s, " reg 0x%03x: 0x%02x", reg, val);
}

static int slim_enum_one(struct device *dev, void *data)
{
	struct slim_device *sbdev = to_slim_device(dev);
	struct slim_enum *e = data;
	int ret;

	e->devices++;
	/* drop the address of an earlier read: the chip loses it when it is powered off */
	slim_report_absent(sbdev);
	ret = slim_get_logical_addr(sbdev);
	if (ret) {
		seq_printf(e->s, "%s: %s (%d)\n", dev_name(dev),
			   ret == -ENXIO ? "not enumerated" : "address query failed", ret);
		return 0;
	}

	seq_printf(e->s, "%s: logical address 0x%02x,", dev_name(dev), sbdev->laddr);
	slim_enum_reg(e->s, sbdev, HW_REV_MSB);
	slim_enum_reg(e->s, sbdev, HW_REV_LSB);
	slim_enum_reg(e->s, sbdev, HIGH_OFFSET + HW_REV_MSB);
	slim_enum_reg(e->s, sbdev, HIGH_OFFSET + HW_REV_LSB);
	seq_putc(e->s, '\n');
	return 0;
}

static int slim_enum_show(struct seq_file *s, void *unused)
{
	struct slim_enum e = { .s = s };

	bus_for_each_dev(&slimbus_bus, NULL, &e, slim_enum_one);
	if (!e.devices)
		seq_puts(s, "no device: the controller is not up\n");
	return 0;
}
DEFINE_SHOW_ATTRIBUTE(slim_enum);

static int slim_scan_first(struct device *dev, const void *unused)
{
	return 1;
}

static void slim_scan_ea(struct slim_controller *ctrl, u32 manf, u32 index, u32 first, u32 last)
{
	u32 prod, found = 0, failed = 0;

	for (prod = first; prod <= last && !fatal_signal_pending(current); prod++) {
		struct slim_eaddr ea = { .dev_index = index };
		u8 laddr = 0;
		int ret;

		ea.manf_id = manf;
		ea.prod_code = prod;
		ret = ctrl->get_laddr(ctrl, &ea, &laddr);
		if (!ret) {
			found++;
			pr_info("slim-scan: %x:%x:%x:0 has logical address 0x%02x\n", manf, prod, index, laddr);
		} else if (ret != -ENXIO && ++failed == 3) {
			pr_info("slim-scan: stopped at product %x, error %d\n", prod, ret);
			break;
		}
		cond_resched();
	}
	pr_info("slim-scan: manufacturer %x index %x products %x-%x: %u found, %u errors\n",
		manf, index, first, prod - 1, found, failed);
}

static int slim_scan_la(struct slim_controller *ctrl, u32 first, u32 last)
{
	struct slim_device *probe __free(kfree) = kzalloc(sizeof(*probe), GFP_KERNEL);
	u32 la, found = 0;

	if (!probe)
		return -ENOMEM;
	probe->ctrl = ctrl;
	for (la = first; la <= last && !fatal_signal_pending(current); la++) {
		u8 val = 0;
		struct slim_val_inf msg = { .start_offset = DEVICE_CLASS, .num_bytes = 1, .rbuf = &val };
		int ret;

		probe->laddr = la;
		ret = slim_xfer_msg(probe, &msg, SLIM_MSG_MC_REQUEST_INFORMATION);
		if (!ret)
			found++;
		pr_info("slim-scan: logical address 0x%02x: %s 0x%02x (%d)\n", la, ret ? "no answer" : "device class",
			val, ret);
	}
	pr_info("slim-scan: logical addresses 0x%02x-0x%02x: %u answered\n", first, la - 1, found);
	return 0;
}

static int slim_scan_reg(struct slim_controller *ctrl, u32 la, u32 reg, const u32 *val)
{
	struct slim_device *probe __free(kfree) = kzalloc(sizeof(*probe), GFP_KERNEL);
	int ret;

	if (!probe)
		return -ENOMEM;
	probe->ctrl = ctrl;
	probe->laddr = la;
	if (val) {
		ret = slim_writeb(probe, reg, *val);
		pr_info("slim-scan: logical address 0x%02x register 0x%03x: wrote 0x%02x (%d)\n", la, reg, *val, ret);
		if (ret)
			return ret;
	}
	ret = slim_readb(probe, reg);
	if (ret < 0)
		pr_info("slim-scan: logical address 0x%02x register 0x%03x: error %d\n", la, reg, ret);
	else
		pr_info("slim-scan: logical address 0x%02x register 0x%03x: reads 0x%02x\n", la, reg, ret);
	return min(ret, 0);
}

static ssize_t slim_scan_write(struct file *file, const char __user *ubuf, size_t count, loff_t *ppos)
{
	struct device *dev __free(put_device) = NULL;
	struct slim_controller *ctrl;
	u32 manf, index, first, last, val;
	char buf[64];
	int ret = 0;

	if (count >= sizeof(buf))
		return -EINVAL;
	if (copy_from_user(buf, ubuf, count))
		return -EFAULT;
	buf[count] = 0;

	dev = bus_find_device(&slimbus_bus, NULL, NULL, slim_scan_first);
	if (!dev)
		return -ENODEV;
	ctrl = to_slim_device(dev)->ctrl;

	if (sscanf(buf, "ea %i %i %i %i", &manf, &index, &first, &last) == 4 &&
	    manf <= 0xffff && index <= 0xff && first <= last && last <= 0xffff)
		slim_scan_ea(ctrl, manf, index, first, last);
	else if (sscanf(buf, "la %i %i", &first, &last) == 2 && first <= last && last <= 0xef)
		ret = slim_scan_la(ctrl, first, last);
	else if (sscanf(buf, "rd %i %i", &first, &last) == 2 && first <= 0xef && last <= 0xfff)
		ret = slim_scan_reg(ctrl, first, last, NULL);
	else if (sscanf(buf, "wr %i %i %i", &first, &last, &val) == 3 && first <= 0xef && last <= 0xfff && val <= 0xff)
		ret = slim_scan_reg(ctrl, first, last, &val);
	else
		return -EINVAL;
	return ret ?: count;
}

static const struct file_operations slim_scan_fops = {
	.owner = THIS_MODULE,
	.open = simple_open,
	.write = slim_scan_write,
};

static int __init slim_enum_init(void)
{
	debugfs_create_file("slim-enum", 0400, NULL, NULL, &slim_enum_fops);
	debugfs_create_file("slim-scan", 0200, NULL, NULL, &slim_scan_fops);
	return 0;
}
late_initcall(slim_enum_init);
