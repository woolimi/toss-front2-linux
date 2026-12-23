# SPDX-License-Identifier: GPL-2.0-only
# Give every label the stock dtbo needs a harmless target so ABL's overlay step succeeds.
import subprocess, sys
dtb, labels = sys.argv[1], open(sys.argv[2]).read().split()
KEEP_REAL = {"reserved_memory"}
def run(*a): subprocess.run(a, check=True)
run("dtc", "-q", "-I", "dtb", "-O", "dtb", "-p", "131072", "-o", dtb, dtb)
out = subprocess.run(["dtc", "-q", "-I", "dtb", "-O", "dts", dtb], capture_output=True, text=True).stdout
ph = max(int(x, 16) for x in __import__("re").findall(r"phandle = <(0x[0-9a-f]+)>", out)) + 1
run("fdtput", "-c", dtb, "/tf2-dummy")
run("fdtput", "-ts", dtb, "/tf2-dummy", "status", "disabled")
for l in labels:
    if l in KEEP_REAL and f"\t\t{l} = " in out:
        continue
    run("fdtput", "-c", dtb, f"/tf2-dummy/{l}")
    run("fdtput", "-tx", dtb, f"/tf2-dummy/{l}", "phandle", hex(ph)); ph += 1
    run("fdtput", "-ts", dtb, "/__symbols__", l, f"/tf2-dummy/{l}")
print("dummy labels done")
