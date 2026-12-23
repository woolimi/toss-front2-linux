# SPDX-License-Identifier: GPL-2.0-only
"""The image recipe: its packages and units, the status LEDs under Ubuntu, what the containers get to run.
check-image.sh checks the built image."""
import os
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
OVERLAY = os.path.join('rootfs', 'overlay')


def read(*p):
    with open(os.path.join(ROOT, *p)) as f:
        return f.read()


def config(name):
    return subprocess.run(['sh', '-c', f'. rootfs/config.sh; echo "${name}"'], cwd=ROOT, capture_output=True,
                          text=True, check=True).stdout.split()


class Recipe(unittest.TestCase):
    def test_no_snap(self):
        self.assertIn('snapd', config('FORBIDDEN_PACKAGES'))

    def test_customize_gets_every_argument(self):
        used = [int(n) for n in re.findall(r'=\$(\d)\b', read('rootfs', 'scripts', 'customize.sh'))]
        hook = re.search(r'/tmp/tf2/customize\.sh (.*)" \\\n', read('rootfs', 'scripts', 'mkimage.sh')).group(1)
        given = re.findall(r'\\"\$\w+\\"|\$\w+', hook)
        self.assertEqual(given, ['$TF2_USER', '\\"$ROS_PACKAGES\\"', '$ROS_DISTRO'])
        self.assertEqual(len(given), max(used))

    def test_units_of_the_overlay_are_enabled_and_checked(self):
        units = [u for u in os.listdir(os.path.join(ROOT, OVERLAY, 'etc', 'systemd', 'system')) if u.endswith('.service')]
        self.assertTrue(units)
        for script in ('customize.sh', 'check-image.sh'):
            text = read('rootfs', 'scripts', script)
            for unit in units:
                self.assertIn(unit, text, script)

    def test_containers_get_a_fresh_copy_of_the_scripts(self):
        for name in ('build.sh', 'check.sh'):   # a mounted script can show up cut at its old size
            script = read('rootfs', name)
            self.assertLess(script.index('cp -R rootfs "$keys/rootfs"\n'), script.index('-v "$keys/rootfs:/tf2/rootfs:ro"'), name)
            self.assertNotIn('$PWD/rootfs:', script)


class Names(unittest.TestCase):
    def test_host_and_user_of_the_config_reach_the_overlay(self):
        lines = [l for l in read('rootfs', 'scripts', 'mkimage.sh').splitlines()
                 if '$STAGE/overlay/etc/' in l and 'TF2_' in l]
        self.assertEqual(len(lines), 3)
        with tempfile.TemporaryDirectory() as stage:
            shutil.copytree(os.path.join(ROOT, OVERLAY), os.path.join(stage, 'overlay'), symlinks=True)
            script = '\n'.join(lines).replace('sed -i ', "sed -i.old ")   # BSD sed wants the suffix
            subprocess.run(['bash', '-euc', script], check=True,
                           env=dict(os.environ, STAGE=stage, TF2_HOSTNAME='board7', TF2_USER='alice'))
            got = {}
            for name in ('hostname', 'hosts', 'sudoers.d/90-tf2'):
                with open(os.path.join(stage, 'overlay', 'etc', name)) as f:
                    got[name] = f.read()
        self.assertEqual(got['hostname'], 'board7\n')
        self.assertIn('\n127.0.1.1 board7\n', got['hosts'])
        self.assertIn('\nalice ALL=(ALL) NOPASSWD:ALL\n', got['sudoers.d/90-tf2'])
        self.assertNotIn('ubuntu', got['sudoers.d/90-tf2'])
        self.assertNotIn('tossfront2', got['hosts'])


class Leds(unittest.TestCase):
    def test_green_steady_yellow_off_red_untouched(self):
        lines = [l for l in read(OVERLAY, 'etc', 'tmpfiles.d', 'tf2-led.conf').splitlines() if not l.startswith('#')]
        self.assertEqual(lines, ['w /sys/class/leds/green/trigger - - - - default-on',
                                 'w /sys/class/leds/yellow/brightness - - - - 0'])


class Kernel(unittest.TestCase):
    def test_tun_and_policy_routing(self):
        k = read('lts', 'kconfig-required.txt')
        for opt in ('TUN', 'IP_ADVANCED_ROUTER', 'IP_MULTIPLE_TABLES', 'IPV6_MULTIPLE_TABLES'):
            self.assertRegex(k, rf'(?m)^CONFIG_{opt}=y ')


if __name__ == '__main__':
    unittest.main()
