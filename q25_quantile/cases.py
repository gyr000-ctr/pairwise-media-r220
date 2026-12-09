"""分段到达的采样流语料（种子驱动；验收侧另有未公开的到达顺序与畸形构造）。

一份采样流 = 32 字节头 + 段数×段长 个 f64。
头 = 版本(u8)、标志(u8)、保留(u16)、段数(u32)、段长(u32)、基准值(f64)、步长(f64)，小端。
取值都落在 基准值 + 步长×档号 上，档号取 0..511。
到达顺序（段与段内样本的先后）由版本决定：1 号版顺序、2 号版段逆序、3 号版段内样本逆序。
"""
import base64
import math
import random
import struct
import zlib
from fractions import Fraction

HDR = 28
GRID = 512
KMAX = 1024
MMAX = 4096
NMAX = 1048576
PUBLIC = ("equal", "skew", "single", "dup", "ver1", "ver2", "ver3",
          "tiny", "huge", "ratio", "mid", "big")

_SHAPES = {
    "equal": (1, 8, 64),
    "skew": (1, 6, 96),
    "single": (1, 1, 1),
    "dup": (1, 4, 32),
    "ver1": (1, 5, 40),
    "ver2": (2, 5, 40),
    "ver3": (3, 5, 40),
    "tiny": (1, 4, 32),
    "huge": (2, 4, 32),
    "ratio": (1, 512, 64),
    "mid": (1, 100, 512),
    "big": (3, 1024, 512),
    "s0": (1, 2, 256),
    "s1": (1, 20, 256),
}

_BLOB = "eNqVVUtv4jAQvkfa/zDLKYFAkxAorQin7qNC7KGHvaAIJeCUlNRhExOp/35n7DyLWFgQlf358zcznkfj92OaCXgPxF6L1ToX2WkrNO3n0wt44My0Hy/PT7ia2I72/Os7rqIkDYTei3nUMzRN27EINqexo4dJGpqQRpHxqAF+MiZOGYeYi1GUpe+b8EOwXLLWSHrEHwzA9U3oJbEQCWvU/pwCLuKE6XkmTOAmBCaEpapAD3QOQ7AN6EMgsSRFUMDdHYTKstwOCe+XUBzRbgA2zIErpZaPaGedpD6e6xmgCknrCqQ7PmqVFEM7v1a6nadJwWR8pasc3UgYV1DlBUcH8G1bLgRxzuB3kJzYtyxLM921LMtW/IJRKPLJLL9SIHCOgaSZXC5gfEXMUWJLlGolylXoqovOFBoGKOOVxTA68WOwPWwoi3pvvuuZoMi2Y1R+5YIdr19wLKMVyLIKY4lB2Jbj0npVgSsEXethqgh9ubctdza5n16Jd6Ji4Izt0CUq5EGp0IdZOw/EuC0R8sLilgul8SJIcjS+VsFGGMMbdgJe4a9Ml84YjVBx/eVUFG8UQf2EVT3AVw//UDmA5wE1abUe4qYxc9HnshToc6D2KrDeqQIM7AVKbNvagaxhT+sHg8wc8BmtkaWWCw9oWtxgcWy0NWW1DVQN9StxCur/lOjNR8HxyPhOLxScM8abNATbLW3QX78uBUpNzl5byWkl5lPe2jmr1GuDaHxNQlRnmCm/8QvHBCUYpyvb6XSnOdpyUQ4JJDUwOopJrmctsrpnNp19GpNIwo6s+7qiOv+gOl3q+BL1AdlWl+te5Epyiy2HM03KVtXu43MskkUby6nafWZZ43MU6sK1eHHOXqCJc7Y0W3TimFAcSdrBpoTt4w5232Rj2fkfgIfaF/z+Beb13B4="
_CACHE = {}


def shape(case):
    if case not in _SHAPES:
        raise ValueError(case)
    return _SHAPES[case]


def _step(case):
    if case == "tiny":
        return math.ldexp(1.0, -1000)
    if case == "huge":
        return math.ldexp(1.0, 900)
    return 0.25


def _idxs(case, count, rnd):
    if case == "equal":
        return [rnd.randrange(GRID) for _ in range(count)]
    if case == "skew":
        return [min(GRID - 1, int(rnd.expovariate(0.08))) for _ in range(count)]
    if case == "single":
        return [77]
    if case == "dup":
        return [rnd.choice((3, 3, 3, 500)) for _ in range(count)]
    return [rnd.randrange(GRID) for _ in range(count)]


def make(case="equal", seed=7):
    ver, K, M = shape(case)
    rnd = random.Random(seed)
    step = _step(case)
    base = step * 512.0
    idxs = _idxs(case, K * M, rnd)
    out = bytearray()
    out += bytes([ver, 0])
    out += (0).to_bytes(2, "little")
    out += K.to_bytes(4, "little") + M.to_bytes(4, "little")
    out += _f64(base) + _f64(step)
    for i in idxs:
        out += _f64(base + step * i)
    return bytes(out)


def _f64(v):
    return struct.pack("<d", float(v))


def blob(case="small", seed=7):
    key = (case, seed)
    got = _CACHE.get(key)
    if got is None:
        got = make(case, seed)
        _CACHE[key] = got
    return got


def permute(blob, seed=7):
    """把段顺序打乱（用于检验结果与到达顺序无关）。"""
    K = _u32(blob, 4)
    M = _u32(blob, 8)
    rnd = random.Random(seed)
    order = list(range(K))
    rnd.shuffle(order)
    out = bytearray(blob[:HDR])
    out[0] = 1
    for k in order:
        out += blob[HDR + k * M * 8:HDR + (k + 1) * M * 8]
    return bytes(out)


def _u32(blob, off):
    return int.from_bytes(blob[off:off + 4], "little")


def _f64val(blob, off):
    return struct.unpack_from("<d", blob, off)[0]


# ---------------------------------------------------------------------------
# 参照 A：只读基准程序（仓库不带可读源码，行为与耗时都以它为准）
# ---------------------------------------------------------------------------

_NS = {}
exec(compile(zlib.decompress(base64.b64decode(_BLOB)), "<ref-a>", "exec"), _NS)
base_run = _NS["solve"]


# ---------------------------------------------------------------------------
# 参照 B：精确有理数参照（算法不同：整体排序 + 有理数插值）
# ---------------------------------------------------------------------------

def exact_run(blob):
    """整体取值、排序后按类型 7 分位定义精确插值，返回 8 个 float。"""
    n = len(blob)
    if n < HDR:
        raise ValueError(40001)
    ver = blob[0]
    if ver < 1 or ver > 3:
        raise ValueError(40002)
    K = _u32(blob, 4)
    M = _u32(blob, 8)
    base = struct.unpack_from("<d", blob, 12)[0]
    step = struct.unpack_from("<d", blob, 20)[0]
    if K < 1 or K > KMAX or M < 1 or M > MMAX or K * M > NMAX:
        raise ValueError(40005)
    need = HDR + K * M * 8
    if n < need:
        raise ValueError(40001)
    if n > need:
        raise ValueError(40005)
    vals = []
    for j in range(K * M):
        v = struct.unpack_from("<d", blob, HDR + j * 8)[0]
        if v != v or v == math.inf or v == -math.inf:
            raise ValueError(40004)
        idx = (v - base) / step
        if idx != int(idx) or idx < 0.0 or idx >= GRID:
            raise ValueError(40003)
        if base + step * int(idx) != v:
            raise ValueError(40003)
        vals.append(Fraction(v))
    vals.sort()
    out = [0.0] * 8
    out[0] = float(len(vals))
    for t, (a, b) in enumerate(((1, 4), (1, 2), (9, 10), (99, 100))):
        out[1 + t] = float(_q(vals, a, b))
    out[5] = float(vals[0])
    out[6] = float(vals[-1])
    out[7] = float(K)
    return out


def _q(vals, a, b):
    n = len(vals)
    t = (n - 1) * a
    lo = t // b
    r = t - lo * b
    if lo + 1 < n:
        return vals[lo] + Fraction(r, b) * (vals[lo + 1] - vals[lo])
    return vals[lo]




