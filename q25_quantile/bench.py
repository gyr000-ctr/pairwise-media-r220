"""打印指标：逐档耗时、与基准程序的倍数、10 倍规模下的吞吐下降、峰值与净分配。"""
import array
import gc
import time
import tracemalloc

import cases
import core


def timed(blob, reps=3):
    out = array.array("d", [0.0]) * 8
    best = float("inf")
    for _ in range(reps):
        t0 = time.perf_counter()
        core.run(blob, out)
        dt = time.perf_counter() - t0
        if dt < best:
            best = dt
    return best, out


def probe(blob):
    out = array.array("d", [0.0]) * 8
    core.run(blob, out)
    tracemalloc.start()
    gc.collect()
    base, _p = tracemalloc.get_traced_memory()
    tracemalloc.reset_peak()
    core.run(blob, out)
    cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return peak, cur - base


def main():
    for case in ("skew", "ratio", "mid", "big"):
        blob = cases.blob(case, 11)
        dt, out = timed(blob)
        peak, net = probe(blob)
        n = len(blob) // 8
        print("case=%s bytes=%d samples=%.0f ms=%.3f ns_per_sample=%.1f peak=%d net=%d q50=%.6g"
              % (case, len(blob), out[0], dt * 1e3, dt * 1e9 / max(out[0], 1.0), peak, net, out[2]))
    blob = cases.blob("ratio", 11)
    t0 = time.perf_counter()
    base = cases.base_run(blob)
    tb = time.perf_counter() - t0
    tn, mine = timed(blob)
    print("ratio=%.1fx base_ms=%.2f fast_ms=%.3f base_q50=%.6g q50=%.6g"
          % (tb / tn, tb * 1e3, tn * 1e3, base[2], mine[2]))
    mid = cases.blob("s0", 11)
    big = cases.blob("s1", 11)
    rs = len(mid) / timed(mid)[0]
    rb = len(big) / timed(big)[0]
    print("scale drop=%.3f%% rate_mid=%.0f B/s rate_big=%.0f B/s"
          % ((1.0 - rb / rs) * 100.0, rs, rb))
    print("done")


if __name__ == "__main__":
    main()

