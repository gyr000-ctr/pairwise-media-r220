"""带重叠的分块序列语料（种子驱动；验收侧另有未公开的分块与畸形构造）。

一份分块流 = 24 字节头 + 块数×块长 个 f64。
头 = 版本(u8)、保留(3)、块数(u32)、块长(u32)、重叠数(u32)、尺度(f64)，小端。
相邻块之间重叠 O 个样本：第 k 块（k≥1）的前 O 个与第 k-1 块的后 O 个是同一批样本。
版本决定重叠区的比对口径：1 号版要求逐位相同，2 号版允许 1e-12 相对差，3 号版允许 1e-6 相对差。
"""
import base64
import math
import random
import struct
import zlib
from fractions import Fraction

HDR = 24
KMAX = 1024
MMAX = 4096
PUBLIC = ("small", "noover", "wide", "tol", "ver1", "ver2", "ver3",
          "cancel", "scaleup", "scaledown", "ratio", "mid", "big")

_SHAPES = {
    "small": (1, 3, 8, 2),
    "noover": (1, 4, 6, 0),
    "wide": (2, 4, 16, 5),
    "tol": (3, 4, 16, 5),
    "ver1": (1, 4, 12, 3),
    "ver2": (2, 4, 12, 3),
    "ver3": (3, 4, 12, 3),
    "cancel": (1, 3, 6, 2),
    "scaleup": (2, 3, 8, 2),
    "scaledown": (3, 3, 8, 2),
    "ratio": (1, 64, 256, 4),
    "mid": (1, 25, 2048, 8),
    "big": (1, 250, 2048, 8),
    "s0": (1, 2, 256, 4),
    "s1": (1, 20, 256, 4),
}

_BLOB = "eNqdVd+PmkAQfuevmPoEp3KAaK9GfWqbNsSa9KEvxphVlx4ngoGFXP/7m9nlp3DxUhPj+s03M9/OfgvB5RonAi5MPGuBWqciyY5C0358/Q1LcFzt56/vuPDDmAl9EET+wNA07cR92GcTRz+E8WEEse8bcw3wk3CRJREEkTD9JL7sD/8ETyVri6Q5fmEI7m4EgzAQIuRVtTQOcy6JRaUIu4Y8UpBEAh/BBaAyxZD9WJBy+MPCjH9LkjjRXcuybMXPeYI1ZG9rV1YgcAE2xIlcrmByp5ijinlYqrFjV6HrNvqk0E0btYsS6ZGFHENqxGYWXdnxvKcx6YPFaTCCgj4zGnq9Uq2HWm3LcWm9LsE1gq71ZUbrDayWCKiVRO/sbKpkRZyfUBUd+BC7PGCNB3hqTpwYHxu5TFh9JGFaJaixfFoWC9RfDGoJ5L3m//EtYJnWx/qIOARJLz2AyTbwEBN0m49tp4E7Ckd4Vhwc5+TGrTqUlF34/sqCJKWKEoozQXEsv6tm56POM14ElBX95bpn1ELxnI/numDJfqnZ6wZbWvm+bdT56Wd5gEN4MUhJ5aTyQ7ukWefyAjRmnJfzbTd+d67FBWhtyWTXK49Oel7HsN+5XfFmpxuj25DRbnHm2/GGdrLrEA7qXh/P254gtmS0mUO38M3xDdEDHQ6dfX8m3RJ2wKcZjIEZ8IjPzVedAGaMVAB/0TUTxzJ6C6CyE94O9GJ/g3eHPanr0VxM/ipozspHNGJ5F5Rt1Vw2812dI2LByP70nDf9NLvoVKWOhzFIH1TAcwDKDC1/5nRqlDnvt9T/OUemL1BDN13qyrvsFQrssqXomo13Es1fvbroVSJ3bbQYNjHUfB7VY6UVdprhqkQvdUJUVNwXcymG+vpi01qj7qGzbLq4m7bKWc2p7dumfK4pntF8FWNQewNB5vTn"
_CACHE = {}


def shape(case):
    if case not in _SHAPES:
        raise ValueError(case)
    return _SHAPES[case]


def _f64(v):
    return struct.pack("<d", float(v))


def _scale(case):
    if case == "scaleup":
        return 1e300
    if case == "scaledown":
        return 1e-300
    return 1.0


def _tolerance(ver):
    return 0.0 if ver == 1 else (1e-12 if ver == 2 else 1e-6)


def make(case="small", seed=7):
    ver, K, M, O = shape(case)
    rnd = random.Random(seed)
    scale = _scale(case)
    seq = []
    if case == "cancel":
        pool = (1e16, 1.0, -1e16, 3.0, -3.0, 1e-16)
        for i in range(K * M - (K - 1) * O):
            seq.append(rnd.choice(pool))
    else:
        for i in range(K * M - (K - 1) * O):
            seq.append(rnd.uniform(-2.0, 2.0) * scale)
    step = M - O
    blocks = []
    for k in range(K):
        blocks.append(list(seq[k * step:k * step + M]))
    if ver >= 2:
        for k in range(1, K):
            for j in range(O):
                v = blocks[k][j]
                blocks[k][j] = v * (1.0 + 0.5 * _tolerance(ver))
    out = bytearray(bytes([ver, 0, 0, 0]))
    out += K.to_bytes(4, "little") + M.to_bytes(4, "little") + O.to_bytes(4, "little")
    out += _f64(scale)
    for b in blocks:
        for v in b:
            out += _f64(v)
    return bytes(out)


def blob(case="small", seed=7):
    key = (case, seed)
    got = _CACHE.get(key)
    if got is None:
        got = make(case, seed)
        _CACHE[key] = got
    return got


# ---------------------------------------------------------------------------
# 参照 A：只读基准程序（仓库不带可读源码，行为与耗时都以它为准）
# ---------------------------------------------------------------------------

_NS = {}
exec(compile(zlib.decompress(base64.b64decode(_BLOB)), "<ref-a>", "exec"), _NS)
base_run = _NS["solve"]


# ---------------------------------------------------------------------------
# 参照 B：精确有理数参照（算法不同：整体取值 + 有理数求和）
# ---------------------------------------------------------------------------

def exact_run(blob):
    """整体重算去重后的统计量，用有理数求和，返回 8 个 float。"""
    n = len(blob)
    if n < HDR:
        raise ValueError(40001)
    ver = blob[0]
    if ver < 1 or ver > 3:
        raise ValueError(40002)
    K = int.from_bytes(blob[4:8], "little")
    M = int.from_bytes(blob[8:12], "little")
    O = int.from_bytes(blob[12:16], "little")
    scale = struct.unpack_from("<d", blob, 16)[0]
    if K < 1 or K > KMAX or M < 1 or M > MMAX or O >= M or O > MMAX:
        raise ValueError(40005)
    need = HDR + K * M * 8
    if n < need:
        raise ValueError(40001)
    if n > need:
        raise ValueError(40005)
    if scale != scale or scale == math.inf or scale == -math.inf or scale == 0.0:
        raise ValueError(40005)
    blocks = []
    for k in range(K):
        vals = []
        for j in range(M):
            v = struct.unpack_from("<d", blob, HDR + (k * M + j) * 8)[0]
            if v != v or v == math.inf or v == -math.inf:
                raise ValueError(40004)
            vals.append(Fraction(v))
        blocks.append(vals)
    tol = Fraction(1, 10 ** 12) if ver == 2 else (Fraction(1, 10 ** 6) if ver == 3 else Fraction(0))
    same_pairs = 0
    for k in range(1, K):
        for j in range(O):
            a = blocks[k - 1][M - O + j]
            b = blocks[k][j]
            if a != b:
                d = abs(b - a) / max(abs(a), abs(b), Fraction(1, 10 ** 320))
                if d > tol:
                    raise ValueError(40003)
            else:
                same_pairs += 1
    keep = []
    keep.extend(blocks[0])
    for k in range(1, K):
        keep.extend(blocks[k][O:])
    tot = Fraction(0)
    lo = None
    hi = None
    for v in keep:
        tot += v
        if lo is None or v < lo:
            lo = v
        if hi is None or v > hi:
            hi = v
    sc = Fraction(scale)
    out = [0.0] * 8
    out[0] = float(len(keep))
    out[1] = float(tot / sc)
    out[2] = float(tot / len(keep) / sc)
    out[3] = float(lo / sc)
    out[4] = float(hi / sc)
    out[5] = float((K - 1) * O)
    out[6] = float(same_pairs)
    out[7] = float(K)
    return out


