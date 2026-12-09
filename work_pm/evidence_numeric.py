import sys, array
sys.path.insert(0, "/home/gyr/feedback/uid77113/q25_padmask")
import cases, core

def rel(a, b):
    if a == b:
        return 0.0
    return abs(a - b) / max(abs(a), abs(b), 1e-320)

worst = 0.0
def show(tag, blob):
    global worst
    o = array.array("d", [0.0]) * 8
    core.run(blob, o)
    ex = cases.exact_run(blob)
    for i in (2, 3, 4, 5):
        r = rel(float(o[i]), float(ex[i]))
        worst = max(worst, r)
        print("%-10s field%d got=%.17g exact=%.17g rel_err=%.3e"
              % (tag, i, o[i], ex[i], r))

for case in ("scaleup", "scaledown"):
    for seed in (5, 13):
        show("%s/%d" % (case, seed), cases.blob(case, seed))
show("cancel", cases.make([[[1e16, 1.0, -1e16], [-1e16, 3.0, 1e16, 0.5],
                           [1e-16, -1e-16]]], ver=3, scale=1.0))
show("cross-hi", cases.make([[[1e300, -1e300, 5e299]]], ver=2, scale=1e300))
show("cross-lo", cases.make([[[1e-300, -1e-300, 5e-301]]], ver=1, scale=1e-300))
print("WORST_REL_ERROR=%.3e (limit 1e-12)" % worst)
