"""公开检查：到达顺序不变量、错误编号、资源、吞吐与稳定性。"""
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
EXACT_FIELDS = (0, 7)
BIG = ("ratio", "mid", "big")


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


def identical(got, exp, tag):
    for i in range(8):
        if float(got[i]) != float(exp[i]):
            fail("%s 第 %d 项 %r 与另一种到达顺序的 %r 不同" % (tag, i, got[i], exp[i]))


def check_equivalence():
    for case in cases.PUBLIC:
        if case in BIG:
            continue
        for seed in (3, 7, 19):
            blob = cases.blob(case, seed)
            got = run_out(blob)
            same(got, cases.base_run(blob), "%s/%d/基准" % (case, seed))
            same(got, cases.exact_run(blob), "%s/%d/精确" % (case, seed))


def check_order():
    for case in ("equal", "skew", "dup", "tiny", "huge"):
        blob = cases.blob(case, 7)
        ref = run_out(blob)
        for seed in (1, 2, 3):
            identical(run_out(cases.permute(blob, seed)), ref, "%s/重排%d" % (case, seed))


def check_version():
    for case in ("ver1", "ver2", "ver3"):
        blob = cases.blob(case, 7)
        got = run_out(blob)
        same(got, cases.exact_run(blob), case)
        if case == "ver1":
            first = got
        else:
            identical(got, first, "%s/与1号版" % case)
    mixed = bytearray(cases.blob("ver1", 7))
    mixed[0] = 2
    identical(run_out(bytes(mixed)), run_out(cases.blob("ver1", 7)), "版本切换")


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


def _patch(blob, off, raw):
    b = bytearray(blob)
    b[off:off + len(raw)] = raw
    return bytes(b)


def check_malformed():
    good = cases.blob("equal", 7)
    exp = cases.base_run(good)
    base = struct.unpack_from("<d", good, 12)[0]
    step = struct.unpack_from("<d", good, 20)[0]
    bad = [
        (40001, good[:31], "头部不足"),
        (40001, good[:40], "数据区不足"),
        (40001, good[:-8], "尾部样本截断"),
    ]
    bad.append((40002, _patch(good, 0, bytes([0])), "版本0"))
    bad.append((40002, _patch(good, 0, bytes([4])), "版本4"))
    bad.append((40003, _patch(good, cases.HDR, struct.pack("<d", base + step * 0.5)), "半档"))
    bad.append((40003, _patch(good, cases.HDR, struct.pack("<d", base + step * cases.GRID)), "档号越界"))
    bad.append((40003, _patch(good, cases.HDR, struct.pack("<d", base - step)), "负档号"))
    bad.append((40003, _patch(good, 20, struct.pack("<d", 0.0)), "步长为0"))
    bad.append((40003, _patch(good, 20, struct.pack("<d", -1.0)), "步长为负"))
    bad.append((40004, _patch(good, cases.HDR, struct.pack("<d", float("nan"))), "NaN"))
    bad.append((40004, _patch(good, cases.HDR, struct.pack("<d", float("inf"))), "正无穷"))
    bad.append((40004, _patch(good, cases.HDR, struct.pack("<d", float("-inf"))), "负无穷"))
    b = bytearray(good)
    b[4:8] = (0).to_bytes(4, "little")
    bad.append((40005, bytes(b), "段数0"))
    b = bytearray(good)
    b[8:12] = (0).to_bytes(4, "little")
    bad.append((40005, bytes(b), "段长0"))
    b = bytearray(good)
    b[4:8] = (1024).to_bytes(4, "little")
    b[8:12] = (2048).to_bytes(4, "little")
    bad.append((40005, bytes(b), "样本总数越界"))
    bad.append((40005, good + b"\x00" * 8, "尾随字节"))
    for code, blob, tag in bad:
        expect_code(blob, code, tag)
        same(run_out(good), exp, "错误后复位/%s" % tag)


def check_numeric():
    for case in ("tiny", "huge"):
        for seed in (5, 13):
            blob = cases.blob(case, seed)
            same(run_out(blob), cases.exact_run(blob), "%s/%d" % (case, seed))
    blob = cases.blob("single", 7)
    same(run_out(blob), cases.exact_run(blob), "单样本")
    rows = cases.blob("dup", 7)
    same(run_out(rows), cases.exact_run(rows), "大量重复")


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


def check_scale():
    peaks = {}
    for case in ("equal", "ratio", "mid", "big"):
        blob = cases.blob(case, 11)
        peak, net = probe(blob)
        peaks[case] = peak
        if peak > PEAK_MAX:
            fail("%s 单次调用峰值新增 %d 字节超过 %d" % (case, peak, PEAK_MAX))
        if net > 1024:
            fail("%s 单次调用新增常驻分配 %d 字节" % (case, net))
    if peaks["big"] > peaks["equal"] + 1024:
        fail("峰值分配随输入增长：小 %d 字节，大 %d 字节" % (peaks["equal"], peaks["big"]))


def check_perf():
    blob = cases.blob("ratio", 11)
    t0 = time.perf_counter()
    exp = cases.base_run(blob)
    tb = time.perf_counter() - t0
    tn = best_time(blob)
    same(run_out(blob), exp, "性能档")
    ratio = tb / tn if tn > 0 else float("inf")
    if ratio < MIN_RATIO:
        fail("基准 %.3f ms、当前 %.3f ms，倍数 %.1f 未到 %.0f" % (tb * 1e3, tn * 1e3, ratio, MIN_RATIO))
    mid = cases.blob("s0", 11)
    big = cases.blob("s1", 11)
    drop = scale_drop(mid, big)
    if drop > SCALE_DROP:
        fail("规模放大 10 倍后吞吐下降 %.1f%% 超过 %.0f%%" % (drop * 100.0, SCALE_DROP * 100.0))


def check_stability():
    docs = []
    for case in ("equal", "skew", "dup", "huge"):
        blob = cases.blob(case, 31)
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
    blob = cases.blob("skew", 41)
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
    check_equivalence()
    check_order()
    check_version()
    check_malformed()
    check_numeric()
    check_scale()
    check_perf()
    check_stability()
    import bench
    bench.main()
    print("OK quantile")
    sys.exit(0)


if __name__ == "__main__":
    main()





