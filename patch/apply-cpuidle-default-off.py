# SPDX-License-Identifier: GPL-2.0-only
"""cpuidle.default_off=1: register every idle state but the first (WFI) disabled.

Deep idle is on by default on the 6.1 fork; this parameter turns it off without a new kernel
(mkvb.sh "cpuidle.default_off=1"): the PSCI states in
the board DTS then stay off (only WFI) until they are enabled through
/sys/devices/system/cpu/cpu*/cpuidle/state*/disable.
Run once against the kernel tree in the build volume (tree: default /src/linux-sm6225, the 6.1 fork;
the same three edits apply to the mainline LTS tree, which lts/fetch-kernel.sh passes):
  docker run --rm -v <repo>:/tf2 -v <src volume>:/src tf2-build python3 /tf2/patch/apply-cpuidle-default-off.py [tree]
"""
import sys

R = (sys.argv[1].rstrip('/') + '/') if len(sys.argv) > 1 else '/src/linux-sm6225/'
F = 'drivers/cpuidle/cpuidle.c'


def ed(p, old, new):
    s = open(R + p).read()
    if new in s:
        return
    assert s.count(old) == 1, (p, old)
    open(R + p, 'w').write(s.replace(old, new))


ed(F, 'static int off __read_mostly;\n',
   'static int off __read_mostly;\n'
   '/* cpuidle.default_off=1: every state but state0 (WFI) starts disabled by the user */\n'
   'static int default_off __read_mostly;\n')
ed(F, '\t\tif (drv->states[i].flags & CPUIDLE_FLAG_OFF)\n'
      '\t\t\tdev->states_usage[i].disable |= CPUIDLE_STATE_DISABLED_BY_USER;\n',
   '\t\tif ((drv->states[i].flags & CPUIDLE_FLAG_OFF) || (default_off && i > 0))\n'
   '\t\t\tdev->states_usage[i].disable |= CPUIDLE_STATE_DISABLED_BY_USER;\n')
ed(F, 'module_param(off, int, 0444);\n',
   'module_param(off, int, 0444);\nmodule_param(default_off, int, 0444);\n')
print('cpuidle.default_off added')
