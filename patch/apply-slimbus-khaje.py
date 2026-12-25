# SPDX-License-Identifier: GPL-2.0-only
"""SLIMbus controller of khaje (qcom,slim-ngd-v1.5.0 with its BAM): message memory in the LPASS, off until armed.

  python3 apply-slimbus-khaje.py <tree>     tree: the kernel source (lts/fetch-kernel.sh passes it)

Memory. The controller's BAM has no stream ID in the stock device tree: its descriptor FIFOs and the message
buffers sit in 4 KiB of LPASS memory each (reg-names "bam_remote_mem" and "slimbus_remote_mem"), not in DDR.
Mainline knows DDR only. The idea and the two names are those of the downstream drivers
(drivers/dma/qcom/bam_dma.c and drivers/slimbus/qcom-ngd-ctrl.c of msm-5.15, GPL-2.0, The Linux Foundation and
Qualcomm Innovation Center). A BAM or controller without the extra region works as before.
  - FIFO: 512 bytes per channel at channel number * 512. The driver's ring must never fill up (its space
    calculation takes a full ring for an empty one), and the receive side keeps 32 descriptors posted, so the 32
    entries downstream uses would be too few.
  - the LPASS answers only while the ADSP keeps it on, so the region is mapped as device memory (no speculative
    reads), touched only while a channel is held, and accessed with the I/O copy functions; messages are put
    together in a local buffer. The BAM's interrupt is on for the same time only.

Arming. qcom-ngd-ctrl's probe rejects the controller (-ENODEV) until its parameter armed is set
(/sys/module/slim_qcom_ngd_ctrl/parameters/armed), so a boot neither talks to the ADSP's SLIMbus service nor
touches the controller by the kernel's own doing. tf2-slimbus.service of the rootfs sets it once the ADSP runs and
binds a5c0000.slim-ngd through sysfs.

Failures. A power-on request the ADSP refuses leaves no message buffers: a transfer then returns an error
instead of writing to address 0. A message that is not sent within its second forgets the waiter, which is on
the stack of a function that has returned. The time-out of the capability exchange logs the registers.

Channel definition. The message's first byte holds the data format and the low five bits of the device's logical
address, as in the vendor's driver; the whole address (0xcf) would read as data format 6.

Channel removal. Mainline's driver activates a stream's channels at the ADSP and never removes them: the core's
reconfiguration messages, which would, are not sent by this controller. The next stream on the same channel then
stays silent more often than not. disable_stream sends the vendor's channel control message (ngd_allocbw() of
drivers/slimbus/slim-msm-ngd.c, msm-4.19, GPL-2.0-only, The Linux Foundation).

Test aid. slim-enum.c (SLIM_ENUM_DEBUGFS): /sys/kernel/debug/slim-enum. The debug messages of drivers/slimbus,
with the raw messages, are switchable at run time (module slimbus, module slim_qcom_ngd_ctrl).

Running it again changes nothing.
"""
import os

from tf2patch import edit, tree

R = tree('apply-slimbus-khaje.py')
SRC = os.path.dirname(os.path.abspath(__file__))
BAM = R + 'drivers/dma/qcom/bam_dma.c'
NGD = R + 'drivers/slimbus/qcom-ngd-ctrl.c'

# --- bam_dma: descriptor FIFOs in remote memory
edit(BAM, '#define MAX_DESCRIPTORS (BAM_DESC_FIFO_SIZE / sizeof(struct bam_desc_hw) - 1)\n',
     '#define BAM_REMOTE_FIFO_SIZE	SZ_512	/* tf2: per channel, in bam_remote_mem */\n'
     '#define MAX_DESCRIPTORS (bchan->bdev->fifo_size / sizeof(struct bam_desc_hw) - 1)\n', 'BAM_REMOTE_FIFO_SIZE')
edit(BAM, '''	u32 active_channels;

	const struct reg_offset_data *layout;
''', '''	u32 active_channels;

	/* tf2: descriptor FIFOs in memory of the processor that powers the BAM, instead of DDR */
	void __iomem *remote_fifo;
	phys_addr_t remote_fifo_phys;
	resource_size_t remote_fifo_len;
	u32 fifo_size;

	const struct reg_offset_data *layout;
''', 'void __iomem *remote_fifo;')
edit(BAM, '''	writel_relaxed(BAM_FIFO_SIZE,
			bam_addr(bdev, bchan->id, BAM_P_FIFO_SIZES));
''', '''	writel_relaxed(bdev->fifo_size - sizeof(struct bam_desc_hw),
			bam_addr(bdev, bchan->id, BAM_P_FIFO_SIZES));
''', 'bdev->fifo_size - sizeof(struct bam_desc_hw)')
edit(BAM, '''	/* allocate FIFO descriptor space, but only if necessary */
	bchan->fifo_virt = dma_alloc_wc(bdev->dev, BAM_DESC_FIFO_SIZE,
					&bchan->fifo_phys, GFP_KERNEL);

	if (!bchan->fifo_virt) {
		dev_err(bdev->dev, "Failed to allocate desc fifo\\n");
		return -ENOMEM;
	}

	if (bdev->active_channels++ == 0 && bdev->powered_remotely)
		bam_reset(bdev);
''', '''	/* allocate FIFO descriptor space, but only if necessary */
	if (bdev->remote_fifo) {
		u32 offset = bchan->id * bdev->fifo_size;

		if (offset + bdev->fifo_size > bdev->remote_fifo_len)
			return -EINVAL;
		bchan->fifo_virt = (void __force *)(bdev->remote_fifo + offset);
		bchan->fifo_phys = bdev->remote_fifo_phys + offset;
		memset_io(bdev->remote_fifo + offset, 0, bdev->fifo_size);
	} else {
		bchan->fifo_virt = dma_alloc_wc(bdev->dev, BAM_DESC_FIFO_SIZE,
						&bchan->fifo_phys, GFP_KERNEL);
	}

	if (!bchan->fifo_virt) {
		dev_err(bdev->dev, "Failed to allocate desc fifo\\n");
		return -ENOMEM;
	}

	if (bdev->active_channels++ == 0) {
		if (bdev->powered_remotely)
			bam_reset(bdev);
		if (bdev->remote_fifo)
			enable_irq(bdev->irq);
	}
''', 'u32 offset = bchan->id * bdev->fifo_size;')
edit(BAM, '''	dma_free_wc(bdev->dev, BAM_DESC_FIFO_SIZE, bchan->fifo_virt,
		    bchan->fifo_phys);
	bchan->fifo_virt = NULL;
''', '''	if (!bdev->remote_fifo)
		dma_free_wc(bdev->dev, BAM_DESC_FIFO_SIZE, bchan->fifo_virt,
			    bchan->fifo_phys);
	bchan->fifo_virt = NULL;
''', 'if (!bdev->remote_fifo)\n		dma_free_wc(')
edit(BAM, '''	if (--bdev->active_channels == 0 && bdev->powered_remotely) {
		/* s/w reset bam */
		val = readl_relaxed(bam_addr(bdev, 0, BAM_CTRL));
		val |= BAM_SW_RST;
		writel_relaxed(val, bam_addr(bdev, 0, BAM_CTRL));
	}
''', '''	if (--bdev->active_channels == 0) {
		if (bdev->powered_remotely) {
			/* s/w reset bam */
			val = readl_relaxed(bam_addr(bdev, 0, BAM_CTRL));
			val |= BAM_SW_RST;
			writel_relaxed(val, bam_addr(bdev, 0, BAM_CTRL));
		}
		/* tf2: the handler reads registers, which nothing answers once the owner is off */
		if (bdev->remote_fifo)
			disable_irq(bdev->irq);
	}
''', 'disable_irq(bdev->irq);')
edit(BAM, '''			memcpy(&fifo[bchan->tail], desc,
			       partial * sizeof(struct bam_desc_hw));
			memcpy(fifo, &desc[partial],
			       (async_desc->xfer_len - partial) *
				sizeof(struct bam_desc_hw));
		} else {
			memcpy(&fifo[bchan->tail], desc,
			       async_desc->xfer_len *
			       sizeof(struct bam_desc_hw));
		}
''', '''			bam_fifo_copy(bdev, &fifo[bchan->tail], desc, partial);
			bam_fifo_copy(bdev, fifo, &desc[partial],
				      async_desc->xfer_len - partial);
		} else {
			bam_fifo_copy(bdev, &fifo[bchan->tail], desc,
				      async_desc->xfer_len);
		}
''', 'bam_fifo_copy(bdev, fifo, &desc[partial],')
edit(BAM, '''/**
 * bam_start_dma - start next transaction
''', '''/* tf2: descriptors into the FIFO; remote memory is mapped as device memory */
static void bam_fifo_copy(struct bam_device *bdev, struct bam_desc_hw *to,
			  const struct bam_desc_hw *from, u32 count)
{
	if (bdev->remote_fifo)
		memcpy_toio((void __iomem __force *)to, from, count * sizeof(*to));
	else
		memcpy(to, from, count * sizeof(*to));
}

/**
 * bam_start_dma - start next transaction
''', 'static void bam_fifo_copy(')
edit(BAM, '''static int bam_dma_probe(struct platform_device *pdev)
{
	struct bam_device *bdev;
	const struct of_device_id *match;
''', '''static int bam_dma_probe(struct platform_device *pdev)
{
	struct bam_device *bdev;
	struct resource *remote;	/* tf2 */
	const struct of_device_id *match;
''', 'struct resource *remote;')
edit(BAM, '''	bdev->irq = platform_get_irq(pdev, 0);
	if (bdev->irq < 0)
		return bdev->irq;

	ret = of_property_read_u32(pdev->dev.of_node, "qcom,ee", &bdev->ee);
''', '''	bdev->fifo_size = BAM_DESC_FIFO_SIZE;
	remote = platform_get_resource_byname(pdev, IORESOURCE_MEM, "bam_remote_mem");
	if (remote) {
		bdev->remote_fifo = devm_ioremap_resource(&pdev->dev, remote);
		if (IS_ERR(bdev->remote_fifo))
			return PTR_ERR(bdev->remote_fifo);
		bdev->remote_fifo_phys = remote->start;
		bdev->remote_fifo_len = resource_size(remote);
		bdev->fifo_size = BAM_REMOTE_FIFO_SIZE;
	}

	bdev->irq = platform_get_irq(pdev, 0);
	if (bdev->irq < 0)
		return bdev->irq;

	ret = of_property_read_u32(pdev->dev.of_node, "qcom,ee", &bdev->ee);
''', '"bam_remote_mem"')
edit(BAM, '''	ret = request_irq(bdev->irq, bam_dma_irq, IRQF_TRIGGER_NONE,
			  "bam_dma", bdev);
''', '''	/* tf2: with remote memory the interrupt is on while a channel is in use */
	ret = request_irq(bdev->irq, bam_dma_irq,
			  bdev->remote_fifo ? IRQF_NO_AUTOEN : IRQF_TRIGGER_NONE,
			  "bam_dma", bdev);
''', 'bdev->remote_fifo ? IRQF_NO_AUTOEN')
edit(BAM, '''	writel_relaxed(0, bam_addr(bdev, 0,  BAM_IRQ_SRCS_MSK_EE));

	free_irq(bdev->irq, bdev);
''', '''	if (!bdev->remote_fifo)
		writel_relaxed(0, bam_addr(bdev, 0,  BAM_IRQ_SRCS_MSK_EE));

	free_irq(bdev->irq, bdev);
''', 'if (!bdev->remote_fifo)\n		writel_relaxed(')
edit(BAM, '''		if (!bdev->channels[i].fifo_virt)
			continue;
''', '''		if (!bdev->channels[i].fifo_virt || bdev->remote_fifo)
			continue;
''', 'fifo_virt || bdev->remote_fifo')

# --- qcom-ngd-ctrl: message buffers in remote memory
edit(NGD, '''	dma_addr_t rx_phys_base;
	dma_addr_t tx_phys_base;
''', '''	void __iomem *remote_buf;	/* tf2: LPASS memory for the message buffers, instead of DDR */
	phys_addr_t remote_buf_phys;
	dma_addr_t rx_phys_base;
	dma_addr_t tx_phys_base;
''', 'void __iomem *remote_buf;')
edit(NGD, '''static int qcom_slim_ngd_init_rx_msgq(struct qcom_slim_ngd_ctrl *ctrl)
''', '''/* tf2: receive buffers at the start of the remote memory, transmit buffers behind them */
#define QCOM_SLIM_NGD_RX_BUF_SIZE	(QCOM_SLIM_NGD_DESC_NUM * SLIM_MSGQ_BUF_LEN)
#define QCOM_SLIM_NGD_TX_BUF_SIZE	((QCOM_SLIM_NGD_DESC_NUM + 1) * SLIM_MSGQ_BUF_LEN)

static void *qcom_slim_ngd_buf_alloc(struct qcom_slim_ngd_ctrl *ctrl, u32 offset, int size,
				     dma_addr_t *phys)
{
	if (!ctrl->remote_buf)
		return dma_alloc_coherent(ctrl->dev, size, phys, GFP_KERNEL);

	memset_io(ctrl->remote_buf + offset, 0, size);
	*phys = ctrl->remote_buf_phys + offset;
	return (void __force *)(ctrl->remote_buf + offset);
}

static void qcom_slim_ngd_buf_free(struct qcom_slim_ngd_ctrl *ctrl, int size, void *base,
				   dma_addr_t phys)
{
	if (!ctrl->remote_buf)
		dma_free_coherent(ctrl->dev, size, base, phys);
}

static int qcom_slim_ngd_init_rx_msgq(struct qcom_slim_ngd_ctrl *ctrl)
''', 'static void *qcom_slim_ngd_buf_alloc(')
edit(NGD, '''	ctrl->rx_base = dma_alloc_coherent(dev, size, &ctrl->rx_phys_base,
					   GFP_KERNEL);
''', '''	ctrl->rx_base = qcom_slim_ngd_buf_alloc(ctrl, 0, size, &ctrl->rx_phys_base);
''', 'qcom_slim_ngd_buf_alloc(ctrl, 0,')
edit(NGD, '''	dma_free_coherent(dev, size, ctrl->rx_base, ctrl->rx_phys_base);
''', '''	qcom_slim_ngd_buf_free(ctrl, size, ctrl->rx_base, ctrl->rx_phys_base);
''', 'qcom_slim_ngd_buf_free(ctrl, size, ctrl->rx_base')
edit(NGD, '''	ctrl->tx_base = dma_alloc_coherent(dev, size, &ctrl->tx_phys_base,
					   GFP_KERNEL);
''', '''	ctrl->tx_base = qcom_slim_ngd_buf_alloc(ctrl, QCOM_SLIM_NGD_RX_BUF_SIZE, size,
						&ctrl->tx_phys_base);
''', 'qcom_slim_ngd_buf_alloc(ctrl, QCOM_SLIM_NGD_RX_BUF_SIZE')
edit(NGD, '''		dma_free_coherent(ctrl->dev,
				  QCOM_SLIM_NGD_DESC_NUM * SLIM_MSGQ_BUF_LEN,
				  ctrl->rx_base, ctrl->rx_phys_base);
''', '''		qcom_slim_ngd_buf_free(ctrl, QCOM_SLIM_NGD_RX_BUF_SIZE,
				       ctrl->rx_base, ctrl->rx_phys_base);
''', 'qcom_slim_ngd_buf_free(ctrl, QCOM_SLIM_NGD_RX_BUF_SIZE')
edit(NGD, '''		dma_free_coherent(ctrl->dev,
				  (QCOM_SLIM_NGD_DESC_NUM + 1) * SLIM_MSGQ_BUF_LEN,
				  ctrl->tx_base, ctrl->tx_phys_base);
''', '''		qcom_slim_ngd_buf_free(ctrl, QCOM_SLIM_NGD_TX_BUF_SIZE,
				       ctrl->tx_base, ctrl->tx_phys_base);
''', 'qcom_slim_ngd_buf_free(ctrl, QCOM_SLIM_NGD_TX_BUF_SIZE')
edit(NGD, '''static void qcom_slim_ngd_rx(struct qcom_slim_ngd_ctrl *ctrl, u8 *buf)
{
	u8 mc, mt, len;
''', '''static void qcom_slim_ngd_rx(struct qcom_slim_ngd_ctrl *ctrl, void *src)
{
	u8 buf[SLIM_MSGQ_BUF_LEN];
	u8 mc, mt, len;

	/* tf2: out of the buffer first, which may be device memory */
	memcpy_fromio(buf, (void __iomem __force *)src, sizeof(buf));
	dev_dbg(ctrl->dev, "RX %*ph\\n", (int)SLIM_HEADER_GET_RL(buf[0]), buf);
''', 'memcpy_fromio(buf,')
edit(NGD, '	qcom_slim_ngd_rx(ctrl, (u8 *)desc->base);\n', '	qcom_slim_ngd_rx(ctrl, desc->base);\n',
     'qcom_slim_ngd_rx(ctrl, desc->base);')
edit(NGD, '''	u32 *pbuf;
	u8 *puc;
	u8 la = txn->la;
	bool usr_msg = false;
''', '''	u32 msg[SLIM_MSGQ_BUF_LEN / sizeof(u32) + 2] = {};	/* tf2: header and payload */
	unsigned long flags;
	int slot_index;
	void *slot;
	u32 *pbuf = msg;
	u8 *puc;
	u8 la = txn->la;
	bool usr_msg = false;
''', 'int slot_index;')
edit(NGD, '''	pbuf = qcom_slim_ngd_tx_msg_get(ctrl, txn->rl, &tx_sent);
	if (!pbuf) {
		dev_err(ctrl->dev, "Message buffer unavailable\\n");
		return -ENOMEM;
	}
''', '''	slot = qcom_slim_ngd_tx_msg_get(ctrl, txn->rl, &tx_sent);
	if (!slot) {
		dev_err(ctrl->dev, "Message buffer unavailable\\n");
		return -ETIMEDOUT;	/* the only error for which slim_do_transfer() cleans up */
	}
	slot_index = (slot - ctrl->tx_base) / SLIM_MSGQ_BUF_LEN;
''', 'slot_index = (slot - ctrl->tx_base)')
edit(NGD, '''	if ((ctrl->tx_tail + 1) % QCOM_SLIM_NGD_DESC_NUM == ctrl->tx_head) {
''', '''	/* tf2: no buffers when the ADSP refused to power the controller */
	if (!ctrl->tx_base ||
	    (ctrl->tx_tail + 1) % QCOM_SLIM_NGD_DESC_NUM == ctrl->tx_head) {
''', 'if (!ctrl->tx_base ||')
edit(NGD, '''	ret = qcom_slim_ngd_tx_msg_post(ctrl, pbuf, txn->rl);
''', '''	memcpy_toio((void __iomem __force *)slot, msg, SLIM_MSGQ_BUF_LEN);
	dev_dbg(ctrl->dev, "TX %*ph\\n", (int)txn->rl, msg);
	ret = qcom_slim_ngd_tx_msg_post(ctrl, slot, txn->rl);
''', 'memcpy_toio((void __iomem __force *)slot')
edit(NGD, '''	time_left = wait_for_completion_timeout(&tx_sent, HZ);
	if (!time_left) {
''', '''	time_left = wait_for_completion_timeout(&tx_sent, HZ);
	if (!time_left) {
		/* tf2: tx_sent is on this stack */
		spin_lock_irqsave(&ctrl->tx_buf_lock, flags);
		ctrl->txdesc[slot_index].comp = NULL;
		spin_unlock_irqrestore(&ctrl->tx_buf_lock, flags);
''', 'ctrl->txdesc[slot_index].comp = NULL;')
edit(NGD, '''		dev_err(ctrl->dev, "capability exchange timed-out\\n");
''', '''		dev_err(ctrl->dev, "capability exchange timed-out, version 0x%x status 0x%x config 0x%x interrupts 0x%x\\n",
			ctrl->ver, readl_relaxed(ngd->base + NGD_STATUS),
			readl_relaxed(ngd->base + NGD_CFG),
			readl_relaxed(ngd->base + NGD_INT_STAT));
''', 'timed-out, version 0x%x')

# --- qcom-ngd-ctrl: off until armed
edit(NGD, '''static int qcom_slim_ngd_ctrl_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	struct qcom_slim_ngd_ctrl *ctrl;
	int irq;
	int ret;
	struct pdr_service *pds;

''', '''/* tf2: the controller stays alone until this is set and it is bound through sysfs */
static bool armed;
module_param(armed, bool, 0644);
MODULE_PARM_DESC(armed, "Let the driver bind its controller");

static int qcom_slim_ngd_ctrl_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	struct qcom_slim_ngd_ctrl *ctrl;
	struct resource *remote;
	int irq;
	int ret;
	struct pdr_service *pds;

	if (!READ_ONCE(armed))
		return -ENODEV;

''', 'if (!READ_ONCE(armed))')
edit(NGD, '''	if (IS_ERR(ctrl->base))
		return PTR_ERR(ctrl->base);

	irq = platform_get_irq(pdev, 0);
''', '''	if (IS_ERR(ctrl->base))
		return PTR_ERR(ctrl->base);

	remote = platform_get_resource_byname(pdev, IORESOURCE_MEM, "slimbus_remote_mem");
	if (remote) {
		if (resource_size(remote) < QCOM_SLIM_NGD_RX_BUF_SIZE + QCOM_SLIM_NGD_TX_BUF_SIZE)
			return dev_err_probe(dev, -EINVAL, "remote memory too small\\n");
		ctrl->remote_buf = devm_ioremap_resource(dev, remote);
		if (IS_ERR(ctrl->remote_buf))
			return PTR_ERR(ctrl->remote_buf);
		ctrl->remote_buf_phys = remote->start;
	}

	irq = platform_get_irq(pdev, 0);
''', '"slimbus_remote_mem"')

# --- the first byte of a channel's definition: data format, then the low five bits of the logical address
edit(NGD, '''			wbuf[txn.msg->num_bytes++] = sdev->laddr;
			wbuf[txn.msg->num_bytes] = rt->bps >> 2 |
''', '''			/* tf2: the address has five bits here, the data format the other three */
			wbuf[txn.msg->num_bytes++] = port->ch.data_fmt << 5 | (sdev->laddr & 0x1f);
			wbuf[txn.msg->num_bytes] = rt->bps >> 2 |
''', 'the address has five bits here')

# --- a stream's channels removed at the ADSP when it ends
edit(NGD, '''static int qcom_slim_ngd_get_laddr(struct slim_controller *ctrl,
''', '''/* tf2: enum slim_ch_control of the vendor's slimbus.h, in the top two bits of the message's first byte */
#define SLIM_CH_REMOVE	2

static int qcom_slim_ngd_disable_stream(struct slim_stream_runtime *rt)
{
	struct slim_device *sdev = rt->dev;
	struct slim_controller *ctrl = sdev->ctrl;
	u8 wbuf[SLIM_MSGQ_BUF_LEN];
	u8 rbuf[SLIM_MSGQ_BUF_LEN];
	struct slim_val_inf msg = { .wbuf = wbuf, .rbuf = rbuf };
	struct slim_msg_txn txn = {
		.mt = SLIM_MSG_MT_DEST_REFERRED_USER,
		.dt = SLIM_MSG_DEST_LOGICALADDR,
		.la = SLIM_LA_MGR,
		.msg = &msg,
	};
	int i, ret;

	ret = slim_alloc_txn_tid(ctrl, &txn);
	if (ret)
		goto log;
	wbuf[msg.num_bytes++] = SLIM_CH_REMOVE << 6 | (sdev->laddr & 0x1f);
	wbuf[msg.num_bytes++] = txn.tid;
	for (i = 0; i < rt->num_ports; i++)
		wbuf[msg.num_bytes++] = rt->ports[i].ch.id;
	txn.mc = SLIM_USR_MC_CHAN_CTRL;
	txn.rl = msg.num_bytes + 4;
	ret = qcom_slim_ngd_xfer_msg_sync(ctrl, &txn);
	if (ret)
		goto err;

	ret = slim_alloc_txn_tid(ctrl, &txn);
	if (ret)
		goto log;
	wbuf[0] = txn.tid;
	wbuf[1] = sdev->laddr;
	msg.num_bytes = 2;
	txn.mc = SLIM_USR_MC_RECONFIG_NOW;
	txn.rl = msg.num_bytes + 4;
	ret = qcom_slim_ngd_xfer_msg_sync(ctrl, &txn);
	if (!ret)
		return 0;
err:
	slim_free_txn_tid(ctrl, &txn);
log:
	dev_err(&sdev->dev, "channels not removed (%d)\\n", ret);
	return ret;
}

static int qcom_slim_ngd_get_laddr(struct slim_controller *ctrl,
''', 'static int qcom_slim_ngd_disable_stream(')
edit(NGD, '''	ctrl->ctrl.enable_stream = qcom_slim_ngd_enable_stream;
''', '''	ctrl->ctrl.enable_stream = qcom_slim_ngd_enable_stream;
	ctrl->ctrl.disable_stream = qcom_slim_ngd_disable_stream;	/* tf2 */
''', 'ctrl->ctrl.disable_stream = qcom_slim_ngd_disable_stream;')

# --- the test aid and the switchable debug messages
with open(os.path.join(SRC, 'slim-enum.c')) as f:
    text = f.read()
dst = R + 'drivers/slimbus/slim-enum.c'
if not os.path.exists(dst) or open(dst).read() != text:   # an unchanged copy keeps make from rebuilding it
    with open(dst, 'w') as f:
        f.write(text)
A = '# SLIMbus controllers\nconfig SLIM_QCOM_NGD_CTRL\n'
edit(R + 'drivers/slimbus/Kconfig', A, '''config SLIM_ENUM_DEBUGFS
	bool "SLIMbus enumeration in debugfs"
	depends on SLIMBUS=y && DEBUG_FS
	help
	  /sys/kernel/debug/slim-enum: the logical address of each SLIMbus device of the device tree and its
	  hardware revision registers, asked for on every read.

''' + A, 'config SLIM_ENUM_DEBUGFS\n')
A = '\n#Controllers\n'
edit(R + 'drivers/slimbus/Makefile', A, '''slimbus-$(CONFIG_SLIM_ENUM_DEBUGFS)	+= slim-enum.o
ccflags-$(CONFIG_DYNAMIC_DEBUG_CORE)	+= -DDYNAMIC_DEBUG_MODULE
''' + A, 'slim-enum.o')
print('slimbus: LPASS memory for bam_dma and qcom-ngd-ctrl, off until armed, slim-enum')
