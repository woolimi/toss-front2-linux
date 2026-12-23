# SPDX-License-Identifier: GPL-2.0-only
"""patch/apply-cpuidle-default-off.py against the three places it edits in cpuidle.c (6.1 and 6.18)."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(__file__), '..')
SCRIPT = os.path.join(ROOT, 'patch', 'apply-cpuidle-default-off.py')
FIXTURES = [os.path.join(ROOT, 'tests', 'fixtures', f) for f in ('cpuidle-6.1-excerpt.c', 'cpuidle-6.18-excerpt.c')]


def run_patch(tree):
    """The script with the tree as its argument (never the default, the real 6.1 tree)."""
    r = subprocess.run([sys.executable, SCRIPT, tree], capture_output=True, text=True)
    if r.returncode:
        raise AssertionError(r.stderr)


class ApplyCpuidleDefaultOff(unittest.TestCase):
    FIXTURE = FIXTURES[0]

    def setUp(self):
        self.tree = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.tree, 'drivers/cpuidle'))
        self.c = os.path.join(self.tree, 'drivers/cpuidle/cpuidle.c')
        shutil.copy(self.FIXTURE, self.c)

    def tearDown(self):
        shutil.rmtree(self.tree)

    def test_adds_param_and_condition(self):
        run_patch(self.tree)
        s = open(self.c).read()
        self.assertIn('static int default_off __read_mostly;', s)
        self.assertIn('if ((drv->states[i].flags & CPUIDLE_FLAG_OFF) || (default_off && i > 0))', s)
        self.assertIn('module_param(default_off, int, 0444);', s)
        self.assertNotIn('\t\tif (drv->states[i].flags & CPUIDLE_FLAG_OFF)\n', s)

    def test_second_run_changes_nothing(self):
        run_patch(self.tree)
        once = open(self.c).read()
        run_patch(self.tree)
        self.assertEqual(open(self.c).read(), once)

    def test_refuses_unknown_source(self):
        open(self.c, 'w').write('/* not cpuidle.c */\n')
        with self.assertRaises(AssertionError):
            run_patch(self.tree)


class ApplyCpuidleDefaultOffLts(ApplyCpuidleDefaultOff):
    """The same edits on the mainline LTS tree's cpuidle.c (lts/kernel.env)."""
    FIXTURE = FIXTURES[1]


if __name__ == '__main__':
    unittest.main()
