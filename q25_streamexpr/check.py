"""公开检查：切分/版本/规模/畸形/数值五类矩阵、资源、吞吐与稳定性。"""
import array
import gc
import math
import sys
import threading
import time
import tracemalloc

import cases
import core

REL = 1e-12
PEAK_MAX = 8192
MIN_RATIO = 20.0
SCALE_DROP = 0.10
EXACT_FIELDS = (0, 1, 2, 3, 6, 7)


def fail(msg):
    print("FAIL %s" % msg)
    sys.exit(1)


def new_out():
    return array.array("d", [0.0]) * 8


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


def run_parts(parts):
    pulled = [0]

    def feed():
        for p in parts:
            pulled[0] += 1
            yield p

    out = new_out()
    core.run(feed(), out)
    if pulled[0] > len(parts):
        fail("片段被重复消费 %d 次（共 %d 段）" % (pulled[0], len(parts)))
    return out


def feed(blob, size):
    return cases.split(blob, "fixed", size=size)


def check_split():
    for case, modes in (
        ("small", ("whole", "byte", "random")),
        ("mixed", ("whole", "byte", "random")),
        ("empty", ("whole", "byte", "random")),
        ("wide", ("whole", "random")),
        ("sub", ("whole", "random")),
        ("long", ("whole", "random")),
    ):
        blob = cases.blob(case, 7)
        exp = list(cases.base_run([blob]))
        same(exp, cases.exact_run(blob), "%s/两条参照" % case)
        for mode in modes:
            if mode == "whole":
                groups = [[blob]]
            elif mode == "byte":
                groups = [cases.split(blob, "byte")]
            else:
                groups = [cases.split(blob, "random", seed=s, k=k) for s, k in ((1, 2), (2, 5), (3, 23), (4, 97))]
            for parts in groups:
                same(run_parts(parts), exp, "%s/%s" % (case, mode))


def check_boundaries():
    blob = b"".join([cases.frame(1, b"(1+2)*3"), cases.frame(2, b"4-5"), cases.frame(3, b"6")])
    exp = list(cases.base_run([blob]))
    same(exp, cases.exact_run(blob), "边界/两条参照")
    n = len(blob)
    for i in range(n + 1):
        same(run_parts([blob[:i], blob[i:]]), exp, "单切点 %d" % i)
    for i in range(0, n, 3):
        for j in range(i, n, 5):
            same(run_parts([blob[:i], blob[i:j], blob[j:]]), exp, "双切点 %d/%d" % (i, j))
    for size in (1, 2, 3, 4, 5, 7, 8, 11):
        same(run_parts(feed(blob, size)), exp, "定长 %d" % size)


def check_version():
    frames = [(1, b"1+2"), (2, b"(3+4)*5"), (3, b"-6/7"), (1, b""), (2, b"  "), (3, b"8")]
    blob = b"".join(cases.frame(v, b) for v, b in frames)
    exp = list(cases.base_run([blob]))
    same(run_parts([blob]), exp, "版本混排")
    same(run_parts(feed(blob, 1)), exp, "版本混排/逐字节")
    first = list(run_parts([blob]))
    for _ in range(3):
        same(run_parts([blob]), first, "连续处理/复位")


def expect_code(parts, code, tag):
    try:
        core.run(iter(parts), new_out())
    except ValueError as e:
        if not e.args or e.args[0] != code:
            fail("%s 错误编号 %r 期望 %d" % (tag, e.args[:1], code))
        return
    except Exception as e:  # noqa: BLE001
        fail("%s 抛了 %r 期望 ValueError(%d)" % (tag, type(e).__name__, code))
    fail("%s 未报错，期望 %d" % (tag, code))


def check_malformed():
    good = cases.blob("small", 7)
    exp = list(cases.base_run([good]))
    zeros = [0.0] * 8
    same(run_parts([]), zeros, "空流")
    same(run_parts([b""]), zeros, "零长片段")
    same(run_parts([b"", b"", b""]), zeros, "全零长片段")
    deep = b"(" * 65 + b"1" + b")" * 65
    bad = [
        (40001, [good[:-1]], "帧体截断"),
        (40001, [good[:1]], "帧头截断"),
        (40002, [bytes([0, 1, 32])], "版本0"),
        (40002, [bytes([4, 1, 32])], "版本4"),
        (40003, [cases.frame(1, b"(1+2")], "左括号多余"),
        (40003, [cases.frame(1, b"1+2)")], "右括号多余"),
        (40003, [cases.frame(2, deep)], "嵌套过深"),
        (40004, [cases.frame(1, b"1 2")], "值相邻"),
        (40004, [cases.frame(1, b"@1")], "非法字节"),
        (40004, [cases.frame(1, b"*1")], "起始乘号"),
        (40004, [cases.frame(1, b"1+*2")], "运算符相邻"),
        (40004, [cases.frame(1, b"()")], "空括号"),
        (40004, [cases.frame(1, b"12.")], "数字截断"),
        (40005, [cases.frame(3, b"x" * 65537)], "帧体超长"),
        (40005, [cases.frame(1, b"1" * 33)], "数字超长"),
        (40005, [cases.frame(1, b"1e400")], "超出双精度"),
    ]
    for code, parts, tag in bad:
        expect_code(parts, code, tag)
        same(run_parts([good]), exp, "错误后复位/%s" % tag)
    expect_code([cases.frame(1, b"1+2")[:-1]], 40001, "切碎后截断")
    expect_code([cases.frame(1, b"1+2"), bytes([9, 0])], 40002, "第二帧版本坏")
    expect_code(feed(cases.frame(1, b"1 2"), 1), 40004, "逐字节喂坏帧")


def check_numeric():
    for case in ("wide", "sub"):
        for seed in (5, 13):
            blob = cases.blob(case, seed)
            exp = cases.exact_run(blob)
            same(run_parts([blob]), exp, "%s/%d" % (case, seed))
            same(run_parts(feed(blob, 3)), exp, "%s/%d/3字节" % (case, seed))
    tiny = cases.frame(1, b"5e-324 + 1e-323 + 2.5e-320")
    same(run_parts([tiny]), cases.exact_run(tiny), "次正规")
    big = cases.frame(2, b"1e300 + 5e299 + 2.5e299")
    same(run_parts([big]), cases.exact_run(big), "上界尺度")


def best_time(blob, size, reps=5):
    out = new_out()
    parts = feed(blob, size)
    core.run(iter(parts), out)
    best = float("inf")
    for _ in range(reps):
        t0 = time.perf_counter()
        core.run(iter(parts), out)
        dt = time.perf_counter() - t0
        if dt < best:
            best = dt
    return best


def scale_drop(a, b, size, reps=11):
    out = new_out()
    pa = feed(a, size)
    pb = feed(b, size)
    core.run(iter(pa), out)
    core.run(iter(pb), out)
    ta = []
    tb = []
    for _ in range(reps):
        t0 = time.perf_counter()
        core.run(iter(pa), out)
        ta.append(time.perf_counter() - t0)
        t0 = time.perf_counter()
        core.run(iter(pb), out)
        tb.append(time.perf_counter() - t0)
    ratios = []
    for i in range(reps):
        ratios.append((tb[i] / len(b)) / (ta[i] / len(a)))
    ratios.sort()
    return ratios[len(ratios) // 2] - 1.0

def probe(blob, size):
    out = new_out()
    parts = feed(blob, size)
    core.run(iter(parts), out)
    tracemalloc.start()
    gc.collect()
    base0, _p = tracemalloc.get_traced_memory()
    tracemalloc.reset_peak()
    core.run(iter(parts), out)
    cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return peak, cur - base0


def check_scale():
    peaks = {}
    for case, size in (("small", 1), ("ratio", 256), ("mid", 4096), ("bulk", 4096)):
        blob = cases.blob(case, 11)
        peak, net = probe(blob, size)
        peaks[case] = peak
        if peak > PEAK_MAX:
            fail("%s 单次调用峰值新增 %d 字节超过 %d" % (case, peak, PEAK_MAX))
        if net > 1024:
            fail("%s 单次调用新增常驻分配 %d 字节" % (case, net))
    if peaks["bulk"] > peaks["small"] + 1024:
        fail("峰值分配随输入增长：小 %d 字节，大 %d 字节" % (peaks["small"], peaks["bulk"]))


def check_perf():
    blob = cases.blob("ratio", 11)
    parts = feed(blob, 256)
    t0 = time.perf_counter()
    exp = cases.base_run(iter(parts))
    tb = time.perf_counter() - t0
    tn = best_time(blob, 256)
    same(run_parts(list(parts)), exp, "性能档")
    ratio = tb / tn if tn > 0 else float("inf")
    if ratio < MIN_RATIO:
        fail("基准 %.3f ms、当前 %.3f ms，倍数 %.1f 未到 %.0f" % (tb * 1e3, tn * 1e3, ratio, MIN_RATIO))
    mid = cases.blob("s0", 11)
    big = cases.blob("s1", 11)
    drop = scale_drop(mid, big, 1024)
    if drop > SCALE_DROP:
        fail("规模放大 10 倍后吞吐下降 %.1f%% 超过 %.0f%%" % (drop * 100.0, SCALE_DROP * 100.0))


def check_stability():
    docs = []
    for case, size in (("small", 1), ("mixed", 5), ("wide", 3), ("empty", 2)):
        blob = cases.blob(case, 31)
        docs.append((feed(blob, size), cases.base_run([blob])))
    errors = []
    barrier = threading.Barrier(8)

    def work(k):
        try:
            barrier.wait()
            for r in range(3):
                parts, exp = docs[(k + r) % len(docs)]
                same(run_parts(parts), exp, "线程%d" % k)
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
    exp = list(cases.base_run([blob]))
    for _ in range(20):
        run_parts(feed(blob, 2))
    tracemalloc.start()
    gc.collect()
    base0 = tracemalloc.get_traced_memory()[0]
    for _ in range(300):
        same(run_parts(feed(blob, 2)), exp, "重复300轮")
    gc.collect()
    end = tracemalloc.get_traced_memory()[0]
    tracemalloc.stop()
    if end - base0 > 8192:
        fail("重复 300 轮后常驻内存增长 %d 字节" % (end - base0))


def main():
    check_split()
    check_boundaries()
    check_version()
    check_malformed()
    check_numeric()
    check_scale()
    check_perf()
    check_stability()
    import bench
    bench.main()
    print("OK streamexpr")
    sys.exit(0)


if __name__ == "__main__":
    main()










