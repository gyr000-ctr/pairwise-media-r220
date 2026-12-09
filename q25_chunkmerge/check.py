"""公开检查：去重正确性、版本口径、错误编号、资源、吞吐与稳定性。"""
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
EXACT_FIELDS = (0, 5, 6, 7)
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


def check_equivalence():
    for case in cases.PUBLIC:
        if case in BIG:
            continue
        for seed in (3, 7, 19):
            blob = cases.blob(case, seed)
            got = run_out(blob)
            same(got, cases.base_run(blob), "%s/%d/基准" % (case, seed))
            same(got, cases.exact_run(blob), "%s/%d/精确" % (case, seed))


def check_version():
    ref = run_out(cases.blob("ver1", 7))
    for case in ("ver2", "ver3"):
        got = run_out(cases.blob(case, 7))
        for i in (0, 1, 2, 3, 4, 5, 7):
            if float(got[i]) != float(ref[i]):
                fail("%s 与 1 号版第 %d 项 %r / %r 不一致（同一批样本）" % (case, i, got[i], ref[i]))
        if float(got[6]) > float(ref[6]):
            fail("%s 重叠区逐位相同数 %r 不该多于 1 号版的 %r" % (case, got[6], ref[6]))
    noover = run_out(cases.blob("noover", 7))
    if float(noover[5]) != 0.0 or float(noover[6]) != 0.0:
        fail("无重叠时第 5/6 项应为 0，实际 %r/%r" % (noover[5], noover[6]))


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
    good = cases.blob("small", 7)
    exp = cases.base_run(good)
    K = int.from_bytes(good[4:8], "little")
    M = int.from_bytes(good[8:12], "little")
    O = int.from_bytes(good[12:16], "little")
    head = struct.unpack_from("<d", good, cases.HDR + (M - O) * 8)[0]
    bad = [
        (40001, good[:20], "头部不足"),
        (40001, good[:cases.HDR], "无数据区"),
        (40001, good[:-8], "数据区不足"),
    ]
    bad.append((40002, _patch(good, 0, bytes([0])), "版本0"))
    bad.append((40002, _patch(good, 0, bytes([4])), "版本4"))
    bad.append((40003, _patch(good, cases.HDR + M * 8, struct.pack("<d", head * 1.5)), "重叠区不一致"))
    bad.append((40004, _patch(good, cases.HDR, struct.pack("<d", float("nan"))), "NaN"))
    bad.append((40004, _patch(good, cases.HDR + 8, struct.pack("<d", float("inf"))), "正无穷"))
    bad.append((40004, _patch(good, cases.HDR, struct.pack("<d", float("-inf"))), "负无穷"))
    b = bytearray(good)
    b[4:8] = (0).to_bytes(4, "little")
    bad.append((40005, bytes(b), "块数0"))
    b = bytearray(good)
    b[8:12] = (0).to_bytes(4, "little")
    bad.append((40005, bytes(b), "块长0"))
    b = bytearray(good)
    b[12:16] = (M).to_bytes(4, "little")
    bad.append((40005, bytes(b), "重叠不小于块长"))
    bad.append((40005, _patch(good, 16, struct.pack("<d", 0.0)), "尺度为0"))
    bad.append((40005, good + b"\x00" * 8, "尾随字节"))
    for code, blob, tag in bad:
        expect_code(blob, code, tag)
        same(run_out(good), exp, "错误后复位/%s" % tag)
    tol_case = cases.blob("tol", 7)
    K2 = int.from_bytes(tol_case[4:8], "little")
    M2 = int.from_bytes(tol_case[8:12], "little")
    big_bad = _patch(tol_case, cases.HDR + M2 * 8, struct.pack("<d", 1e9))
    expect_code(big_bad, 40003, "3 号版超出容差")
    if K2 < 2:
        fail("容差语料块数不足")


def check_numeric():
    for case in ("scaleup", "scaledown", "cancel"):
        for seed in (5, 13):
            blob = cases.blob(case, seed)
            same(run_out(blob), cases.exact_run(blob), "%s/%d" % (case, seed))
    plain = cases.blob("small", 7)
    same(run_out(plain), cases.exact_run(plain), "普通尺度")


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
    for case in ("small", "ratio", "mid", "big"):
        blob = cases.blob(case, 11)
        peak, net = probe(blob)
        peaks[case] = peak
        if peak > PEAK_MAX:
            fail("%s 单次调用峰值新增 %d 字节超过 %d" % (case, peak, PEAK_MAX))
        if net > 1024:
            fail("%s 单次调用新增常驻分配 %d 字节" % (case, net))
    if peaks["big"] > peaks["small"] + 1024:
        fail("峰值分配随输入增长：小 %d 字节，大 %d 字节" % (peaks["small"], peaks["big"]))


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
    for case, seed in (("small", 31), ("wide", 32), ("tol", 33), ("ver3", 34)):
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
    check_equivalence()
    check_version()
    check_malformed()
    check_numeric()
    check_scale()
    check_perf()
    check_stability()
    import bench
    bench.main()
    print("OK chunkmerge")
    sys.exit(0)


if __name__ == "__main__":
    main()





