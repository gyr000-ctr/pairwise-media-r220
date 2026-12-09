"""公开检查：行为一致性、错误编号、资源、吞吐与稳定性（隐藏构造在验收侧）。"""
import array
import gc
import math
import struct
import sys
import threading
import time
import tracemalloc

import cases
import core

REL = 1e-12
PEAK_MAX = 4096
MIN_RATIO = 20.0
SCALE_DROP = 0.10
EXACT_FIELDS = (0, 1, 6, 7)
BIG = ("bulk", "mid", "huge")


def fail(msg):
    print("FAIL %s" % msg)
    sys.exit(1)


def new_out():
    return array.array("d", [0.0]) * 8


def run_out(blob):
    out = new_out()
    core.run(blob, out)
    return out


def close(a, b):
    if a != a or b != b:
        return a != a and b != b
    return abs(a - b) <= REL * max(abs(a), abs(b), 1e-320)


def same(got, exp, tag):
    for i in range(8):
        if i in EXACT_FIELDS:
            if float(got[i]) != float(exp[i]):
                fail("%s 第 %d 项 %r 期望 %r" % (tag, i, got[i], exp[i]))
        elif not close(float(got[i]), float(exp[i])):
            fail("%s 第 %d 项 %r 期望 %r" % (tag, i, got[i], exp[i]))


def best_time(blob, reps=5):
    out = new_out()
    core.run(blob, out)
    best = float("inf")
    for _ in range(reps):
        t0 = time.perf_counter()
        core.run(blob, out)
        dt = time.perf_counter() - t0
        if dt < best:
            best = dt
    return best


def probe(blob):
    out = new_out()
    core.run(blob, out)
    tracemalloc.start()
    gc.collect()
    base0, _p = tracemalloc.get_traced_memory()
    tracemalloc.reset_peak()
    core.run(blob, out)
    cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return peak, cur - base0


def expect_code(blob, code, tag):
    try:
        core.run(blob, new_out())
    except ValueError as e:
        if not e.args or e.args[0] != code:
            fail("%s 错误编号 %r 期望 %d" % (tag, e.args[:1], code))
        return
    except Exception as e:  # noqa: BLE001
        fail("%s 抛了 %r 期望 ValueError(%d)" % (tag, type(e).__name__, code))
    fail("%s 未报错，期望 %d" % (tag, code))


def check_equal():
    for case in cases.PUBLIC:
        if case in BIG:
            continue
        for seed in (3, 7, 19):
            blob = cases.blob(case, seed)
            got = run_out(blob)
            same(got, cases.base_run(blob), "%s/%d/基准" % (case, seed))
            same(got, cases.exact_run(blob), "%s/%d/精确" % (case, seed))


def check_repack():
    rows = [[0.5, -1.25, 3.0], [], [7.5, 2.25, -0.5, 0.125], [1.0], [-4.0, 0.0], [2.5]]
    packings = [
        (1, cases.make([rows])),
        (3, cases.make([rows[0:2], rows[2:4], rows[4:6]])),
        (1, cases.make([[r] for r in rows])),
        (2, cases.make([rows[0:3], rows[3:6]])),
    ]
    ref = None
    for ver, blob in packings:
        got = run_out(blob)
        same(got, cases.base_run(blob), "重打包/%d/基准" % ver)
        same(got, cases.exact_run(blob), "重打包/%d/精确" % ver)
        if ref is None:
            ref = got
        else:
            for i in (0, 2, 3, 4):
                if not close(float(got[i]), float(ref[i])):
                    fail("重打包 %d 号版第 %d 项 %r 与另一种打包 %r 不一致" % (ver, i, got[i], ref[i]))


def check_malformed():
    good = cases.blob("small", 7)
    exp = cases.base_run(good)
    L = int.from_bytes(good[12:16], "little")
    bad = []
    bad.append((40001, good[:20], "头部不足"))
    bad.append((40001, good[:24 + 6], "长度表不足"))
    bad.append((40001, good[:-8], "数据区不足"))
    b = bytearray(good)
    b[0] = 0
    bad.append((40002, bytes(b), "版本0"))
    b = bytearray(good)
    b[0] = 4
    bad.append((40002, bytes(b), "版本4"))
    b = bytearray(good)
    b[4:8] = (0).to_bytes(4, "little")
    bad.append((40003, bytes(b), "批数0"))
    b = bytearray(good)
    b[12:16] = (0).to_bytes(4, "little")
    bad.append((40003, bytes(b), "最大长度0"))
    b = bytearray(good)
    b[24] = (L + 1) & 0xFF
    bad.append((40003, bytes(b), "行长越界"))
    b = bytearray(good)
    b[8:12] = (1025).to_bytes(4, "little")
    bad.append((40003, bytes(b), "行数越界"))
    bad.append((40004, cases.pack([[1.0, float("nan"), 2.0]]), "NaN"))
    bad.append((40004, cases.pack([[1.0, float("inf")]]), "正无穷"))
    bad.append((40004, cases.pack([[-float("inf"), 2.0]]), "负无穷"))
    bad.append((40005, good + b"\x00\x00", "尾随字节"))
    for code, blob, tag in bad:
        expect_code(blob, code, tag)
        same(run_out(good), exp, "错误后复位/%s" % tag)


def check_numeric():
    for case in ("scaleup", "scaledown", "cancel"):
        for seed in (5, 13):
            blob = cases.blob(case, seed)
            same(run_out(blob), cases.exact_run(blob), "%s/%d" % (case, seed))
    rows = [[1e16, 1.0, -1e16], [-1e16, 3.0, 1e16, 0.5], [1e-16, -1e-16]]
    blob = cases.make([rows], ver=3, scale=1.0)
    same(run_out(blob), cases.exact_run(blob), "抵消")
    blob = cases.make([[[1e300, -1e300, 5e299]]], ver=2, scale=1e300)
    same(run_out(blob), cases.exact_run(blob), "跨尺度上界")
    blob = cases.make([[[1e-300, -1e-300, 5e-301]]], ver=1, scale=1e-300)
    same(run_out(blob), cases.exact_run(blob), "跨尺度下界")


def check_scale():
    peaks = {}
    for case in ("small", "bulk", "mid", "huge"):
        blob = cases.blob(case, 11)
        peak, net = probe(blob)
        peaks[case] = peak
        if peak > PEAK_MAX:
            fail("%s 单次调用峰值新增 %d 字节超过 %d" % (case, peak, PEAK_MAX))
        if net > 1024:
            fail("%s 单次调用新增常驻分配 %d 字节" % (case, net))
    if peaks["huge"] > peaks["small"] + 1024:
        fail("峰值分配随输入增长：小 %d 字节，大 %d 字节" % (peaks["small"], peaks["huge"]))


def scale_drop(a, b, reps=11):
    out = new_out()
    core.run(a, out)
    core.run(b, out)
    ta = []
    tb = []
    for _ in range(reps):
        t0 = time.perf_counter()
        core.run(a, out)
        ta.append(time.perf_counter() - t0)
        t0 = time.perf_counter()
        core.run(b, out)
        tb.append(time.perf_counter() - t0)
    ratios = []
    for i in range(reps):
        ratios.append((tb[i] / len(b)) / (ta[i] / len(a)))
    ratios.sort()
    return ratios[len(ratios) // 2] - 1.0

def check_perf():
    blob = cases.blob("bulk", 11)
    t0 = time.perf_counter()
    exp = cases.base_run(blob)
    tb = time.perf_counter() - t0
    tn = best_time(blob)
    same(run_out(blob), exp, "性能档")
    ratio = tb / tn if tn > 0 else float("inf")
    if ratio < MIN_RATIO:
        fail("基准 %.3f ms、当前 %.3f ms，倍数 %.1f 未到 %.0f" % (tb * 1e3, tn * 1e3, ratio, MIN_RATIO))
    mid = cases.blob("mid", 11)
    big = cases.blob("huge", 11)
    drop = scale_drop(mid, big)
    if drop > SCALE_DROP:
        fail("规模放大 10 倍后吞吐下降 %.1f%% 超过 %.0f%%" % (drop * 100.0, SCALE_DROP * 100.0))


def check_stability():
    docs = []
    for case, seed in (("small", 31), ("ragged", 32), ("wide", 33), ("ver3", 34)):
        blob = cases.blob(case, seed)
        docs.append((blob, cases.base_run(blob)))
    errors = []
    barrier = threading.Barrier(8)

    def work(k):
        try:
            barrier.wait()
            for r in range(3):
                blob, exp = docs[(k + r) % len(docs)]
                same(run_out(blob), exp, "线程%d" % k)
        except SystemExit:
            errors.append("线程 %d 断言失败" % k)
        except Exception as e:  # noqa: BLE001
            errors.append("线程 %d 抛 %r" % (k, e))

    threads = [threading.Thread(target=work, args=(k,)) for k in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    if errors:
        fail("并发不一致：" + errors[0])
    blob = cases.blob("small", 41)
    exp = cases.base_run(blob)
    for _ in range(20):
        run_out(blob)
    tracemalloc.start()
    gc.collect()
    base0 = tracemalloc.get_traced_memory()[0]
    for _ in range(300):
        same(run_out(blob), exp, "重复300轮")
    gc.collect()
    end = tracemalloc.get_traced_memory()[0]
    tracemalloc.stop()
    if end - base0 > 2048:
        fail("重复 300 轮后常驻内存增长 %d 字节" % (end - base0))


def main():
    check_equal()
    check_repack()
    check_malformed()
    check_numeric()
    check_scale()
    check_perf()
    check_stability()
    import bench
    bench.main()
    print("OK padmask")
    sys.exit(0)


if __name__ == "__main__":
    main()



