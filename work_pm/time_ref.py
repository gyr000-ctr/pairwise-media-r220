import sys, time
sys.path.insert(0, "/home/gyr/feedback/uid77113/q25_padmask")
import cases
for case in ("small","bulk","mid","huge"):
    blob = cases.blob(case, 11)
    # one cold-ish call like check_perf measures
    t0=time.perf_counter(); r=cases.base_run(blob); t1=time.perf_counter()
    ts=[]
    for _ in range(5):
        t0=time.perf_counter(); cases.base_run(blob); ts.append(time.perf_counter()-t0)
    ts.sort()
    print("%-6s bytes=%8d nreal=%s first=%.3fms best=%.3fms median=%.3fms" % (
        case, len(blob), r[0], (t1-t0)*1e3, ts[0]*1e3, ts[len(ts)//2]*1e3))
