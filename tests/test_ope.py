# SPDX-License-Identifier: GPL-2.0-only
"""The camera's offline ISP: patch/apply-ope-khaje.py against excerpts of 6.18's V4L2 core and camss
build files, the board DTS node against the stock one and the clock table, and tools/ope-frame.py: its
parameter blocks and V4L2 structures against the C headers, its pictures against made-up frames (with
numpy)."""
import collections
import contextlib
import ctypes
import importlib.util
import io
import math
import mmap
import os
import re
import select
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
SCRIPT = os.path.join(ROOT, 'patch', 'apply-ope-khaje.py')
FIXTURES = os.path.join(ROOT, 'tests', 'fixtures')
STOCK = subprocess.run(['sh', '-c', '. rootfs/config.sh; printf %s "$STOCK_FDT"'], cwd=ROOT,
                       capture_output=True, text=True, check=True).stdout   # the stock device tree
BUILD_IMAGE = 'tf2-build'
CAMSS = 'drivers/media/platform/qcom/camss/'
SOURCES = {'include/uapi/linux/videodev2.h': 'videodev2-6.18-excerpt.h',
           'drivers/media/v4l2-core/v4l2-ioctl.c': 'v4l2-ioctl-6.18-excerpt.c',
           'drivers/media/v4l2-core/Kconfig': 'v4l2-core-Kconfig-6.18-excerpt',
           'drivers/media/v4l2-core/Makefile': 'v4l2-core-Makefile-6.18-excerpt',
           CAMSS + 'Kconfig': 'camss-Kconfig-6.18-excerpt',
           CAMSS + 'Makefile': 'camss-Makefile-6.18-excerpt'}

_spec = importlib.util.spec_from_file_location('ope_frame', os.path.join(ROOT, 'tools', 'ope-frame.py'))
of = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(of)
np = of.np


def read(*path):
    with open(os.path.join(ROOT, *path)) as f:
        return f.read()


def body(text, header):
    """The function or node whose header line contains `header`, to its closing brace at the same indent."""
    start = text.rindex('\n', 0, text.index(header)) + 1
    indent = re.match(r'\s*', text[start:]).group()
    return text[start:text.index('\n' + indent + '}', start) + 1]


def docker_has(image):
    try:
        return subprocess.run(['docker', 'image', 'inspect', image], capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


class ApplyOpeKhaje(unittest.TestCase):
    def setUp(self):
        self.tree = tempfile.mkdtemp()
        for path, fixture in SOURCES.items():
            os.makedirs(os.path.dirname(os.path.join(self.tree, path)), exist_ok=True)
            shutil.copy(os.path.join(FIXTURES, fixture), os.path.join(self.tree, path))

    def tearDown(self):
        shutil.rmtree(self.tree)

    def run_patch(self):
        return subprocess.run([sys.executable, SCRIPT, self.tree], capture_output=True, text=True)

    def src(self, path):
        with open(os.path.join(self.tree, path)) as f:
            return f.read()

    def files(self):
        paths = [os.path.relpath(os.path.join(d, f), self.tree) for d, _, fs in os.walk(self.tree) for f in fs]
        return {p: (os.stat(os.path.join(self.tree, p)).st_mtime_ns, self.src(p)) for p in paths}

    def test_hooks(self):
        r = self.run_patch()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('source "drivers/media/platform/qcom/camss/ope/Kconfig"\n', self.src(CAMSS + 'Kconfig'))
        self.assertIn('obj-$(CONFIG_VIDEO_QCOM_CAMSS_OPE) += ope/\n', self.src(CAMSS + 'Makefile'))
        self.assertIn('config V4L2_ISP\n\ttristate\n', self.src('drivers/media/v4l2-core/Kconfig'))
        self.assertIn('obj-$(CONFIG_V4L2_ISP) += v4l2-isp.o\n', self.src('drivers/media/v4l2-core/Makefile'))
        self.assertIn("#define V4L2_META_FMT_QCOM_ISP_PARAMS\tv4l2_fourcc('Q', 'C', 'I', 'P')",
                      self.src('include/uapi/linux/videodev2.h'))
        self.assertIn('case V4L2_META_FMT_QCOM_ISP_PARAMS:', self.src('drivers/media/v4l2-core/v4l2-ioctl.c'))

    def test_sources_keep_their_licence_and_only_two_change(self):
        self.assertEqual(self.run_patch().returncode, 0)
        places = {'camss-config.h': 'include/uapi/linux/media/qcom/', 'uapi-v4l2-isp.h': 'include/uapi/linux/media/',
                  'media-v4l2-isp.h': 'include/media/', 'v4l2-isp.c': 'drivers/media/v4l2-core/'}
        for name in os.listdir(os.path.join(ROOT, 'patch', 'ope')):
            with self.subTest(name=name):
                orig = read('patch', 'ope', name)
                if name != 'Kconfig':
                    self.assertIn('SPDX-License-Identifier: GPL-2.0', orig.split('\n')[0])
                dst = places.get(name, CAMSS + 'ope/') + ('v4l2-isp.h' if name.endswith('v4l2-isp.h') else name)
                (self.assertNotEqual if name in ('core.c', 'Makefile') else self.assertEqual)(self.src(dst), orig)

    def test_driver_fits_6_18_and_waits_to_be_armed(self):
        self.assertEqual(self.run_patch().returncode, 0)
        s = self.src(CAMSS + 'ope/core.c')
        self.assertNotIn('client_info', s)
        self.assertIn('static bool armed;\n', s)
        probe = body(s, 'static int ope_probe(')
        self.assertLess(probe.index('if (!armed)\n\t\treturn 0;'), probe.index('kzalloc_obj'))
        # bound without a device behind it: unbind and system sleep have nothing to do
        for f in ('static void ope_remove(', 'static int ope_suspend(', 'static int ope_resume('):
            b = body(s, f)
            self.assertRegex(b, r'if \(!ope\)\n\t\treturn( 0)?;')
            self.assertLess(b.index('if (!ope)'), min(b.index(x) for x in ('disable_irq(', 'pm_runtime_force_') if x in b))

    def test_khaje_bus_clocks_follow_the_cx_vote(self):
        self.assertEqual(self.run_patch().returncode, 0)
        s = self.src(CAMSS + 'ope/core.c')
        self.assertIn('{ .compatible = "qcom,khaje-camss-ope", .data = &ope_khaje_bus_rates },', s)
        rates = body(s, 'ope_khaje_bus_rates = {')
        self.assertIn('.axi\t= 150 * HZ_PER_MHZ', rates)
        self.assertIn('.iface\t= 171428571', rates)
        # 300 MHz AXI at the probe only where there are no such rates
        power = body(s, 'static int ope_init_power(')
        self.assertRegex(power, r'\} else \{\n\t\tret = clk_set_rate\(axi_clk, OPE_AXI_CLK_RATE\);')
        adjust = body(s, 'static void ope_adjust_power(')
        order = [adjust.index(x) for x in ('ope_lower_clocks(ope);', 'dev_pm_opp_set_rate(ope->dev, pixclk)',
                                           'ope_raise_bus(ope);')]
        self.assertEqual(order, sorted(order))
        # the floor comes before the OPP is looked up
        self.assertLess(adjust.index('pixclk = max(pixclk, ope->bus_rates->min_core);'),
                        adjust.index('dev_pm_opp_find_freq_ceil('))
        # both bus clocks go down before the lowest OPP takes the vote with it
        lower = body(s, 'static void ope_lower_clocks(')
        self.assertEqual(lower.count('clk_set_rate('), 2)
        self.assertLess(lower.rindex('clk_set_rate('), lower.index('dev_pm_opp_set_rate('))
        # an unbind under a running stream lowers them too
        gone = body(s, 'static void ope_unregister(')
        order = [gone.index(x) for x in ('ope_lower_clocks(ope);', 'dev_pm_opp_set_rate(ope->dev, 0);',
                                         'v4l2_device_unregister(')]
        order[0] = gone.rindex('ope_lower_clocks(ope);')
        self.assertEqual(order, sorted(order))
        # and before the suspend can let go of the power domain with the vote
        self.assertLess(gone.index('ope_flush_hw(ope);'), gone.index('ope_lower_clocks(ope);'))
        self.assertLess(gone.index('ope_lower_clocks(ope);'), gone.index('pm_runtime_force_suspend('))
        self.assertEqual(gone.count('ope_lower_clocks(ope);'), 2)
        # what build.sh takes for the current driver is in it, and not in the source
        m = re.search(r"grep -q '([^']+)' drivers/media/platform/qcom/camss/ope/core\.c", read('build.sh'))
        self.assertIn(m.group(1), s)
        self.assertNotIn(m.group(1), read('patch', 'ope', 'core.c'))
        # it leaves runtime PM disabled once, so that the OPE can be bound again
        self.assertNotIn('devm_pm_runtime_enable(', s)
        self.assertRegex(s, r'if \(pm_runtime_enabled\(dev\)\)\n\t\tpm_runtime_disable\(dev\);')
        # the idle rates are read once, before anything raises them
        self.assertEqual(s.count('ope->idle_rates.axi = clk_get_rate('), 1)
        self.assertIn('ope->idle_rates.axi = clk_get_rate(', power)
        # the floor is an OPP of the board with the stock vote for these bus rates
        floor = int(re.search(r'\.min_core = (\d+) \* HZ_PER_MHZ', rates).group(1)) * 1000000
        self.assertRegex(read('lts', 'sm6225-toss-front2.dts'),
                         rf'opp-hz = /bits/ 64 <{floor}>;\n\s+required-opps = <&rpmpd_opp_svs>;')

    def test_second_run_changes_nothing(self):
        self.assertEqual(self.run_patch().returncode, 0)
        once = self.files()
        self.assertEqual(self.run_patch().returncode, 0)
        self.assertEqual(self.files(), once)

    def test_refuses_unknown_source(self):
        for path in SOURCES:
            with self.subTest(path=path):
                shutil.rmtree(self.tree)
                self.setUp()
                with open(os.path.join(self.tree, path), 'w') as f:
                    f.write('not the 6.18 source\n')
                r = self.run_patch()
                self.assertNotEqual(r.returncode, 0)
                self.assertIn('not the source this patch is for', r.stderr)

    def test_fetch_kernel_applies_it_and_build_sh_looks_for_it(self):
        self.assertIn('python3 $T/patch/apply-ope-khaje.py /src/linux-$KVER\n', read('lts', 'fetch-kernel.sh'))
        b = read('build.sh')
        self.assertIn('cmp -s $T/patch/ope/v4l2-isp.c drivers/media/v4l2-core/v4l2-isp.c', b)
        self.assertEqual(self.run_patch().returncode, 0)
        for path in (CAMSS + 'ope/core.c', CAMSS + 'Makefile'):
            pat = re.search(r"grep -q (['\"])(.+?)\1 " + re.escape(path), b).group(2)
            self.assertIn(pat, self.src(path))

    def test_kconfig(self):
        k = read('lts', 'kconfig-required.txt')
        for name in ('VIDEO_QCOM_CAMSS_OPE', 'DYNAMIC_DEBUG_CORE'):
            self.assertRegex(k, rf'(?m)^CONFIG_{name}=y ')


SPLIT_HARNESS = '''
#include <stdint.h>
typedef uint32_t u32;
typedef uint64_t u64;
#define DIV_ROUND_UP(n, d)	(((n) + (d) - 1) / (d))
#define roundup(x, y)		(DIV_ROUND_UP(x, y) * (y))
#define rounddown(x, y)		((x) - (x) % (y))
#define min(a, b)		((a) < (b) ? (a) : (b))
#define max(a, b)		((a) > (b) ? (a) : (b))
#define div_u64(n, d)		((u64)(n) / (u32)(d))
#include "split.c"
unsigned int split(u32 src, u32 dst, u32 src_align, u32 dst_align, u32 min_w, u32 max_w, struct ope_span *spans,
		   unsigned int max_spans)
{
	return ope_split(src, dst, src_align, dst_align, min_w, max_w, spans, max_spans);
}
'''


class Span(ctypes.Structure):
    _fields_ = [(n, ctypes.c_uint32) for n in ('src_x', 'src_w', 'dst_x', 'dst_w', 'phase')]


@unittest.skipUnless(shutil.which('cc'), 'needs a C compiler')
class StripeSplit(unittest.TestCase):
    """patch/ope/split.h, compiled for this machine."""
    ONE = 1 << 21

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        cls.addClassCleanup(shutil.rmtree, cls.dir)
        with open(os.path.join(cls.dir, 'split.c'), 'w') as f:
            f.write(re.sub(r'#include <linux/.*\n', '', read('patch', 'ope', 'split.h')))
        with open(os.path.join(cls.dir, 'h.c'), 'w') as f:
            f.write(SPLIT_HARNESS)
        lib = os.path.join(cls.dir, 'split.so')
        r = subprocess.run(['cc', '-O2', '-Wall', '-Werror', '-shared', '-fPIC', '-o', lib,
                            os.path.join(cls.dir, 'h.c')], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        cls.lib = ctypes.CDLL(lib)
        core = read('patch', 'ope', 'core.c')
        cls.min_w, cls.max_w, cls.max_n = (int(re.search(rf'#define OPE_{n}\s+(\d+)\n', core).group(1))
                                           for n in ('STRIPE_MIN_W', 'STRIPE_MAX_W', 'MAX_STRIPE'))

    def split(self, src, dst, a=4, da=2):
        spans = (Span * self.max_n)()
        n = self.lib.split(src, dst, a, da, self.min_w, self.max_w, spans, self.max_n)
        return [tuple(getattr(s, f) for f, _ in Span._fields_) for s in spans[:n]]

    def check(self, src, dst, a, da):
        spans = self.split(src, dst, a, da)
        self.assertTrue(spans, 'no split')
        step, at = (src << 21) // dst, 0
        for src_x, src_w, dst_x, dst_w, phase in spans:
            self.assertEqual((dst_x, src_x % a, dst_x % da, dst_w % da), (at, 0, 0, 0))
            self.assertGreater(dst_w, 0)
            self.assertTrue(self.min_w <= src_w <= self.max_w and src_x + src_w <= src)
            # the stripe starts where the frame's scale puts its first pixel, less than one fetch unit early
            early = dst_x * src - src_x * dst
            self.assertTrue(0 <= early < a * dst)
            self.assertEqual(phase, (early << 21) // dst)
            # and holds the input of all its pixels, luma and chroma, from phase 0 and from its own phase
            for p in (0, phase):
                self.assertGreaterEqual(((src_w << 21) - p) // step, dst_w)
                self.assertGreaterEqual(((src_w // da << 21) - p // da) // step, dst_w // da)
            at += dst_w
        self.assertEqual(at, dst)
        return spans

    def test_every_output_width_of_the_sensor(self):
        for a, da in ((4, 2), (4, 1), (2, 2), (2, 1)):
            for dst in range(24, of.WIDTH + 1, da):
                with self.subTest(dst=dst, src_align=a, dst_align=da):
                    self.check(of.WIDTH, dst, a, da)

    def test_other_input_widths(self):
        for src in range(24, 5376 + 1, 124):
            for dst in range(max(24, src // 50 * 2), src + 1, 2 * max(1, src // 150)):
                # near the widest frames sixteen stripes leave no room to move the cuts
                if (self.max_w - 8) * dst // src // 2 * 2 * self.max_n < dst:
                    continue
                with self.subTest(src=src, dst=dst):
                    self.check(src, dst, 4, 2)

    def test_exact_scales_have_no_offset_at_all(self):
        for dst in (2592, 1296, 648, 324, 1944, 864, 640 * 2592 // 2560):
            with self.subTest(dst=dst):
                self.assertEqual({s[4] for s in self.check(of.WIDTH, dst, 4, 2)}, {0})
        self.assertEqual(len(self.split(of.WIDTH, 648)), 8)
        self.assertEqual(len(self.split(5376, 5376)), 16)

    def test_impossible_sizes(self):
        for src, dst in ((2592, 0), (2592, 2594), (2592, 647), (8, 8), (5380, 5380)):
            with self.subTest(src=src, dst=dst):
                self.assertEqual(self.split(src, dst), [])

    def test_the_driver_uses_it(self):
        t = ApplyOpeKhaje()
        t.setUp()
        self.addCleanup(t.tearDown)
        self.assertEqual(t.run_patch().returncode, 0)
        s = t.src(CAMSS + 'ope/core.c')
        for gone in ('ope_split_stripes', 'ope_calc_h_scale', 'widths[', 'x_out_c'):
            self.assertNotIn(gone, s)
        gen = body(s, 'static int ope_gen_stripes(')
        self.assertIn('h_scale = DS_Q21(crop->width, compose->width);', gen)
        self.assertIn('stripe->src.addr = src + spans[i].src_x * fi->fmt->depth / 8;', gen)
        self.assertIn('stripe->src.width = spans[i].src_w;', gen)
        dsc = body(s, 'static void ope_gen_stripe_dsc(')
        self.assertIn('dsc_y->output_width  = span->dst_w;', dsc)
        self.assertIn('dsc_c->output_width  = span->dst_w / c_hsub;', dsc)
        self.assertIn('dsc_y->phase_init_h = span->phase;', dsc)
        self.assertIn('DS_RESOLUTION(dsc->phase_step_h & GENMASK(29, 0),', s)
        self.assertIn('dsc_c->phase_init_h = span->phase / c_hsub;', dsc)


class BoardNode(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.node = body(read('lts', 'sm6225-toss-front2.dts'), 'isp@5c42000 {')

    def regs(self):
        r = re.findall(r'<0x0 (0x[0-9a-f]+) 0x0 (0x[0-9a-f]+)>', self.node)
        names = re.findall(r'"(\w+)"', self.node[self.node.index('reg-names'):self.node.index('clocks')])
        return dict(zip(names, ((int(a, 16), int(n, 16)) for a, n in r), strict=True))

    def test_every_rate_is_one_of_the_clock_table(self):
        gcc = read('patch', 'apply-gcc-khaje.py')
        table = gcc[gcc.index('khaje_ftbl_gcc_camss_ope_clk_src[] = {'):]
        rates = re.findall(r'F\((\d+),', table[:table.index('};')])
        opps = re.findall(r'opp-(\d+) \{\n\s+opp-hz = /bits/ 64 <(\d+)>;\n\s+required-opps = <&rpmpd_opp_(\w+)>', self.node)
        self.assertTrue(all(a == b and a in rates for a, b, _ in opps))
        self.assertEqual([lv for _, _, lv in opps], ['min_svs', 'svs', 'svs_plus', 'nom'])

    @unittest.skipUnless(os.path.exists(STOCK), 'needs the stock device tree')
    def test_against_stock(self):
        with open(STOCK) as f:
            stock = f.read()
        ope = body(stock, 'qcom,ope@')
        have = self.regs()
        cells = [int(x, 16) for x in re.search(r'\n\s+reg = <([^>]+)>', ope).group(1).split()]
        want = set(zip(cells[0::2], cells[1::2]))
        self.assertLessEqual({have[n] for n in ('top', 'qos', 'pipeline', 'bus_read', 'bus_write')}, want)
        self.assertIn(f'interrupts = <0x00 {209:#x} 0x01>;', ope)
        self.assertIn('GIC_SPI 209 IRQ_TYPE_EDGE_RISING', self.node)


class ParameterBlocks(unittest.TestCase):
    def test_white_balance_and_black_level(self):
        b = of.wb_block(1.5, 1, 2.25)
        self.assertEqual((b.r_gain, b.g_gain, b.b_gain), (1536, 1024, 2304))
        self.assertEqual({b.r_sub, b.g_sub, b.b_sub}, {4100})        # 64 of 1023 at 16 bits
        self.assertEqual((b.r_add, b.g_add, b.b_add), (0, 0, 0))
        self.assertEqual(of.wb_block(100, 1, 1).r_gain, 0x7fff)

    def test_matrix_is_in_the_hardware_order(self):
        b = of.ccm_block()
        self.assertEqual([list(x) for x in (b.a, b.b, b.c, b.k)], [[256, 0, 0], [0, 256, 0], [0, 0, 256], [0, 0, 0]])
        # red out of green in: the third output channel's coefficient on the green input
        b = of.ccm_block(((1, 0.5, 0), (0, 1, 0), (0, 0, 1)))
        self.assertEqual((list(b.a), list(b.c)), ([256, 0, 128], [0, 0, 256]))
        with self.assertRaises(ValueError):
            of.ccm_block(((9, 0, 0), (0, 1, 0), (0, 0, 1)))

    def test_gamma(self):
        g = list(of.gamma_block().glut)
        self.assertEqual((g[0], g[255]), (0, 255))
        self.assertEqual(g, sorted(g))
        self.assertEqual(g[55], 128)                                 # sRGB middle grey

    def test_buffer(self):
        buf = of.params_buffer([of.wb_block(1, 1, 1), of.ccm_block(), of.gamma_block()])
        version, size = struct.unpack_from('<II', buf)
        self.assertEqual((version, size), (1, len(buf) - 8))
        at, seen = 8, []
        while at < len(buf):
            t, flags, n = struct.unpack_from('<HHI', buf, at)
            self.assertEqual((flags, n % 8), (2, 0))
            seen.append(t)
            at += n
        self.assertEqual((at, seen), (len(buf), [1, 3, 4]))


@unittest.skipUnless(docker_has(BUILD_IMAGE), f'needs Docker and the {BUILD_IMAGE} image')
class AgainstTheHeaders(unittest.TestCase):
    """Sizes, offsets and numbers as gcc sees them on arm64."""
    TYPES = {'v4l2_isp_block_header': of.BlockHeader, 'camss_params_wb_gain': of.WbGain,
             'camss_params_color_correct': of.ColorCorrect, 'camss_params_gamma': of.Gamma,
             'v4l2_format': of.Format, 'v4l2_pix_format_mplane': of.PixMp, 'v4l2_plane_pix_format': of.PlaneFmt,
             'v4l2_requestbuffers': of.RequestBuffers, 'v4l2_plane': of.Plane, 'v4l2_buffer': of.Buffer,
             'v4l2_mbus_framefmt': of.MbusFmt, 'v4l2_subdev_format': of.SubdevFormat, 'v4l2_rect': of.Rect,
             'v4l2_subdev_selection': of.SubdevSelection, 'v4l2_streamparm': of.StreamParm,
             'v4l2_exportbuffer': of.ExportBuffer, 'v4l2_control': of.Control, 'v4l2_queryctrl': of.QueryCtrl}
    SKIP = {'reserved', 'reserved2', 'raw', '_pad', 'capability', 'outputmode', 'numerator', 'denominator'}
    NUMBERS = {'VIDIOC_S_FMT': of.S_FMT, 'VIDIOC_REQBUFS': of.REQBUFS, 'VIDIOC_QUERYBUF': of.QUERYBUF,
               'VIDIOC_QBUF': of.QBUF, 'VIDIOC_DQBUF': of.DQBUF, 'VIDIOC_STREAMON': of.STREAMON,
               'VIDIOC_STREAMOFF': of.STREAMOFF, 'VIDIOC_S_PARM': of.S_PARM,
               'VIDIOC_EXPBUF': of.EXPBUF, 'VIDIOC_G_CTRL': of.G_CTRL, 'VIDIOC_S_CTRL': of.S_CTRL,
               'VIDIOC_QUERYCTRL': of.QUERYCTRL, 'V4L2_MEMORY_DMABUF': of.MEMORY_DMABUF,
               'V4L2_CID_EXPOSURE': of.CID_EXPOSURE, 'V4L2_CID_ANALOGUE_GAIN': of.CID_ANALOGUE_GAIN,
               'VIDIOC_SUBDEV_S_FMT': of.SUBDEV_S_FMT, 'VIDIOC_SUBDEV_S_SELECTION': of.SUBDEV_S_SELECTION,
               'V4L2_BUF_TYPE_VIDEO_CAPTURE_MPLANE': of.VIDEO_CAPTURE_MPLANE,
               'V4L2_BUF_TYPE_VIDEO_OUTPUT_MPLANE': of.VIDEO_OUTPUT_MPLANE,
               'V4L2_BUF_TYPE_META_OUTPUT': of.META_OUTPUT, 'V4L2_MEMORY_MMAP': of.MEMORY_MMAP,
               'V4L2_FIELD_NONE': of.FIELD_NONE, 'V4L2_SUBDEV_FORMAT_ACTIVE': of.SUBDEV_ACTIVE,
               'V4L2_BUF_FLAG_ERROR': of.BUF_FLAG_ERROR, 'V4L2_SEL_TGT_CROP': of.SEL_CROP,
               'V4L2_SEL_TGT_COMPOSE': of.SEL_COMPOSE, 'MEDIA_BUS_FMT_SGRBG10_1X10': of.SGRBG10_1X10,
               'MEDIA_BUS_FMT_YUYV8_1_5X8': of.YUYV8_1_5X8, 'V4L2_PIX_FMT_SGRBG10P': of.FMT_SGRBG10P,
               'V4L2_PIX_FMT_NV12': of.FMT_NV12, 'V4L2_ISP_VERSION_V1': of.PARAMS_VERSION,
               'V4L2_ISP_PARAMS_FL_BLOCK_ENABLE': of.BLOCK_ENABLE, 'CAMSS_PARAMS_WB_GAIN': of.BLOCK_TYPE[of.WbGain],
               'CAMSS_PARAMS_COLOR_CORRECT': of.BLOCK_TYPE[of.ColorCorrect],
               'CAMSS_PARAMS_GAMMA': of.BLOCK_TYPE[of.Gamma]}

    def test_layout(self):
        want = {f'sizeof(struct {n})': ctypes.sizeof(t) for n, t in self.TYPES.items()}
        for n, t in self.TYPES.items():
            want.update({f'offsetof(struct {n}, {f[0]})': getattr(t, f[0]).offset
                         for f in t._fields_ if f[0] not in self.SKIP})
        want['offsetof(struct v4l2_streamparm, parm.output.timeperframe)'] = of.StreamParm.numerator.offset
        want['offsetof(struct v4l2_isp_buffer, data)'] = 8
        want.update(self.NUMBERS)
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, 'linux/media'))
            shutil.copy(os.path.join(ROOT, 'patch/ope/uapi-v4l2-isp.h'), os.path.join(d, 'linux/media/v4l2-isp.h'))
            shutil.copy(os.path.join(ROOT, 'patch/ope/camss-config.h'), d)
            with open(os.path.join(d, 't.c'), 'w') as f:
                f.write('#include <stddef.h>\n#include <stdio.h>\n#include <linux/videodev2.h>\n'
                        '#include <linux/v4l2-subdev.h>\n#include "camss-config.h"\nint main(void)\n{\n' +
                        ''.join(f'\tprintf("%lu\\n", (unsigned long)({e}));\n' for e in want) + '\treturn 0;\n}\n')
            r = subprocess.run(['docker', 'run', '--rm', '-v', f'{d}:/t:ro', BUILD_IMAGE, 'sh', '-c',
                                'gcc -D__counted_by\\(x\\)= -I/t -o /tmp/t /t/t.c && /tmp/t'],
                               capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(dict(zip(want, map(int, r.stdout.split()), strict=True)), want)


@unittest.skipUnless(np, 'needs numpy')
class Pictures(unittest.TestCase):
    @staticmethod
    def pack(px):
        p = px.reshape(of.HEIGHT, -1, 4)
        low = (p & 3) << np.array([0, 2, 4, 6])
        return np.concatenate([p >> 2, low.sum(2, keepdims=True)], 2).astype(np.uint8).tobytes()

    @staticmethod
    def flat(g, r, b):
        px = np.empty((of.HEIGHT, of.WIDTH), np.uint16)
        px[0::2, 0::2] = px[1::2, 1::2] = g
        px[0::2, 1::2], px[1::2, 0::2] = r, b
        return px

    def test_unpack(self):
        px = np.random.default_rng(1).integers(0, 1024, (of.HEIGHT, of.WIDTH), np.uint16)
        raw = self.pack(px)
        self.assertEqual(len(raw), of.STRIDE * of.HEIGHT)
        self.assertTrue((of.unpack10(raw) == px).all())

    def test_grey_world_makes_a_flat_frame_grey(self):
        px = self.flat(464, 264, 164)
        gains = of.grey_world(of.bayer_blocks(px))
        full = 1023 / 959
        for got, want in zip(gains, (2 * full, full, 4 * full)):
            self.assertTrue(math.isclose(got, want, rel_tol=1e-6))
        rgb = of.cpu_picture(px, gains)
        self.assertEqual(rgb.shape, (of.HEIGHT // 2, of.WIDTH // 2, 3))
        self.assertLessEqual(int(rgb.max()) - int(rgb.min()), 1)
        for bad in (64, 1023):
            with self.assertRaises(ValueError):
                of.grey_world(of.bayer_blocks(self.flat(bad, bad, bad)))

    def test_nv12(self):
        w, h, stride = 6, 4, 16
        data = np.full((h * 3 // 2, stride), 7, np.uint8)
        data[:h, :w] = 76
        data[h:, 0:w:2], data[h:, 1:w:2] = 85, 255                   # BT.601 full-range red
        rgb = of.nv12_rgb(*of.nv12_rows(data.tobytes(), stride, w, h))
        self.assertEqual(rgb.shape, (h, w, 3))
        self.assertTrue((abs(rgb.astype(int) - [254, 0, 0]) <= 1).all())

    def test_samples_are_blocks_of_the_frame(self):
        px = np.random.default_rng(2).integers(0, 1024, (of.HEIGHT, of.WIDTH), np.uint16)
        for got, want in zip(of.sample_blocks(self.pack(px), 16), of.bayer_blocks(px)):
            self.assertTrue((got == want[::16, ::32]).all())

    def test_auto_adjust(self):
        now = of.Sensor(1000, 1024, 2016, 1024, 16384)
        def step(level, s=now):
            return of.auto_adjust(of.bayer_blocks(self.flat(64 + level, 64 + level // 2, 64 + level // 4)), s)
        # on target (0.18 of full scale): only the white balance
        gains, *rest = step(184 * 959 // 1023)
        self.assertEqual(rest, [1000, 1024])
        self.assertTrue(math.isclose(gains[0], 2 * gains[1], rel_tol=0.02) and
                        math.isclose(gains[2], 4 * gains[1], rel_tol=0.03))
        # too dark: exposure first, then gain, at most twice as bright, never past the limits
        self.assertEqual(step(20)[1:], (2000, 1024))
        gains, exposure, gain = step(20, now._replace(exposure=2016))
        self.assertEqual((exposure, gain), (2016, 2048))
        self.assertEqual(step(0, now._replace(exposure=2016, gain=16384)), (of.NEUTRAL, 2016, 16384))
        # too bright: the gain goes down before the exposure
        self.assertEqual(step(900, now._replace(exposure=2016, gain=4096))[1:], (2016, 2048))
        self.assertEqual(step(900)[1:], (500, 1024))

    def test_auto_adjust_settles(self):
        for light in (0.002, 0.05, 3):
            s = of.Sensor(2016, 1024, 2016, 1024, 16384)
            for _ in range(12):
                level = min(light * s.exposure / 2016 * s.gain / 1024, 1)
                v = 64 + round(level * 959)
                _, e, g = of.auto_adjust(of.bayer_blocks(self.flat(v, v, v)), s)
                s = s._replace(exposure=e, gain=g)
            with self.subTest(light=light):
                level = light * s.exposure / 2016 * s.gain / 1024
                self.assertTrue(0.15 < level < 0.21 or s.gain == s.max_gain, (level, s))


class FakeQueue:
    """Queue of ope_stream() without a device: cameras fill their buffers at each poll, the OPE finishes one job."""

    def __init__(self, world, name):
        self.world, self.name, self.fd = world, name, len(world.queues) + 100
        self.maps, self.queued, self.done, self.on = [], [], [], False
        self.data, self.sequence, self.path = {}, 0, name
        world.queues[self.fd] = self

    def allocate(self, count, memory=of.MEMORY_MMAP):
        self.memory = memory
        if memory == of.MEMORY_MMAP:
            self.maps = [bytearray(of.STRIDE * of.HEIGHT if self.name[:3] in ('src', 'cam') else 24) for _ in range(count)]
        return count

    def export(self, index):
        fd = os.open(os.devnull, os.O_RDONLY)
        self.world.exported[fd] = (self.name, index)
        return fd

    def queue(self, index=0, data=None, dmabuf=None, used=0):
        assert index not in self.queued + [d.index for d in self.done], f'{self.name}: {index} queued twice'
        self.data[index] = data if dmabuf is None else self.world.exported[dmabuf]
        self.queued.append(index)

    def finish(self, error=False, skip=0):
        self.sequence += skip
        self.done.append(of.Done(self.queued.pop(0), error, self.sequence, 0.0))
        self.sequence += 1

    def dequeue(self, timeout=0):
        return self.done.pop(0)

    def ready_event(self):
        return select.POLLIN

    def stream(self, on):
        self.on = on

    def close(self):
        self.world.closed.append(self.name)


class FakeWorld:
    def __init__(self, cams, lose=(), camera_errors=(), ope_errors=(), silent=False):
        self.camera_errors, self.ope_errors, self.silent = camera_errors, ope_errors, silent
        self.queues, self.exported, self.closed, self.jobs, self.polls, self.watched = {}, {}, [], [], 0, []
        self.cams, self.lose = [], lose
        for c in cams:
            q = FakeQueue(self, f'cam{c}')
            q.allocate(of.CAMERA_BUFFERS)
            q.queued = list(range(of.CAMERA_BUFFERS))
            self.cams.append(q)
        self.src, self.par, self.dst = (FakeQueue(self, n) for n in ('src', 'par', 'dst'))
        self.dst.allocate(4)
        self.stride, self.bytes = 4, 24

    # stands in for Ope and for the select module's poll()
    def __call__(self, *_):
        self.ope = mock.Mock(src=self.src, par=self.par, dst=self.dst, queues=[self.src, self.par, self.dst],
                             stride=4, bytes=24, close=lambda: self.closed.append('ope'))
        return self.ope

    def register(self, fd, _):
        self.watched.append(self.queues[fd])

    def poll(self, _):
        self.polls += 1
        for q in self.cams:
            if q.on and q.queued:
                q.finish(error=self.polls in self.camera_errors, skip=self.polls in self.lose)
        if self.silent:
            return []
        if self.src.queued and self.dst.queued:
            self.jobs.append((self.src.data[self.src.queued[0]], self.par.data[self.par.queued[0]]))
            for q in (self.src, self.par, self.dst):
                q.finish(error=q is self.dst and len(self.jobs) in self.ope_errors)
        return [(q.fd, select.POLLIN) for q in self.watched if q.done]


@unittest.skipUnless(np, 'needs numpy')
class Streaming(unittest.TestCase):
    def run_stream(self, cams, count, faults={}, break_close=None, **kw):
        self.world = world = FakeWorld(cams, **faults)
        for q in world.cams:
            if q.name == break_close:
                q.close = mock.Mock(side_effect=OSError('STREAMOFF'))
        self.sensors = {c: mock.Mock(now=of.Sensor(2016, 1024, 2016, 1024, 16384)) for c in cams}
        fake_select = mock.Mock(poll=lambda: world, POLLIN=select.POLLIN, POLLOUT=select.POLLOUT)
        with mock.patch.multiple(of, open_cameras=lambda *_: world.cams, Ope=world, select=fake_select,
                                 SensorControls=self.sensors.get):
            return world, *of.ope_stream(cams, count, 4, 4, 30, [of.ccm_block(), of.gamma_block()], **kw)

    @staticmethod
    def blocks(buf):
        at, seen = 8, []
        while at < len(buf):
            t, _, n = struct.unpack_from('<HHI', buf, at)
            seen.append(t)
            at += n
        return seen

    def test_frames_go_through_in_order_without_a_copy(self):
        got = []
        world, frames, last, _ = self.run_stream([0], 40, sink=lambda cam, data, stride: got.append((cam, len(data), stride)))
        self.assertEqual([f.sequence for f in frames], list(range(40)))
        self.assertEqual([j[0] for j in world.jobs[:7]], [('cam0', i % of.CAMERA_BUFFERS) for i in range(7)])
        self.assertEqual(got, [(0, 24, 4)] * 40)
        self.assertEqual(list(last), [0])
        # the matrix and the curve once, the white balance with every frame
        self.assertEqual([self.blocks(p) for _, p in world.jobs[:3]], [[1, 3, 4], [1], [1]])
        self.assertEqual(world.closed[-1], 'ope')
        for fd in world.exported:
            with self.assertRaises(OSError):
                os.fstat(fd)

    def test_shared_buffer_has_its_length(self):
        # the kernel refuses more bytes used than the length the call gives
        q = of.Queue.__new__(of.Queue)
        q.path, q.type, q.memory = 'x', of.VIDEO_OUTPUT_MPLANE, of.MEMORY_DMABUF
        with mock.patch.object(q, 'ioctl') as ioctl:
            q.queue(3, dmabuf=7, used=1000)
        b = ioctl.call_args.args[1]
        plane = b.m.planes[0]
        self.assertEqual((b.index, b.memory, plane.m.fd, plane.bytesused, plane.length),
                         (3, of.MEMORY_DMABUF, 7, 1000, 1000))

    def test_two_cameras_share_the_ope(self):
        world, frames, last, _ = self.run_stream([0, 1], 60, auto=False)
        for cam in (0, 1):
            seq = [f.sequence for f in frames if f.cam == cam]
            self.assertEqual(seq, sorted(set(seq)))
            self.assertGreater(len(seq), 25)
        self.assertEqual(sorted(last), [0, 1])
        # a result is credited to the camera whose buffer was read
        self.assertEqual([j[0][0] for j in world.jobs[:60]], [f'cam{f.cam}' for f in frames])

    def test_copy(self):
        world, frames, *_ = self.run_stream([0], 5, copy=True)
        self.assertEqual((len(frames), world.exported), (5, {}))
        self.assertEqual(len(world.jobs[0][0]), of.STRIDE * of.HEIGHT)

    def test_lost_frames_are_reported(self):
        _, frames, _, bad = self.run_stream([0], 30, {'lose': (5, 9)})
        self.assertIn('30 frames', of.stream_report([0], frames, bad)[0])
        self.assertIn('2 lost in 2 gaps, 0 frames with an error', of.stream_report([0], frames, bad)[0])

    def test_camera_frames_with_an_error_are_counted(self):
        _, frames, _, bad = self.run_stream([0], 30, {'camera_errors': (4, 5, 12)})
        self.assertIn('3 lost in 2 gaps, 3 frames with an error', of.stream_report([0], frames, bad)[0])

    def test_failures_clean_up_everything(self):
        for faults, count, message in (({'camera_errors': range(1, 99)}, 30, 'in a row'),
                                       ({'ope_errors': (3,)}, 30, 'the OPE reported an error'),
                                       ({'silent': True}, 30, 'no frame after')):
            for broken in (None, 'cam0'):
                with self.subTest(message=message, broken=broken):
                    with self.assertRaises(OSError) as e:
                        self.run_stream([0, 1], count, faults, broken)
                    # the first failure stays visible when a close fails too
                    seen = e.exception if broken is None else e.exception.__context__
                    self.assertIn(message, str(seen))
                    self.assertEqual(self.world.closed, ['cam0', 'cam1', 'ope'][broken is not None:])
                    self.assertTrue(self.world.exported)
                    for fd in self.world.exported:
                        with self.assertRaises(OSError):
                            os.fstat(fd)
                    for s in self.sensors.values():
                        s.close.assert_called_once_with()

    def test_report_names_a_camera_without_a_frame(self):
        text = of.stream_report([0, 1], [of.Frame(0, 0, 0.0, 0.01, 0.03)], collections.Counter({1: 5}))
        self.assertEqual(text[1], 'camera 1: 0 frames, 5 frames with an error')

    def test_sensor_controls_are_put_back(self):
        found = {of.CID_EXPOSURE: 2000, of.CID_ANALOGUE_GAIN: 1024}
        for step in ('set', 'close'):
            for broken in found:
                now, failing = dict(found), set()

                def subdev(path, request, arg):
                    if request == of.S_CTRL:
                        if arg.id in failing:
                            raise OSError('S_CTRL')
                        now[arg.id] = arg.value
                    elif request == of.G_CTRL:
                        arg.value = now[arg.id]
                    return arg

                with self.subTest(step=step, broken=broken), \
                        mock.patch.multiple(of, subdev=subdev, nodes=lambda: {of.SENSORS[0]: 'x'}):
                    s = of.SensorControls(0)
                    if step == 'set':
                        failing.add(broken)
                        with self.assertRaises(OSError):
                            s.set(1000, 2048)
                        failing.clear()
                        s.close()
                        self.assertEqual(now, found)
                    else:
                        s.set(1000, 2048)
                        failing.add(broken)
                        with self.assertRaises(OSError):
                            s.close()
                        self.assertEqual([c for c in found if now[c] != found[c]], [broken])

    def test_queue_closes_under_a_live_array(self):
        q = of.Queue.__new__(of.Queue)
        q.on, q.maps, q.fd = False, [mmap.mmap(-1, 4096)], os.open(os.devnull, os.O_RDONLY)
        view = np.frombuffer(q.maps[0], np.uint8)
        q.close()
        self.assertEqual(view.size, 4096)
        with self.assertRaises(OSError):
            os.fstat(q.fd)

    def test_report(self):
        # 30 fps, each frame 20 ms in the OPE; the second waits 10 ms for the first
        f = [of.Frame(0, 0, 0.0, 0.01, 0.03), of.Frame(1, 0, 0.0, 0.02, 0.05), of.Frame(0, 1, 0.033, 0.043, 0.07)]
        text = of.stream_report([0, 1], f, collections.Counter())
        self.assertEqual(text[0], 'camera 0: 2 frames, 25.00 fps, 0 lost in 0 gaps, 0 frames with an error')
        self.assertIn('OPE: 3 frames, 50.00 fps', text)
        self.assertIn('time in the OPE: median 20.0, 95% 20.0, max 20.0 ms', text)

    def test_arguments(self):
        for args in (['--raw', 'x', '--stream', '5'], ['--camera', 'both'], ['--camera', '0', '--stream', '0'],
                     ['--camera', 'both', '--stream', '5', '--nv12', '-'], ['--camera', '0', '--copy'],
                     ['--camera', '0', '--stream', '5', '--blocks', 'gamma']):
            with self.subTest(args=args), self.assertRaises(SystemExit) as e, \
                    contextlib.redirect_stderr(io.StringIO()):
                of.main(args)
            self.assertEqual(e.exception.code, 2)


if __name__ == '__main__':
    unittest.main()
