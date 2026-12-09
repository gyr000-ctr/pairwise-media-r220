"""分段到达的采样流的分位数聚合（到达顺序无关、直方图口径）。

输入是一份"采样流"字节串，布局：
  28 字节头 = 版本(u8)、标志(u8)、保留(u16)、段数(u32)、段长(u32)、基准值(f64)、步长(f64)，
  全部小端；随后是 段数×段长 个 f64（小端）。每个样本都必须正好等于
  基准值 + 步长×档号，档号取 0..511 的整数。到达顺序由版本决定：1 号版按存储顺序、
  2 号版段与段之间逆序、3 号版段内样本逆序（同一批样本，到达顺序不同）。

实现口径：逐样本校验后折算成网格档号，只累加一张 512 格直方图；统计量只由这张直方图
决定，与到达顺序（段序、段内序、版本）完全无关，因此结果逐位一致。4 个分位按类型 7
（线性插值）定义：把样本升序排成 x[0..n-1]；对既约分数 q=a/b，令 i 与 r 满足
(n-1)a = i·b + r 且 0 ≤ r < b，结果为 x[i]+(r/b)×(x[i+1]-x[i])（i+1 越界时取 x[i]）。
直方图从低档号扫到高档号，按秩次把 8 个端点一次落位，插值在扫描结束后做。

结果写入调用方给的 out（长度至少 8 的 double 可变序列）：
  0 样本个数、1/2/3/4 分位 0.25/0.5/0.9/0.99、5 最小值、6 最大值、7 段数。

错误编号：40001 头部不足 28 字节或数据区字节数少于 段数×段长×8；40002 版本号不在 1..3；
40003 基准值/步长非法，或某样本不在网格上（档号非整数或超出 0..511）；40004 样本为 NaN 或无穷；
40005 段数不在 1..1024、段长不在 1..4096、样本总数超过 1048576，或数据区之后有多余字节。
头部与规模先校验，逐样本校验在其后；出错抛异常前直方图已复位，下一次调用不受影响。

接口约束：结果只写进 out，不返回新容器；直方图、零页与端点暂存都放在线程本地状态里
跨调用复用，单次调用不新增常驻堆对象，4 MB 输入下峰值新增内存不超过 4 KB；
8 线程各自持有线程本地状态，结果与单线程逐位一致。
"""

import struct
import threading

_HDR = 28
_GRID = 512
_KMAX = 1024
_MMAX = 4096
_NMAX = 1048576
_INF = float("inf")
_QS = ((1, 4), (1, 2), (9, 10), (99, 100))
_ZERO_PAGE = bytes(_GRID * 8)
_LOCAL = threading.local()


def _state():
    """线程本地状态：4 KB 零页 + 同址的 512 格 u64 直方图 + 端点暂存（均为视图）。"""
    state = getattr(_LOCAL, "state", None)
    if state is None:
        page = bytearray(_GRID * 8)
        scratch = memoryview(bytearray(24 * 8)).cast("d")
        state = _LOCAL.state = (memoryview(page), memoryview(page).cast("Q"), scratch)
    return state


def run(blob, out):
    """按上面的口径把统计量写进 out（长度至少 8）。"""
    n = len(blob)
    if n < _HDR:
        raise ValueError(40001)
    ver = blob[0]
    if ver < 1 or ver > 3:
        raise ValueError(40002)
    K, M = struct.unpack_from("<II", blob, 4)
    base, step = struct.unpack_from("<dd", blob, 12)
    if K < 1 or K > _KMAX or M < 1 or M > _MMAX or K * M > _NMAX:
        raise ValueError(40005)
    need = _HDR + K * M * 8
    if n < need:
        raise ValueError(40001)
    if n > need:
        raise ValueError(40005)
    total = K * M
    out[0] = total
    out[7] = K

    page, cnt, scratch = _state()
    vals = None
    try:
        vals = memoryview(blob)[_HDR:].cast("d")
        # 逐样本：档号 t = (v-base)/step 必须是非负整数、落在 0..511，且回代等于 v。
        # 一次除法同时挡住 NaN/无穷/半档/越界；步长为负时 t 为负自然落空。
        # 步长为 0 无法做除法（参照程序在这里会抛 ZeroDivisionError），按约定编号直接拒。
        if step == 0.0:
            raise ValueError(40003)
        for v in vals:
            t = (v - base) / step
            if 0.0 <= t < 512.0:
                iv = int(t)
                if t == iv and base + step * iv == v:
                    cnt[iv] += 1
                    continue
            if v != v or v == _INF or v == -_INF:
                raise ValueError(40004)
            raise ValueError(40003)

        # 分位 k 的两个端点秩（x[i] 与 x[i+1]）放槽位 2k/2k+1；秩用整数算：
        # t=(n-1)a，i=t//b，r=t-i·b，权重 r/b。x[i+1] 越界时两端都用 x[i]。
        # 4 个端点对共 8 个槽位，最坏只有 8 个，插入排序即可排定落位顺序且不分配。
        nm1 = total - 1
        for k in range(4):
            a, b = _QS[k]
            t = nm1 * a
            i = t // b
            scratch[2 * k] = i
            if i + 1 < total:
                scratch[2 * k + 1] = i + 1
                scratch[8 + k] = (t - i * b) / b
            else:
                scratch[2 * k + 1] = i
        slots = [0, 1, 2, 3, 4, 5, 6, 7]
        for a in range(1, 8):
            s = slots[a]
            ra = scratch[s]
            b_ = a
            while b_ and scratch[slots[b_ - 1]] > ra:
                slots[b_] = slots[b_ - 1]
                b_ -= 1
            slots[b_] = s

        # 从低档号扫到高档号；秩按累计计数落位。值统一用 base+step×档号重建，逐位可复现。
        # 秩相同的槽位落在同一档，这里一次性填同一个值即可。
        cum = 0
        ptr = 0
        first = -1
        last = -1
        for i in range(_GRID):
            ci = cnt[i]
            if ci:
                cum += ci
                if first < 0:
                    first = i
                last = i
                while ptr < 8 and scratch[slots[ptr]] < cum:
                    val = base + step * i
                    scratch[12 + slots[ptr]] = val
                    ptr += 1

        for k in range(4):
            lo = scratch[12 + 2 * k]
            hi = scratch[13 + 2 * k]
            out[1 + k] = lo + scratch[8 + k] * (hi - lo)
        vf = base + step * first
        vl = base + step * last
        out[5] = vf if vf < vl else vl
        out[6] = vl if vf < vl else vf
    finally:
        if vals is not None:
            vals.release()
        page[:] = _ZERO_PAGE
