# SPDX-License-Identifier: GPL-2.0-only
"""ilitek_ts_i2c: the wait after the touch controller's reset ends when the chip answers.

  python3 apply-ilitek-reset.py <tree>     tree: the kernel source (lts/fetch-kernel.sh passes it)

The driver waits a fixed 1000 ms at probe (600 ms at resume) before it talks to the chip, and the kernel does not
start init before that probe is done. The board's ILI2130 does not acknowledge its address until 194 to 206 ms
after the reset (12 resets) and from its first answer on returns the same versions, resolution and mode as later.
The patched wait asks for the protocol version every 10 ms and gives up at the driver's own time. Running it
again changes nothing.
"""
from tf2patch import edit, tree

F = tree('apply-ilitek-reset.py') + 'drivers/input/touchscreen/ilitek_ts_i2c.c'

edit(F, '''		gpiod_set_value(ts->reset_gpio, 0);
		mdelay(delay);
''', '''		gpiod_set_value(ts->reset_gpio, 0);
		ilitek_wait_ready(ts, delay);
''', '\t\tilitek_wait_ready(ts, delay);\n')
edit(F, '''static void ilitek_reset(struct ilitek_ts_data *ts, int delay)
''', '''/* The chip does not acknowledge its address until its firmware runs; longest_ms is the limit */
static void ilitek_wait_ready(struct ilitek_ts_data *ts, int longest_ms)
{
	unsigned long end = jiffies + msecs_to_jiffies(longest_ms);
	u8 cmd = ILITEK_TP_CMD_GET_PRL_VER;
	u8 ver[3];

	do {
		msleep(10);
		if (!ilitek_i2c_write_and_read(ts, &cmd, 1, 5, ver, sizeof(ver)))
			return;
	} while (time_before(jiffies, end));
}

static void ilitek_reset(struct ilitek_ts_data *ts, int delay)
''', 'static void ilitek_wait_ready(')
print('ilitek_ts_i2c: waits for the chip after a reset, not a fixed time')
