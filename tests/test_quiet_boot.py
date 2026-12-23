# SPDX-License-Identifier: GPL-2.0-only
"""init's choice between the panel and the kernel log, and its schedutil step before switch_root: the
script's own lines, run by busybox with files in place of /dev/tty0, /dev/kmsg, /proc and /sys."""
import os
import re
import subprocess
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
BUILD_IMAGE = 'tf2-build'


def docker_has(image):
    try:
        return subprocess.run(['docker', 'image', 'inspect', image], capture_output=True).returncode == 0
    except FileNotFoundError:
        return False


def init():
    with open(os.path.join(ROOT, 'init')) as f:
        return f.read()


@unittest.skipUnless(docker_has(BUILD_IMAGE), f'needs Docker and the {BUILD_IMAGE} image')
class InitOutput(unittest.TestCase):
    def run_part(self, part, cmdline='', tree=()):
        """Run part of init with /dev, /proc and /sys under a scratch directory; {file: content}."""
        with tempfile.TemporaryDirectory() as w:
            for path, text in (('dev/tty0', ''), ('dev/kmsg', ''), ('proc/cmdline', cmdline + '\n'), *tree):
                os.makedirs(os.path.dirname(os.path.join(w, path)), exist_ok=True)
                with open(os.path.join(w, path), 'w') as f:
                    f.write(text)
            part = re.sub(r'(?<![\w$.])/(dev|proc|sys)/', r'/w/\1/', part)
            part = part.replace('exec >/w', 'exec >>/w')     # a device has no length to truncate
            script = ('dmesg() { if [ "$1" = -n ]; then echo "level $2"; else seq 1 100; fi; }\n' + part)
            with open(os.path.join(w, 'part.sh'), 'w') as f:
                f.write(script)
            r = subprocess.run(['docker', 'run', '--rm', '-v', f'{w}:/w', BUILD_IMAGE, 'busybox', 'sh', '/w/part.sh'],
                               capture_output=True, text=True, timeout=60)
            self.assertEqual((r.returncode, r.stdout, r.stderr), (0, '', ''))
            out = {}
            for d, _, files in os.walk(w):
                for n in files:
                    with open(os.path.join(d, n)) as f:
                        out[os.path.relpath(os.path.join(d, n), w)] = f.read()
            return out

    def decision(self, cmdline):
        s = init()
        head = s[s.index('quiet=1\n'):s.index('echo 1 > /sys/class/leds/yellow')]
        rescue = re.search(r'^\[ -z "\$quiet" \] \|\| panel_verbose$', s, re.M).group(0)
        return self.run_part(f'{head}echo before\n{rescue}\necho after\n', cmdline)

    def test_product_boot_is_silent_until_the_rescue(self):
        out = self.decision('console=tty0 loglevel=1 vt.global_cursor_default=0 tf2.build=1')
        self.assertEqual(out['dev/kmsg'], 'before\n')
        tail = ''.join(f'{n}\n' for n in range(41, 101))
        self.assertEqual(out['dev/tty0'], '\x1b[?25h' + tail + 'level 8\nafter\n')

    def test_verbose_command_line_prints_on_the_panel(self):
        out = self.decision('console=tty0 ignore_loglevel tf2.rescue')
        self.assertEqual(out['dev/kmsg'], '')
        self.assertEqual(out['dev/tty0'], 'before\nafter\n')

    def governor(self, tree):
        s = init()
        part = re.search(r'^  if ! \[ -e \$R/etc/tf2-cpufreq-off \]; then\n.*?^  fi\n', s, re.M | re.S).group(0)
        return self.run_part('R=/w/newroot\n' + part, tree=tree)

    def test_schedutil_before_switch_root(self):
        g = 'sys/devices/system/cpu/cpufreq/policy{}/scaling_governor'
        policies = [(g.format(0), 'userspace\n'), (g.format(4), 'userspace\n')]
        out = self.governor(policies)
        self.assertEqual([out[g.format(n)] for n in (0, 4)], ['schedutil\n'] * 2)
        out = self.governor(policies + [('newroot/etc/tf2-cpufreq-off', '')])
        self.assertEqual([out[g.format(n)] for n in (0, 4)], ['userspace\n'] * 2)
        self.governor([])                                    # no policy: no message, no failure


class Order(unittest.TestCase):
    def test_governor_change_is_under_the_boot_watchdog(self):
        s = init()
        self.assertLess(s.index('echo schedutil > "$g"'), s.index('  tf2-wdt-release   # the boot watchdog'))
        self.assertLess(s.index('  tf2-wdt-release   # the boot watchdog'), s.index('exec switch_root'))


if __name__ == '__main__':
    unittest.main()
