# SPDX-License-Identifier: GPL-2.0-only
"""patch/apply-boot-wdt.py on stand-in trees shaped like the 6.1 fork and the mainline LTS kernel: the
watchdog is built in, the sm6225.dtsi fixes apply only where that file exists, a second run changes
nothing and a tree with the old boot markers is refused."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

CC = shutil.which('cc')
# kernel interfaces tf2wdt.c uses, for a host build: writes go to a log, early_ioremap records its address
SHIM = r"""
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef uint32_t u32;
#define __iomem
#define __init
#define pr_info(...) printf("log: " __VA_ARGS__)
#define early_param(name, fn) int (*early_##fn)(char *) = fn; const char *early_name_##fn = name;
static unsigned char regs[0x1000];
static void writel(u32 v, volatile void *a)
{
	unsigned char *p = (unsigned char *)a;
	if (p >= regs && p < regs + sizeof(regs))
		printf("writel 0x%x 0x%x\n", (unsigned)(p - regs), v);
}
static void *early_ioremap(unsigned long p, unsigned long n) { printf("early_ioremap 0x%lx 0x%lx\n", p, n); return regs; }
static void early_iounmap(void *a, unsigned long n) { printf("early_iounmap 0x%lx\n", n); }
static int kstrtou(const char *s, unsigned int base, unsigned long *r)
{ char *e; if (!*s) return -EINVAL; *r = strtoul(s, &e, base); return *e ? -EINVAL : 0; }
static int kstrtouint(const char *s, unsigned int base, unsigned int *r)
{ unsigned long v; int e = kstrtou(s, base, &v); *r = v; return e; }
"""
HARNESS = r"""
#include "tf2wdt.c"
int main(int argc, char **argv)
{
	printf("param %s\n", early_name_tf2_wdt_setup);
	for (int i = 1; i < argc; i++)
		printf("rc %d\n", early_tf2_wdt_setup(argv[i]));
	return 0;
}
"""

ROOT = os.path.join(os.path.dirname(__file__), '..')
SCRIPT = os.path.join(ROOT, 'patch', 'apply-boot-wdt.py')

MAKEFILE = 'obj-y                          := main.o version.o\n'
LTS_618 = {'init/Makefile': MAKEFILE, 'init/main.c': 'void start_kernel(void)\n{\n}\n'}
FORK_61 = dict(LTS_618, **{
    'arch/arm64/boot/dts/qcom/sm6225.dtsi': (
        '#include <dt-bindings/clock/qcom,gcc-sm6125.h>\n'
        'compatible = "qcom,gcc-sm6125";\n'
        'power-domains = <&gcc USB30_PRIM_GDSC>;\n'
        'usb3: usb@4e00000 {\n\t\t\tcompatible = "qcom,sm6125-dwc3", "qcom,dwc3";\n\t\t\treg = <0x4e00000 0x100000>;\n'
        'reg = <0x4e00000 0xe000>;\n'),
})


def make_tree(files):
    tree = tempfile.mkdtemp()
    for path, text in files.items():
        os.makedirs(os.path.dirname(os.path.join(tree, path)), exist_ok=True)
        with open(os.path.join(tree, path), 'w') as f:
            f.write(text)
    return tree


def run(tree):
    r = subprocess.run([sys.executable, SCRIPT, tree], capture_output=True, text=True)
    if r.returncode:
        raise AssertionError(r.stderr)
    return r.stdout


def read(tree, path):
    with open(os.path.join(tree, path)) as f:
        return f.read()


def snapshot(tree):
    out = {}
    for d, _, names in os.walk(tree):
        for n in names:
            p = os.path.join(d, n)
            out[os.path.relpath(p, tree)] = read(tree, os.path.relpath(p, tree))
    return out


class ApplyBootWdtLts(unittest.TestCase):
    def setUp(self):
        self.tree = make_tree(LTS_618)

    def tearDown(self):
        shutil.rmtree(self.tree)

    def test_only_the_watchdog_is_added(self):
        out = run(self.tree)
        self.assertEqual(sorted(snapshot(self.tree)), ['init/Makefile', 'init/main.c', 'init/tf2wdt.c'])
        self.assertIn(':= main.o tf2wdt.o version.o', read(self.tree, 'init/Makefile'))
        self.assertEqual(read(self.tree, 'init/main.c'), LTS_618['init/main.c'])
        self.assertIn('early_param("tf2wdt", tf2_wdt_setup);', read(self.tree, 'init/tf2wdt.c'))
        self.assertNotIn('gcc -> sm6115', out)

    def test_second_run_changes_nothing(self):
        run(self.tree)
        once = snapshot(self.tree)
        run(self.tree)
        self.assertEqual(snapshot(self.tree), once)

    def test_refuses_a_tree_with_the_boot_markers(self):
        with open(os.path.join(self.tree, 'init/tf2mark.c'), 'w') as f:
            f.write('/* markers */\n')
        before = snapshot(self.tree)
        with self.assertRaisesRegex(AssertionError, 'delete the tree and unpack it again'):
            run(self.tree)
        self.assertEqual(snapshot(self.tree), before)


@unittest.skipUnless(CC, 'needs a host C compiler')
class Tf2wdt(unittest.TestCase):
    """tf2wdt= from the generated tf2wdt.c, built on the host against SHIM."""

    @classmethod
    def setUpClass(cls):
        cls.tree = make_tree(LTS_618)
        run(cls.tree)
        inc = os.path.join(cls.tree, 'shim')
        os.makedirs(os.path.join(inc, 'linux'))
        for h in ('io', 'types', 'init', 'kstrtox', 'printk'):
            with open(os.path.join(inc, 'linux', h + '.h'), 'w') as f:
                f.write('#include "../shim.h"\n')
        with open(os.path.join(inc, 'shim.h'), 'w') as f:
            f.write('#pragma once\n' + SHIM)
        with open(os.path.join(cls.tree, 'init', 'harness.c'), 'w') as f:
            f.write(HARNESS)
        cls.exe = os.path.join(cls.tree, 'harness')
        subprocess.run([CC, '-std=gnu11', '-w', '-I', inc, '-o', cls.exe, os.path.join(cls.tree, 'init', 'harness.c')],
                       check=True)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tree)

    def setup(self, *arg):
        out = subprocess.run([self.exe, *arg], capture_output=True, text=True, check=True).stdout.splitlines()
        self.assertEqual(out[0], 'param tf2wdt')
        return out[1:]

    def arm(self, ticks):
        return ['early_ioremap 0xf017000 0x1000', 'writel 0x8 0x0', f'writel 0x10 {ticks}', f'writel 0x14 {ticks}',
                'writel 0x4 0x1', 'writel 0x8 0x1', 'early_iounmap 0x1000']

    def test_arms_bark_bite_reset_then_enable(self):
        out = self.setup('30')
        self.assertEqual(out[:-2], self.arm('0xf0000'))           # 30 * 32768
        self.assertEqual(out[-2:], ['log: tf2: APSS watchdog armed, bite after 30 s', 'rc 0'])

    def test_clamps_to_the_20_bit_counter(self):
        out = self.setup('60')
        self.assertEqual(out[:-2], self.arm('0xf8000'))           # 31 s, the most 0xfffff ticks hold
        self.assertIn('bite after 31 s', out[-2])

    def test_rejects_zero_and_garbage_without_touching_the_watchdog(self):
        for arg in ('0', 'x', '30s', ''):
            self.assertEqual(self.setup(arg), [f'rc {-22}'], arg)


class ApplyBootWdtFork61(unittest.TestCase):
    def setUp(self):
        self.tree = make_tree(FORK_61)

    def tearDown(self):
        shutil.rmtree(self.tree)

    def test_dtsi_fixes(self):
        out = run(self.tree)
        dtsi = read(self.tree, 'arch/arm64/boot/dts/qcom/sm6225.dtsi')
        self.assertIn('compatible = "qcom,gcc-sm6115";', dtsi)
        self.assertIn('usb3: usb@4ef8800 {', dtsi)
        self.assertIn('reg = <0x04e00000 0xcd00>;', dtsi)
        self.assertIn('usb glue fixed', out)

    def test_second_run_changes_nothing(self):
        run(self.tree)
        once = snapshot(self.tree)
        run(self.tree)
        self.assertEqual(snapshot(self.tree), once)

    def test_refuses_unknown_source(self):
        with open(os.path.join(self.tree, 'init/Makefile'), 'w') as f:
            f.write('# not the Makefile\n')
        with self.assertRaises(AssertionError):
            run(self.tree)


if __name__ == '__main__':
    unittest.main()
