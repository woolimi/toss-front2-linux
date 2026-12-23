# SPDX-License-Identifier: GPL-2.0-only
"""Board DTS thermal zones (6.1 and LTS): passive trips with cpufreq cooling maps on both clusters."""
import os
import re
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
import importlib.util

spec = importlib.util.spec_from_file_location('kr', os.path.join(HERE, '..', 'kconfig-req.py'))
kr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(kr)

ZONES = {  # zone -> (tsens channel, cooling cluster: the policy CPU of silver or gold)
    'cpu-1-0': (6, 'gold'), 'cpu-1-1': (7, 'gold'), 'cpu-1-2': (8, 'gold'), 'cpu-1-3': (9, 'gold'),
    'cpuss-0': (10, 'gold'), 'cpuss-1': (11, 'gold'), 'cpuss-2': (12, 'silver'),
}


def block(text, start):
    """The text of the brace block that opens at or after index start."""
    i = text.index('{', start)
    depth = 0
    for j in range(i, len(text)):
        if text[j] == '{':
            depth += 1
        elif text[j] == '}':
            depth -= 1
            if depth == 0:
                return text[i:j + 1]
    raise ValueError('unbalanced braces')


def zone_block(text, name):
    m = re.search(r'^\s*' + re.escape(name) + r'-thermal \{', text, re.M)
    if not m:
        raise AssertionError(f'zone {name} missing')
    return block(text, m.start())


def trips(zone):
    """[(label, temperature, type)] of a zone's trips in order."""
    t = block(zone, zone.index('trips {'))
    return [(m.group(1), int(m.group(2)), m.group(3)) for m in re.finditer(
        r'(?:(\w+): )?[\w-]+ \{\s*temperature = <(\d+)>;\s*hysteresis = <\d+>;\s*type = "(\w+)";', t)]


class BoardThermal(unittest.TestCase):
    """The 6.1 fork's DTS (sm6225.dtsi labels CPU0/CPU6)."""
    DTS = os.path.join(HERE, '..', 'sm6225-toss-front2.dts')
    CPU = {'silver': 'CPU0', 'gold': 'CPU6'}

    def setUp(self):
        self.dts = open(self.DTS).read()

    def test_zone_set(self):
        names = re.findall(r'^\t\t([\w-]+)-thermal \{', self.dts, re.M)
        self.assertEqual(sorted(names), sorted(ZONES))

    def test_trips(self):
        for name, (chan, _) in ZONES.items():
            z = zone_block(self.dts, name)
            self.assertIn(f'thermal-sensors = <&tsens0 {chan}>;', z, name)
            self.assertEqual([(t, ty) for _, t, ty in trips(z)],
                             [(85000, 'passive'), (95000, 'passive'), (115000, 'critical')], name)
            # passive trips need a polling interval: the governor steps once per poll
            self.assertRegex(z, r'polling-delay-passive = <[1-9]\d*>;', name)

    def test_cooling_maps(self):
        for name, (_, cluster) in ZONES.items():
            cpu = self.CPU[cluster]
            z = zone_block(self.dts, name)
            labels = [l for l, _, ty in trips(z) if ty == 'passive']
            self.assertEqual(len(labels), 2, name)
            maps = re.findall(r'trip = <&(\w+)>;\s*cooling-device = <&(\w+) THERMAL_NO_LIMIT THERMAL_NO_LIMIT>;', z)
            self.assertEqual(sorted(maps), sorted((l, cpu) for l in labels), name)

    def test_both_clusters_cooled(self):
        cpus = {self.CPU[c] for _, c in ZONES.values()}
        self.assertEqual(cpus, set(self.CPU.values()))
        for cpu in cpus:
            self.assertRegex(self.dts, r'&' + cpu + r' \{[^}]*#cooling-cells = <2>;')
        self.assertIn('#include <dt-bindings/thermal/thermal.h>', self.dts)

    def test_kconfig(self):
        req = {n: v for n, v, _ in kr.load_required(os.path.join(HERE, '..', 'kconfig-required.txt'))}
        for opt in ('CONFIG_THERMAL', 'CONFIG_THERMAL_OF', 'CONFIG_QCOM_TSENS', 'CONFIG_CPU_THERMAL',
                    'CONFIG_CPU_FREQ_THERMAL', 'CONFIG_THERMAL_GOV_STEP_WISE',
                    'CONFIG_THERMAL_DEFAULT_GOV_STEP_WISE', 'CONFIG_THERMAL_WRITABLE_TRIPS'):
            self.assertEqual(req.get(opt), 'y', opt)


class LtsBoardThermal(BoardThermal):
    """The LTS DTS on sm6115.dtsi: lowercase upstream labels, cpu6 = cpu@102 (cpu4/cpu5 fused off)."""
    DTS = os.path.join(HERE, '..', 'lts', 'sm6225-toss-front2.dts')
    CPU = {'silver': 'cpu0', 'gold': 'cpu6'}

    def test_zone_set(self):
        # sm6115.dtsi's own zones are deleted; only the board's remain, with the GPU zone
        names = re.findall(r'^\t\t([\w-]+)-thermal \{', self.dts, re.M)
        self.assertEqual(sorted(names), sorted(list(ZONES) + ['gpu']))
        for gone in ('cpu4', 'cpu5', 'cpu6', 'cpu7', 'cpu0123', 'cpu45', 'cpu67'):
            self.assertIn(f'/delete-node/ {gone}-thermal;', self.dts)

    def test_gpu_zone(self):
        # stock gpu zone: TSENS sensor 15, the GPU's devfreq cooling from 95 C (gpu-trip)
        z = zone_block(self.dts, 'gpu')
        self.assertIn('thermal-sensors = <&tsens0 15>;', z)
        self.assertEqual([(t, ty) for _, t, ty in trips(z)], [(95000, 'passive'), (115000, 'critical')])
        self.assertRegex(z, r'polling-delay-passive = <[1-9]\d*>;')
        maps = re.findall(r'trip = <&(\w+)>;\s*cooling-device = <&(\w+) THERMAL_NO_LIMIT THERMAL_NO_LIMIT>;', z)
        self.assertEqual(maps, [(trips(z)[0][0], 'gpu')])
        req = {n: v for n, v, _ in kr.load_required(os.path.join(HERE, '..', 'lts', 'kconfig-required.txt'))}
        self.assertEqual(req.get('CONFIG_DEVFREQ_THERMAL'), 'y')

    def test_kconfig(self):
        # 6.18 has no THERMAL_WRITABLE_TRIPS: thermal_of trips are always writable, and the LTS list
        # overrides the base requirement
        base = kr.load_required(os.path.join(HERE, '..', 'kconfig-required.txt'))
        lts = kr.load_required(os.path.join(HERE, '..', 'lts', 'kconfig-required.txt'))
        req = {n: v for n, v, _ in kr.override(base, lts)}
        for opt in ('CONFIG_THERMAL', 'CONFIG_THERMAL_OF', 'CONFIG_QCOM_TSENS', 'CONFIG_CPU_THERMAL',
                    'CONFIG_CPU_FREQ_THERMAL', 'CONFIG_THERMAL_GOV_STEP_WISE',
                    'CONFIG_THERMAL_DEFAULT_GOV_STEP_WISE'):
            self.assertEqual(req.get(opt), 'y', opt)
        self.assertEqual(req.get('CONFIG_THERMAL_WRITABLE_TRIPS'), 'n')


if __name__ == '__main__':
    unittest.main()
