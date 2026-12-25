# SPDX-License-Identifier: GPL-2.0-only
"""hci_qca: the Bluetooth chip binds once the root filesystem is mounted, and the bytes it sends while
it boots are not taken for HCI frames.

  python3 apply-hci-qca.py <tree>     tree: the kernel source (lts/fetch-kernel.sh passes it)

Deferred binding. hci_qca powers a WCN399x up and downloads its rampatch and NVM as soon as the serdev
device binds, which for a built-in driver is during boot, from the initramfs. The firmware lives on the
root filesystem (qca/apbtfw*.tlv, qca/apnv*.bin), so that setup failed and left hci0 without a
controller. The new parameter qca_defer (hci_uart.qca_defer=1 on the command line, writable in
/sys/module/hci_uart/parameters) makes the probe reject the device while it is set: -ENODEV, which the
driver core takes as "no match" and logs at debug level only. tf2-bluetooth in the rootfs clears it
and binds the device through /sys/bus/serial/drivers_probe.

Power-on noise. qca_regulator_init switches the rails on, sends the power pulses and reopens the port,
which discards whatever the controller sent until then. Bytes that arrive before the reopen (the WCN3988
sends some during its 100 ms boot after the power-on pulse) went to the H4 parser, which logged
"Frame reassembly failed (-84)" on every power-up. qca_recv now drops data while the power-on
sequence runs (flag QCA_POWERING_ON).

Hands-free audio. The WCN3988 passes SCO audio through its SLIMbus port (HCI data path 1), not over HCI. The
capability QCA_CAP_HFP_HW_OFFLOAD, which the driver has for other chips, gives hci0 a data path id, so the socket
option BT_CODEC can ask for that path once the experimental feature "offload codecs" is on. Other SCO sockets
keep path 0.

Running it again changes nothing.
"""
from tf2patch import edit, tree

R = tree('apply-hci-qca.py') + 'drivers/bluetooth/'

edit(R + 'hci_qca.c', '''static int qca_serdev_probe(struct serdev_device *serdev)
{
	struct qca_serdev *qcadev;
	struct hci_dev *hdev;
	const struct qca_device_data *data;
	int err;
''', '''/* tf2: no binding while set, so the firmware download waits for the root filesystem */
static bool qca_defer;
module_param(qca_defer, bool, 0644);
MODULE_PARM_DESC(qca_defer, "Reject the devices while set; bind them later through sysfs");

static int qca_serdev_probe(struct serdev_device *serdev)
{
	struct qca_serdev *qcadev;
	struct hci_dev *hdev;
	const struct qca_device_data *data;
	int err;

	if (READ_ONCE(qca_defer))
		return -ENODEV;
''', 'qca_defer')

edit(R + 'hci_qca.c', '''	QCA_ROM_FW,
	QCA_DEBUGFS_CREATED,
};
''', '''	QCA_ROM_FW,
	QCA_DEBUGFS_CREATED,
	QCA_POWERING_ON,	/* tf2: rails, pulses and port reopen of qca_regulator_init */
};
''', 'QCA_POWERING_ON,\t/* tf2')

edit(R + 'hci_qca.c', '''	if (!test_bit(HCI_UART_REGISTERED, &hu->flags))
		return -EUNATCH;

	qca->rx_skb = h4_recv_buf(hu, qca->rx_skb, data, count,
''', '''	if (!test_bit(HCI_UART_REGISTERED, &hu->flags))
		return -EUNATCH;

	/* tf2: what the controller sends while it boots is no HCI traffic; the port reopen drops it too */
	if (test_bit(QCA_POWERING_ON, &qca->flags))
		return count;

	qca->rx_skb = h4_recv_buf(hu, qca->rx_skb, data, count,
''', 'QCA_POWERING_ON, &qca->flags))\n\t\treturn count;')

edit(R + 'hci_qca.c', '''	case QCA_WCN7850:
		ret = qca_regulator_init(hu);
		break;
''', '''	case QCA_WCN7850:
		set_bit(QCA_POWERING_ON, &qca->flags);
		ret = qca_regulator_init(hu);
		clear_bit(QCA_POWERING_ON, &qca->flags);
		break;
''', 'set_bit(QCA_POWERING_ON')

edit(R + 'hci_qca.c', '''static const struct qca_device_data qca_soc_data_wcn3988 __maybe_unused = {
	.soc_type = QCA_WCN3988,
''', '''static const struct qca_device_data qca_soc_data_wcn3988 __maybe_unused = {
	.soc_type = QCA_WCN3988,
	.capabilities = QCA_CAP_HFP_HW_OFFLOAD,	/* tf2: SCO audio on the SLIMbus port, data path 1 */
''', 'SCO audio on the SLIMbus port')
print('hci_qca: hci_uart.qca_defer holds the binding back, power-on noise dropped, SCO data path 1 for the WCN3988')
