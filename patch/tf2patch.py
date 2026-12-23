# SPDX-License-Identifier: GPL-2.0-only
"""Source edits shared by the patch/apply-*.py scripts of the LTS kernel.

edit() replaces `old` by `new` in a file of the kernel tree once: a tree that already holds `new` is left
as it is. `mark` is a piece of `new` that the upstream file does not have. A file that holds the mark but
not `new` was patched by an older version of the script; editing it again would add a second copy next to
the first, so the script stops and the tree has to be extracted again.
"""
import sys


def tree(script):
    """The kernel tree from the command line, with a trailing slash."""
    if len(sys.argv) != 2:
        sys.exit(f'usage: {script} <kernel tree>')
    return sys.argv[1].rstrip('/') + '/'


def edit(path, old, new, mark):
    assert mark in new, (path, mark)
    s = open(path).read()
    if new in s:
        return
    if mark in s:
        sys.exit(f'{path}: patched by an older version of this script ({mark!r} is there, not the current '
                 'change); extract the kernel tree again (lts/fetch-kernel.sh on a new volume)')
    n = s.count(old)
    if n != 1:
        sys.exit(f'{path}: {old!r} found {n} times instead of once; not the source this patch is for')
    open(path, 'w').write(s.replace(old, new))
