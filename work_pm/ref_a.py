import math
import struct

_U32 = struct.Struct("<I")
_F64 = struct.Struct("<d")
HDR = 24
INF = float("inf")


def _len_at(blob, off, w):
    if w == 1:
        return blob[off]
    if w == 2:
        return blob[off] | (blob[off + 1] << 8)
    return _U32.unpack_from(blob, off)[0]


def _finite(v):
    return v == v and v != INF and v != -INF


def solve(blob):
    n = len(blob)
    if n < HDR:
        raise ValueError(40001)
    ver = blob[0]
    if ver < 1 or ver > 3:
        raise ValueError(40002)
    K = _U32.unpack_from(blob, 4)[0]
    B = _U32.unpack_from(blob, 8)[0]
    L = _U32.unpack_from(blob, 12)[0]
    scale = _F64.unpack_from(blob, 16)[0]
    if K < 1 or K > 1024 or B < 1 or B > 1024 or L < 1 or L > 4096:
        raise ValueError(40003)
    w = (1, 2, 4)[ver - 1]
    nl = K * B
    need = HDR + nl * w + nl * L * 8
    if n < need:
        raise ValueError(40001)
    if n > need:
        raise ValueError(40005)
    lens = []
    for i in range(nl):
        lens.append(_len_at(blob, HDR + i * w, w))
    for ln in lens:
        if ln > L:
            raise ValueError(40003)
    doff = HDR + nl * w
    rows_full = 0
    for r in range(nl):
        if lens[r] == L:
            rows_full += 1
    acc = [0.0] * 8
    history = []
    for k in range(K):
        for i in range(B):
            r = k * B + i
            for j in range(lens[r]):
                v = _F64.unpack_from(blob, doff + (r * L + j) * 8)[0]
                if not _finite(v):
                    raise ValueError(40004)
                history.append(v)
        total = math.fsum(history)
        nreal = len(history)
        for v in history:
            if not _finite(v):
                raise ValueError(40004)
        acc[0] = float(nreal)
        acc[1] = float(nl * L - nreal)
        acc[2] = total / nreal / scale if nreal else 0.0
        lo = INF
        hi = -INF
        for v in history:
            if v < lo:
                lo = v
            if v > hi:
                hi = v
        acc[3] = lo / scale if nreal else 0.0
        acc[4] = hi / scale if nreal else 0.0
        best = -INF
        for kk in range(k + 1):
            part = []
            for i in range(B):
                r2 = kk * B + i
                for j in range(lens[r2]):
                    part.append(_F64.unpack_from(blob, doff + (r2 * L + j) * 8)[0])
            if part:
                m = math.fsum(part) / len(part) / scale
                if m > best:
                    best = m
        acc[5] = best if best > -INF else 0.0
        acc[6] = float(K)
        acc[7] = float(rows_full)
    return acc
