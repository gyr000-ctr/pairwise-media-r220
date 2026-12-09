"""打印指标：逐档耗时、与基准程序的倍数、10 倍规模下的吞吐下降、峰值与净分配。"""
import array
import gc
import time
import tracemalloc

import cases
import core


def feed(blob, size=4096):
    return cases.split(blob, "fixed", size=size)


def timed(blob, size=4096, reps=3):
    out = array.array("d", [0.0]) * 8
    parts = feed(blob, size)
    best = float("inf")
    for _ in range(reps):
        t0 = time.perf_counter()
        core.run(iter(parts), out)
        dt = time.perf_counter() - t0
        if dt < best:
            best = dt
    return best, out


def probe(blob, size=4096):
    out = array.array("d", [0.0]) * 8
    parts = feed(blob, size)
    core.run(iter(parts), out)
    tracemalloc.start()
    gc.collect()
    base, _p = tracemalloc.get_traced_memory()
    tracemalloc.reset_peak()
    core.run(iter(parts), out)
    cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return peak, cur - base


def main():
    for case, size in (("small", 1), ("ratio", 256), ("mid", 4096), ("bulk", 4096)):
        blob = cases.blob(case, 11)
        dt, out = timed(blob, size)
        peak, net = probe(blob, size)
        print("case=%s bytes=%d chunks=%d ms=%.3f MB_per_s=%.2f peak=%d net=%d frames=%.0f lits=%.0f sum=%.9g"
              % (case, len(blob), len(blob) // max(size, 1), dt * 1e3,
                 len(blob) / dt / 1e6, peak, net, out[0], out[1], out[4]))
    blob = cases.blob("ratio", 11)
    parts = feed(blob, 256)
    t0 = time.perf_counter()
    base = cases.base_run(iter(parts))
    tb = time.perf_counter() - t0
    tn, mine = timed(blob, 256)
    print("ratio=%.1fx base_ms=%.2f fast_ms=%.3f base_sum=%.9g sum=%.9g"
          % (tb / tn, tb * 1e3, tn * 1e3, base[4], mine[4]))
    mid = cases.blob("s0", 11)
    big = cases.blob("s1", 11)
    rs = len(mid) / timed(mid, 1024)[0]
    rb = len(big) / timed(big, 1024)[0]
    print("scale drop=%.3f%% rate_mid=%.0f B/s rate_bulk=%.0f B/s"
          % ((1.0 - rb / rs) * 100.0, rs, rb))
    print("done")


if __name__ == "__main__":
    main()



