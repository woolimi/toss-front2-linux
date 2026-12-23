#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Kernel options the disk rootfs needs (kconfig-required.txt).

kconfig-req.py args  <required.txt>            scripts/config arguments that set every option
kconfig-req.py check <required.txt> [<override.txt>] <.config>
    prints each option of <required.txt> with its final value; exit 1 if any differs. An option that
    <override.txt> also lists is checked against the override's value and note (the LTS kernel's
    lts/kconfig-required.txt over the base file, for options the other kernel version lacks)
"""
import re
import sys

LINE = re.compile(r'^(CONFIG_[A-Za-z0-9_]+)=([yn])\s*(?:#\s*(.*))?$')


def load_required(path):
    """[(name, 'y'|'n', note)] in file order; raises ValueError on a malformed line."""
    req = []
    with open(path) as f:
        for no, raw in enumerate(f, 1):
            line = raw.strip()
            if not line or line.startswith('#'):
                continue
            m = LINE.match(line)
            if not m:
                raise ValueError(f'{path}:{no}: expected CONFIG_NAME=y|n  # note, got {line!r}')
            req.append((m.group(1), m.group(2), m.group(3) or ''))
    return req


def load_config(path):
    """{name: value} from a .config; '# CONFIG_X is not set' reads as 'n'."""
    cfg = {}
    with open(path) as f:
        for line in f:
            line = line.rstrip('\n')
            m = re.match(r'^(CONFIG_[A-Za-z0-9_]+)=(.*)$', line)
            if m:
                cfg[m.group(1)] = m.group(2)
                continue
            m = re.match(r'^# (CONFIG_[A-Za-z0-9_]+) is not set$', line)
            if m:
                cfg[m.group(1)] = 'n'
    return cfg


def config_args(req):
    """scripts/config arguments: -e NAME for y, -d NAME for n."""
    out = []
    for name, want, _ in req:
        out += ['-e' if want == 'y' else '-d', name[len('CONFIG_'):]]
    return out


def override(req, over):
    """req with the value and note of each option that over also lists; order and names of req."""
    o = {name: (want, note) for name, want, note in over}
    return [(name, *o.get(name, (want, note))) for name, want, note in req]


def check(req, cfg):
    """[(name, want, got, ok, note)]; an option absent from .config counts as n."""
    rows = []
    for name, want, note in req:
        got = cfg.get(name, 'n')
        rows.append((name, want, got, got == want, note))
    return rows


def main(argv):
    if len(argv) == 3 and argv[1] == 'args':
        print(' '.join(config_args(load_required(argv[2]))))
        return 0
    if len(argv) in (4, 5) and argv[1] == 'check':
        req = load_required(argv[2])
        if len(argv) == 5:
            req = override(req, load_required(argv[3]))
        rows = check(req, load_config(argv[-1]))
        w = max(len(r[0]) for r in rows)
        for name, want, got, ok, note in rows:
            print(f'{"ok  " if ok else "BAD "}{name:<{w}} want {want} got {got:<3} {note}')
        bad = [r[0] for r in rows if not r[3]]
        if bad:
            print(f'kconfig-req: {len(bad)} option(s) differ: {" ".join(bad)}', file=sys.stderr)
            return 1
        print(f'kconfig-req: all {len(rows)} options as required')
        return 0
    print(__doc__.strip(), file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
