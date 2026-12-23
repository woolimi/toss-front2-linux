# SPDX-License-Identifier: GPL-2.0-only
"""mkvb.sh (vendor_boot_x.img) rebuilds the 6.1 vendor_boot command line of build.sh.

build.sh's own command lines (6.1 and LTS) are checked on a run of build.sh in test_build_sh.py.
"""
import os
import re
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')


def read(name):
    return open(os.path.join(ROOT, name)).read()


class MkvbCmdline(unittest.TestCase):
    def mkvb(self):
        return re.search(r'^CL="([^"]*)"', read('mkvb.sh'), re.M).group(1).split()

    def test_same_base_as_build(self):
        m = re.search(r'--vendor_cmdline "([^"]*)"', read('build.sh'))
        build = m.group(1).replace('tf2.build=$(cat /tmp/build-stamp)', '').replace('${CMDLINE_LTS:+$CMDLINE_LTS }', '').replace('${3:+$3 }', '').replace('$2', 'ignore_loglevel')
        keep = re.search(r'CMDLINE_KEEP="([^"]*)"', read('build.sh')).group(1)
        build = build.replace('${CMDLINE_KEEP:+$CMDLINE_KEEP }', keep + ' ')
        self.assertEqual(build.split(), [a for a in self.mkvb() if a != '$1'])

    def test_deep_idle_on(self):
        self.assertFalse([a for a in self.mkvb() if a.startswith('cpuidle.')])


if __name__ == '__main__':
    unittest.main()
