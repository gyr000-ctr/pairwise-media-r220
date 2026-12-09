"""表达式帧流语料（种子驱动；验收侧另有未公开的切分与畸形构造）。

流 = 若干帧首尾相接；每帧 = 版本(u8) + 帧体长度(宽度由版本决定，小端) + 帧体字节。
1 号版长度字段 1 字节、2 号版 2 字节、3 号版 4 字节。帧体是 ASCII 表达式文本。
"""
import base64
import math
import random
import re
import zlib
from fractions import Fraction

MAXBODY = 65536
MAXDIG = 32
PUBLIC = ("small", "mixed", "empty", "wide", "sub", "long", "ratio", "mid", "bulk")

_SHAPES = {
    "small": (4, 3, "plain", 0),
    "mixed": (8, 6, "plain", 0),
    "empty": (5, 0, "plain", 0),
    "wide": (3, 4, "wide", 0),
    "sub": (3, 4, "sub", 0),
    "long": (1, 1, "long", MAXBODY - 200),
    "ratio": (64, 4, "plain", 512),
    "mid": (100, 4, "plain", 4096),
    "bulk": (1024, 4, "plain", 4096),
    "s0": (4, 4, "plain", 1024),
    "s1": (40, 4, "plain", 1024),
}

_BLOB = "eNq1Vm2PozYQ/s6vcPMJGkLJJtn2VktWre5Fp+ruvpxOrQhaOYlJ0IKNjMneSvfjO2MMmLyc0jekEMYez8zzeGbsrCiFVKSgau9kzbdkjvPh1z9++/T6TxKR28Vidovy6/fvQJzdOO8/voWPNBdUuaOMpyPPefz86XcYkyzYiKLMcubK9SgOJ6+SsftwtwqaT+8BhJi9SeLxJHlox77FZKVWcsWT8bfY9caryY8/JWDTcbYsJY9pxjPF3IN35xB4JFO15ORAoghelG/h/UNEMKZOmIDULlfiifHKXYvti7EgagWhxokWUiFJQTJOEEEAvrbgTNrq+OxgQRHspKhL1+tGs5Ts4jDB1e4rn0xD+M18YMhaic9GcJXxmnWDEEFAy5LxrbvzbFQw0cb9TPMnF4KvfJJnqjImK0UVg2BCLW1ZqfadVNCvwwFeUsl4JyLUHQaLVvsI1yFoIA4b1/wXch/hFLwXPw/hwDQXqtuYJg923hFojYpmFSNfaF6zN1IK6c7DMFx4x9YaULBv4ZUm5kMTLSnTY8M54xAYWZIme/9ZgMh+u1sd1k6D5eAHKYzIPLz7r5E1+zk+A62ZWZLb+ZWWZ94lE23enBqyMkr/DxRMdg2Cs9mYXmZj+m/YmFxk4/5qmmf2BlbsQqTR2UiHJXiMHNDNZ7oTGWHx97B2YIZJ8z0UsAQrWjs9R/H33Jm+0+yl321424RguGLuuk59AtVOc1Pj2FOwtmCiMVOKqu86qaQFqy51oZMuxYpSZZY+KGD37WSsv75fP+/hcNH+7gnvMR6YBB2IJ4apvpOh3iBBgStUvSdTAt0QP5dkNtyhs3Td9AnzDI7cqU9ufDL3YjQxIdNB89ReQW9pR2jmNI1XpsR0mP5mrz4K3p8k61xTm3EVpFIUj+sXxSrX8HBnAkl8MgIWVc5G3jE1z3bg2prulnj2X0HLwjvFbYz8/9CbJDmHGENITqDiaDemKyYaXg+cvrVBKWxx+vgU7lVMlg+yq2+JvLSJAVuX2qxVDsX2ZC+ik5OjrZbjrDasm+I58dGS1VKghKI5+oRrX5BWdeH28JQosfiC/tZwwFsDKvR2KcHrF5YTWWpl3UjJ5GAHRSEisDaMpjFP7fYTN+eq4dTzzd0SW4wOqxtpCO7EljzPP/IA4Hx01Coa1uyFescT0+gqkR+Yu9nX/Km9aUFGmeyiUtIXc+1DNjZ7pKNRtq5RdRqwrwpvCZt9nyd2C31LgaJB37VnP8saJv8C6Yzp3g=="
_CACHE = {}
_TOK = re.compile(rb"[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?|[ \t\r\n]+|[()+\-*/]")


def shape(case):
    if case not in _SHAPES:
        raise ValueError(case)
    return _SHAPES[case]


def _num(rnd, style):
    if style == "wide":
        return rnd.choice(("1e300", "5e299", "2.5e299", "1e-300", "3.5e-300", "7"))
    if style == "sub":
        return rnd.choice(("5e-324", "1e-323", "2.5e-320", "0.125", "3e-310"))
    r = rnd.random()
    if r < 0.35:
        return str(rnd.randint(0, 99999))
    if r < 0.7:
        return "%.4f" % rnd.uniform(-500.0, 500.0)
    return "%.3e" % rnd.uniform(1.0, 10000.0)


def _value(rnd, depth, style):
    r = rnd.random()
    if depth > 0 and r < 0.3:
        return ["("] + _expr(rnd, depth - 1, style) + [")"]
    if r < 0.42:
        return ["-", _num(rnd, style)]
    return [_num(rnd, style)]


def _expr(rnd, depth, style):
    toks = list(_value(rnd, depth, style))
    for _ in range(rnd.randint(0, 3)):
        toks.append(rnd.choice(("+", "-", "*", "/")))
        toks.extend(_value(rnd, depth, style))
    out = []
    for t in toks:
        out.append(t)
        out.append(rnd.choice((" ", "", "  ")))
    return out


def _body(rnd, depth, style, target=0):
    if not target:
        return "".join(_expr(rnd, depth, style)).encode("ascii")
    parts = []
    size = 0
    while True:
        piece = "".join(_expr(rnd, depth, style)).strip()
        if size + len(piece) + 3 > target:
            break
        parts.append(piece)
        size += len(piece) + 3
    if not parts:
        parts.append("1")
    return " + ".join(parts).encode("ascii")


def frames(case="small", seed=7):
    """返回 [(版本, 帧体), ...]。"""
    n, depth, style, target = shape(case)
    rnd = random.Random(seed)
    out = []
    for i in range(n):
        ver = (i % 3) + 1
        if case == "empty":
            body = rnd.choice((b"", b"", b"   ", b"\t"))
        else:
            body = _body(rnd, depth, style, target)
        need = 1 if len(body) < 256 else (2 if len(body) < 65536 else 3)
        if ver < need:
            ver = need
        out.append((ver, body))
    return out


def frame(ver, body):
    w = (1, 2, 4)[ver - 1]
    return bytes([ver]) + len(body).to_bytes(w, "little") + body


def blob(case="small", seed=7):
    key = (case, seed)
    got = _CACHE.get(key)
    if got is None:
        got = b"".join(frame(v, b) for v, b in frames(case, seed))
        _CACHE[key] = got
    return got


def split(data, mode="whole", seed=7, k=2, size=4096):
    n = len(data)
    if mode == "whole":
        return [data]
    if mode == "byte":
        return [data[i:i + 1] for i in range(n)] or [b""]
    if mode == "fixed":
        return [data[i:i + size] for i in range(0, n, size)] or [b""]
    if mode == "random":
        if n < 2:
            return [data]
        rnd = random.Random(seed)
        cuts = sorted(rnd.sample(range(1, n), min(k, n - 1)))
        out = []
        prev = 0
        for c in cuts:
            out.append(data[prev:c])
            prev = c
        out.append(data[prev:])
        return out
    raise ValueError(mode)


# ---------------------------------------------------------------------------
# 参照 A：只读基准程序（仓库不带可读源码，行为与耗时都以它为准）
# ---------------------------------------------------------------------------

_NS = {}
exec(compile(zlib.decompress(base64.b64decode(_BLOB)), "<ref-a>", "exec"), _NS)
base_run = _NS["solve"]


# ---------------------------------------------------------------------------
# 参照 B：精确有理数参照（算法不同：整体解析 + 有理数求和）
# ---------------------------------------------------------------------------

def exact_run(blob):
    """整体解析，用有理数精确求和，返回 8 个 float。"""
    pos = 0
    n = len(blob)
    nframes = 0
    nlit = 0
    nparen = 0
    maxdepth = 0
    empties = 0
    maxbody = 0
    total = Fraction(0)
    maxabs = None
    while pos < n:
        ver = blob[pos]
        pos += 1
        if ver < 1 or ver > 3:
            raise ValueError(40002)
        w = (1, 2, 4)[ver - 1]
        if pos + w > n:
            raise ValueError(40001)
        blen = int.from_bytes(blob[pos:pos + w], "little")
        pos += w
        if blen > MAXBODY:
            raise ValueError(40005)
        if pos + blen > n:
            raise ValueError(40001)
        body = blob[pos:pos + blen]
        pos += blen
        nframes += 1
        if blen == 0:
            empties += 1
        if blen > maxbody:
            maxbody = blen
        state = 0
        depth = 0
        seen = False
        for m in _TOK.finditer(body):
            g = m.group()
            b0 = g[0]
            if b0 in (9, 10, 13, 32):
                continue
            if 48 <= b0 <= 57:
                if state != 0:
                    raise ValueError(40004)
                state = 1
                if len(g) > MAXDIG:
                    raise ValueError(40005)
                v = float(g)
                if v != v or v == math.inf or v == -math.inf:
                    raise ValueError(40005)
                nlit += 1
                total += Fraction(v)
                if maxabs is None or abs(v) > maxabs:
                    maxabs = abs(v)
                seen = True
            elif b0 == 40:
                if state != 0:
                    raise ValueError(40004)
                depth += 1
                if depth > 64:
                    raise ValueError(40003)
                if depth > maxdepth:
                    maxdepth = depth
                nparen += 1
                seen = True
            elif b0 == 41:
                if state != 1:
                    raise ValueError(40004)
                depth -= 1
                if depth < 0:
                    raise ValueError(40003)
                seen = True
            else:
                if state == 1:
                    state = 0
                elif b0 != 43 and b0 != 45:
                    raise ValueError(40004)
                seen = True
        if depth != 0:
            raise ValueError(40003)
        if seen and state != 1:
            raise ValueError(40004)
    return [float(nframes), float(nlit), float(nparen), float(maxdepth),
            float(total), float(maxabs) if maxabs is not None else 0.0,
            float(empties), float(maxbody)]



