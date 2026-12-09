import base64
import math
import random
import struct
import zlib
from fractions import Fraction

_U32 = struct.Struct("<I")
_F64 = struct.Struct("<d")
HDR = 24
KMAX = 1024
BMAX = 1024
LMAX = 4096

PUBLIC = ("small", "ragged", "wide", "fullrows", "zerorows", "ver1", "ver2", "ver3",
          "scaleup", "scaledown", "cancel", "perf", "bulk", "mid", "huge")

_SHAPES = {
    "small": (1, 2, 3, 8),
    "ragged": (2, 3, 5, 11),
    "wide": (3, 4, 2, 64),
    "fullrows": (1, 3, 4, 16),
    "zerorows": (2, 2, 6, 9),
    "ver1": (1, 2, 4, 12),
    "ver2": (2, 2, 4, 12),
    "ver3": (3, 2, 4, 12),
    "scaleup": (1, 2, 3, 10),
    "scaledown": (3, 2, 3, 10),
    "cancel": (2, 2, 3, 9),
    "perf": (1, 32, 16, 32),
    "bulk": (2, 16, 64, 128),
    "mid": (2, 8, 64, 100),
    "huge": (2, 8, 64, 1024),
}

_BLOB = "eNqNVk1v2kAQvftXTHOyQ0Js49A0Ag6ojRqBemjVXhBCDl43DmaN1sZRpP74zuz6+0PGUsJ6583svDczC8HxFIkEjm7yqgVqHSfivE80bfd7YsM8ex3/kh/61ez5ytB2T1Onw+Sh6fvXn2ixHe35xxMu/DBy0RRwH22a5jEfdiHjO9x8CaOXG4h8/wbejUcN8Al8eIf5HCz1So9gyVlwIPAGsdsazu7HwT/Q8xcYgbWF2QweDK2CJYLjMz+5+8POF9GxzMjYmNs8Wz/gQcL0NEsx803p+BRc7uH/T3MgtsXLLb5l7nEUpkwGzvw5ioICqK2cDIcZoHAVNm4QM/jjhmf2TYhI6I5pmpbCp0xgDMnNLOSgzRlYEAm5XMBkIJitgq0wVI8OjpHHX/aDHgrQuh9k2QUq3rshIyR2UBdyalRIrXJKKyRkmbZD62W+uaxsrvPNNW465pfpAPuJYo9NBLp1A7ZkS8LdYqeoOoVoW8E1LNUrYx5uUHePyHaNvtlijX8P1UoS9rJSSofFJQ73ygE7J8Y0NipHHwkHEHB04X+ZzkOjjELIsXs6Me7p9YlTHAKiQJNnFKFCTrHIsQyDGYaU4rrcGhLVo4mrS6UmJ3qPd/45JGHN4lDRkz8djJlsxJYmrXl8EWqEl4U0ufs9CWOOzW1Rj9cgTiLxURfsUB64qpzX0HJpNE7EIAfqBpKuZiHHt9IxS7rhLue2v+09dUnpQrbTCN4M4lCMQvWhlomS1rXUfDoL5BgtbCZR3ilpiUiixKVS0VfD2I/PRz3DlhAumITQfdYyki4p6ZJZ6nleQGOIAlYcBSq+Y2QydatVsapJvYUOmE0wRfcu43SXXVSUptxgIeaCzVXOVwTy1tdKJSG7+S9WIMXLIozazGXstI1eYKTHjhLW0MRoQowwyjANQjuExijD6BcWJ10sD5WhOtC3baOcJ1ck5RReOHKyB+gXyKF78HqHz972DAWlUdyJA5Not0bRaBaEwrUPOtZmhjAGKksjkq+lyl2DfcQKk8Td2WfiH2u1u6faSQv6y8+FLE93paflQKzqM/C5tBSXa+3HEoK0/6V2lx4="


def shape(case):
    if case not in _SHAPES:
        raise ValueError(case)
    return _SHAPES[case]


def _lens(case, K, B, L, rnd):
    nl = K * B
    if case == "fullrows":
        return [L] * nl
    if case == "zerorows":
        return [0 if i % 3 else (i * 5) % (L + 1) for i in range(nl)]
    return [rnd.randint(0, L) for _ in range(nl)]


def _values(case, count, scale, rnd):
    if case in ("scaleup", "scaledown"):
        return [float(rnd.randint(-40, 40)) * scale for _ in range(count)]
    if case == "cancel":
        pool = (1e16, 1.0, -1e16, 3.0, 1e-16, -3.0)
        return [rnd.choice(pool) for _ in range(count)]
    return [rnd.uniform(-2.0, 2.0) for _ in range(count)]


def _assemble(rows_per_batch, ver, scale, width=None):
    K = len(rows_per_batch)
    B = len(rows_per_batch[0])
    L = width or 1
    for row in rows_per_batch:
        for r in row:
            if len(r) > L:
                L = len(r)
    out = bytearray(struct.pack("<BBHIII", ver, 0, 0, K, B, L))
    out += _F64.pack(float(scale))
    w = (1, 2, 4)[ver - 1]
    for row in rows_per_batch:
        for r in row:
            out += len(r).to_bytes(w, "little")
    pad = b"\x00" * (L * 8)
    for row in rows_per_batch:
        for r in row:
            ln = len(r)
            out += b"".join([_F64.pack(v) for v in r])
            out += pad[ln * 8:]
    return bytes(out)


def make(rows_per_batch, ver=1, scale=1.0, width=None):
    """把若干批（每批是若干行，行是取值序列）打成一份批描述符。"""
    return _assemble(rows_per_batch, ver, float(scale), width)


def pack(rows, ver=1, scale=1.0, width=None):
    """把单批的逐行取值打成一份批描述符。"""
    return _assemble([rows], ver, float(scale), width)


def blob(case="small", seed=7):
    ver, K, B, L = shape(case)
    rnd = random.Random(seed)
    scale = 1.0
    if case == "scaleup":
        scale = 1e300
    elif case == "scaledown":
        scale = 1e-300
    lens = _lens(case, K, B, L, rnd)
    vals = _values(case, sum(lens), scale, rnd)
    rows = []
    p = 0
    for k in range(K):
        batch = []
        for i in range(B):
            ln = lens[k * B + i]
            batch.append(vals[p:p + ln])
            p += ln
        rows.append(batch)
    return _assemble(rows, ver, scale, L)


# ---------------------------------------------------------------------------
# 参照 A：只读基准程序（仓库不带可读源码，行为与耗时都以它为准）
# ---------------------------------------------------------------------------

_NS = {}
exec(compile(zlib.decompress(base64.b64decode(_BLOB)), "<ref-a>", "exec"), _NS)
base_run = _NS["solve"]


# ---------------------------------------------------------------------------
# 参照 B：精确有理数参照（算法不同；规模小，用于精度与语义对照）
# ---------------------------------------------------------------------------

def exact_run(blob):
    """用有理数精确重算同一份描述符，返回 8 个 float（已除掉头里的尺度）。"""
    n = len(blob)
    if n < HDR:
        raise ValueError(40001)
    ver = blob[0]
    if ver < 1 or ver > 3:
        raise ValueError(40002)
    K, B, L = _U32.unpack_from(blob, 4)[0], _U32.unpack_from(blob, 8)[0], _U32.unpack_from(blob, 12)[0]
    scale = Fraction(_F64.unpack_from(blob, 16)[0])
    if K < 1 or K > KMAX or B < 1 or B > BMAX or L < 1 or L > LMAX:
        raise ValueError(40003)
    w = (1, 2, 4)[ver - 1]
    nl = K * B
    need = HDR + nl * w + nl * L * 8
    if n < need:
        raise ValueError(40001)
    if n > need:
        raise ValueError(40005)
    lens = [int.from_bytes(blob[HDR + i * w:HDR + (i + 1) * w], "little") for i in range(nl)]
    for ln in lens:
        if ln > L:
            raise ValueError(40003)
    doff = HDR + nl * w
    rows = []
    nreal = 0
    rows_full = 0
    for r in range(nl):
        ln = lens[r]
        if ln == L:
            rows_full += 1
        raw = [_F64.unpack_from(blob, doff + (r * L + j) * 8)[0] for j in range(ln)]
        for v in raw:
            if v != v or v == math.inf or v == -math.inf:
                raise ValueError(40004)
        rows.append([Fraction(v) for v in raw])
        nreal += ln
    tot = Fraction(0)
    lo = None
    hi = None
    for row in rows:
        for v in row:
            tot += v
            if lo is None or v < lo:
                lo = v
            if hi is None or v > hi:
                hi = v
    best = None
    for k in range(K):
        part = Fraction(0)
        cnt = 0
        for i in range(B):
            for v in rows[k * B + i]:
                part += v
                cnt += 1
        if cnt:
            m = part / cnt / scale
            if best is None or m > best:
                best = m
    out = [0.0] * 8
    out[0] = float(nreal)
    out[1] = float(nl * L - nreal)
    out[2] = float(tot / nreal / scale) if nreal else 0.0
    out[3] = float(lo / scale) if lo is not None else 0.0
    out[4] = float(hi / scale) if hi is not None else 0.0
    out[5] = float(best) if best is not None else 0.0
    out[6] = float(K)
    out[7] = float(rows_full)
    return out
