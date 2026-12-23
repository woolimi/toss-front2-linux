# SPDX-License-Identifier: GPL-2.0-only
"""Offline tests for kconfig-req.py."""
import importlib.util
import os
import tempfile
import unittest

HERE = os.path.dirname(__file__)
_spec = importlib.util.spec_from_file_location('kconfig_req', os.path.join(HERE, '..', 'kconfig-req.py'))
kr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(kr)


def tmpfile(text):
    f = tempfile.NamedTemporaryFile('w', suffix='.txt', delete=False)
    f.write(text)
    f.close()
    return f.name


class KconfigReq(unittest.TestCase):
    def test_load_and_args(self):
        p = tmpfile('# header\n\nCONFIG_IPV6=y   # ddS\nCONFIG_RT_GROUP_SCHED=n\n')
        req = kr.load_required(p)
        self.assertEqual(req, [('CONFIG_IPV6', 'y', 'ddS'), ('CONFIG_RT_GROUP_SCHED', 'n', '')])
        self.assertEqual(kr.config_args(req), ['-e', 'IPV6', '-d', 'RT_GROUP_SCHED'])

    def test_malformed_line(self):
        for bad in ('CONFIG_X=m\n', 'CONFIG_X="s"\n', 'IPV6=y\n'):
            with self.assertRaises(ValueError):
                kr.load_required(tmpfile(bad))

    def test_check_module_is_not_builtin(self):
        req = [('CONFIG_IPV6', 'y', ''), ('CONFIG_PSI', 'y', ''), ('CONFIG_RT_GROUP_SCHED', 'n', ''),
               ('CONFIG_GONE', 'n', ''), ('CONFIG_ABSENT', 'y', '')]
        cfg = kr.load_config(tmpfile('CONFIG_IPV6=m\nCONFIG_PSI=y\n# CONFIG_RT_GROUP_SCHED is not set\n'))
        got = {r[0]: (r[2], r[3]) for r in kr.check(req, cfg)}
        self.assertEqual(got['CONFIG_IPV6'], ('m', False))
        self.assertEqual(got['CONFIG_PSI'], ('y', True))
        self.assertEqual(got['CONFIG_RT_GROUP_SCHED'], ('n', True))
        self.assertEqual(got['CONFIG_GONE'], ('n', True))
        self.assertEqual(got['CONFIG_ABSENT'], ('n', False))

    def test_main_exit_codes(self):
        req = tmpfile('CONFIG_A=y\n')
        self.assertEqual(kr.main(['x', 'check', req, tmpfile('CONFIG_A=y\n')]), 0)
        self.assertEqual(kr.main(['x', 'check', req, tmpfile('CONFIG_A=m\n')]), 1)
        self.assertEqual(kr.main(['x', 'bogus']), 2)

    def test_repo_file_parses(self):
        req = kr.load_required(os.path.join(HERE, '..', 'kconfig-required.txt'))
        names = [r[0] for r in req]
        self.assertEqual(len(names), len(set(names)), 'duplicate option')
        self.assertIn('CONFIG_IPV6', names)

    def test_lts_file_parses_and_overrides_only_with_a_reason(self):
        base = {r[0]: r[1] for r in kr.load_required(os.path.join(HERE, '..', 'kconfig-required.txt'))}
        lts = kr.load_required(os.path.join(HERE, '..', 'lts', 'kconfig-required.txt'))
        names = [r[0] for r in lts]
        self.assertEqual(len(names), len(set(names)), 'duplicate option')
        for name, value, note in lts:
            if base.get(name, value) != value:
                self.assertIn('6.18', note, f'{name} overrides kconfig-required.txt without saying why')

    def test_unused_file_parses_and_contradicts_no_requirement(self):
        unused = kr.load_required(os.path.join(HERE, '..', 'lts', 'kconfig-unused.txt'))
        names = [r[0] for r in unused]
        self.assertEqual(len(names), len(set(names)), 'duplicate option')
        for f in ('kconfig-required.txt', os.path.join('lts', 'kconfig-required.txt')):
            req = {r[0]: r[1] for r in kr.load_required(os.path.join(HERE, '..', f))}
            self.assertEqual([n for n, v, _ in unused if req.get(n, v) != v], [], f)

    def test_override(self):
        req = [('CONFIG_A', 'y', 'a'), ('CONFIG_B', 'y', 'b')]
        self.assertEqual(kr.override(req, [('CONFIG_B', 'n', 'gone'), ('CONFIG_C', 'y', 'c')]),
                         [('CONFIG_A', 'y', 'a'), ('CONFIG_B', 'n', 'gone')])

    def test_main_check_with_override(self):
        req, over = tmpfile('CONFIG_A=y\nCONFIG_B=y\n'), tmpfile('CONFIG_B=n  # gone\n')
        cfg = tmpfile('CONFIG_A=y\n')
        self.assertEqual(kr.main(['x', 'check', req, cfg]), 1)
        self.assertEqual(kr.main(['x', 'check', req, over, cfg]), 0)


if __name__ == '__main__':
    unittest.main()
