# SPDX-License-Identifier: GPL-2.0-only
"""patch/apply-ilitek-reset.py against the 6.18 driver's I2C transfer and reset."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
SCRIPT = os.path.join(ROOT, 'patch', 'apply-ilitek-reset.py')
FIXTURE = os.path.join(ROOT, 'tests', 'fixtures', 'ilitek_ts_i2c-6.18-excerpt.c')


CC = shutil.which('cc')
# the kernel interfaces of the excerpt; the chip answers from the transfer number `answers_at` on
HARNESS = r"""
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
typedef uint8_t u8; typedef uint16_t u16;
#define I2C_M_RD 1
#define ILITEK_TP_CMD_GET_PRL_VER 0x42
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
struct i2c_client { int addr; void *adapter; };
struct i2c_msg { int addr, flags, len; u8 *buf; };
struct ilitek_ts_data { struct i2c_client *client; void *reset_gpio; };
static unsigned long jiffies; static int transfers, answers_at;
#define msecs_to_jiffies(ms) ((unsigned long)(ms))
#define time_before(a, b) ((long)((a) - (b)) < 0)
static void msleep(int ms) { jiffies += ms; }
static void mdelay(int ms) { jiffies += ms; }
static void gpiod_set_value(void *g, int v) { (void)g; if (!v) jiffies = 0; }
static int i2c_transfer(void *a, struct i2c_msg *m, int n)
{ (void)a; (void)m; return ++transfers >= answers_at ? n : -ENXIO; }
#include "ilitek.c"
int main(int argc, char **argv)
{
	struct i2c_client c = { 0x41, 0 };
	struct ilitek_ts_data ts = { &c, argc > 3 ? 0 : &c };
	answers_at = atoi(argv[1]);
	ilitek_reset(&ts, atoi(argv[2]));
	printf("%lu %d\n", jiffies, transfers);
	return 0;
}
"""


class ApplyIlitekReset(unittest.TestCase):
    def setUp(self):
        self.tree = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tree)
        self.c = os.path.join(self.tree, 'drivers/input/touchscreen/ilitek_ts_i2c.c')
        os.makedirs(os.path.dirname(self.c))
        shutil.copy(FIXTURE, self.c)

    def run_patch(self):
        return subprocess.run([sys.executable, SCRIPT, self.tree], capture_output=True, text=True)

    def src(self):
        with open(self.c) as f:
            return f.read()

    @unittest.skipUnless(CC, 'needs a C compiler')
    def test_the_wait_ends_with_the_first_answer(self):
        self.assertEqual(self.run_patch().returncode, 0)
        shutil.copy(self.c, os.path.join(self.tree, 'ilitek.c'))
        main, exe = os.path.join(self.tree, 'main.c'), os.path.join(self.tree, 'main')
        with open(main, 'w') as f:
            f.write(HARNESS)
        subprocess.run([CC, '-w', '-o', exe, main], check=True)

        def reset(*args):   # (ms since the reset line went inactive, I2C transfers)
            return tuple(map(int, subprocess.run([exe, *map(str, args)], capture_output=True, text=True,
                                                 check=True).stdout.split()))
        self.assertEqual(reset(1, 1000), (15, 2))        # command and answer, 5 ms apart
        self.assertEqual(reset(20, 1000), (205, 21))     # 19 refused addresses first
        self.assertEqual(reset(10**6, 1000), (1000, 100))   # no answer: the driver's own time
        self.assertEqual(reset(10**6, 600), (600, 60))
        self.assertEqual(reset(1, 1000, 'no reset line'), (0, 0))

    def test_second_run_changes_nothing(self):
        self.assertEqual(self.run_patch().returncode, 0)
        once = self.src()
        self.assertEqual(self.run_patch().returncode, 0)
        self.assertEqual(self.src(), once)

    def test_refuses_unknown_source(self):
        with open(self.c, 'w') as f:
            f.write('/* not the driver */\n')
        self.assertNotEqual(self.run_patch().returncode, 0)


if __name__ == '__main__':
    unittest.main()
