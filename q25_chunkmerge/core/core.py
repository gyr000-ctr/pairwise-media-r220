"""带重叠的分块序列合并（现象：分块汇总与整体一次算对不上，块越多、重叠越多差得越大）。

输入是一份"分块流"字节串，布局：
  24 字节头 = 版本(u8)、保留(3 字节)、块数(u32)、块长(u32)、重叠数(u32)、尺度(f64)，小端；
  随后是 块数×块长 个 f64（小端，按块顺序）。相邻块共享重叠区：第 k 块（k≥1）的前 O 个
  与去重序列尾部的 O 个规范副本是同一批样本（O ≤ M-O 时即第 k-1 块的后 O 个；O > M-O 的
  最大重叠边界上会沿保留段链回更早块中的先出现副本）。去重后的序列 = 第 0 块全部样本 +
  后续各块去掉前 O 个之后的部分（同一批样本以先出现的那一份为准）。
版本决定重叠区的比对口径：1 号版要求逐位相同，2 号版允许 1e-12 相对差，3 号版允许 1e-6
相对差；超出各自口径即算不一致。

结果写入调用方给的 out（长度至少 8 的 double 可变序列，公开检查使用 array('d', 8)），
依次是：
  0 去重后样本数、1 去重后总和、2 去重后均值、3 最小值、4 最大值、5 重叠样本总数、
  6 重叠区里逐位相同的样本数、7 块数；1..4 四项以头里的尺度为单位（先除以尺度）。
重叠数为 0 时第 6 项为 0。每次调用都会完整覆写 8 个槽位，因此同一个缓冲/同一个合并
实例可以在 1、2、3 三档版本的 blob 之间连续切换，每次调用即各自复位。

错误编号（ValueError.args[0]）：40001 头部不足 24 字节或数据区字节数少于 块数×块长×8；
40002 版本号不在 1..3；40003 某块的重叠区与先出现的那一份超出本版本的比对口径；
40004 样本为 NaN 或无穷；40005 块数不在 1..1024、块长不在 1..4096、重叠数不小于块长、
尺度为 0/NaN/无穷，或数据区之后有多余字节。校验顺序与仓库内只读基准完全一致，出错后
组件无任何残留状态，下一次调用（含先抛错后的调用）照常工作。

实现：热路径在同目录 ``_cm_native.c`` 编译出的 ``_cm_native.so`` 中（仅用栈存储、
无堆分配、无全局可变状态，经 ctypes 直接调用）；若原生库不可用（无编译器/加载失败/
传入的 out 不是数组缓冲），自动退回本文件内的纯 Python 流式实现（memoryview 零拷贝
视图 + math.fsum 全局精确求和），两条路径语义一致。
"""

import array as _array
import ctypes as _ctypes
import itertools as _itertools
import math as _math
import os as _os
import re as _re
import struct as _struct
import subprocess as _subprocess

_HERE = _os.path.dirname(_os.path.abspath(__file__))
_NATIVE_SO = _os.path.join(_HERE, "_cm_native.so")
_NATIVE_C = _os.path.join(_HERE, "_cm_native.c")

__all__ = ("run", "ChunkMerger")

_HDR = 24
_KMAX = 1024
_MMAX = 4096
_INF = _math.inf
_NONFINITE_RX = _re.compile(rb"[\xf0-\xff][\x7f\xff]")


def _load_native():
    """加载随包原生热路径；.so 缺失时尝试用 cc 就地编译一次，失败则返回 None。"""
    lib = None
    try:
        lib = _ctypes.CDLL(_NATIVE_SO)
    except OSError:
        try:
            cc = _os.environ.get("CC", "cc")
            _subprocess.run(
                [cc, "-O2", "-shared", "-fPIC", _NATIVE_C, "-o", _NATIVE_SO, "-lm"],
                check=True, capture_output=True, timeout=120,
            )
            lib = _ctypes.CDLL(_NATIVE_SO)
        except Exception:
            return None
    try:
        lib.cm_merge.argtypes = [_ctypes.c_char_p, _ctypes.c_size_t, _ctypes.c_void_p]
        lib.cm_merge.restype = _ctypes.c_int
    except Exception:
        return None
    return lib


_NATIVE = _load_native()


def _out_address(out):
    """返回调用方 double 缓冲的原生地址；仅支持带 buffer_info 的 array.array。"""
    buffer_info = getattr(out, "buffer_info", None)
    if callable(buffer_info):
        try:
            return buffer_info()[0]
        except Exception:
            return None
    if isinstance(out, _ctypes.Array):
        return _ctypes.addressof(out)
    return None


# ---------------------------------------------------------------------------
# 纯 Python 回退路径（语义与原生路径、只读基准一致；零拷贝视图，O(1) 额外内存）
# ---------------------------------------------------------------------------

def _kept_slices(dv, K, M, O):
    yield dv[0:M]
    for k in range(1, K):
        yield dv[k * M + O:(k + 1) * M]


def _run_py(blob, out):
    n = len(blob)
    if n < _HDR:
        raise ValueError(40001)
    ver = blob[0]
    if ver < 1 or ver > 3:
        raise ValueError(40002)
    K = int.from_bytes(blob[4:8], "little")
    M = int.from_bytes(blob[8:12], "little")
    O = int.from_bytes(blob[12:16], "little")
    scale = _struct.unpack_from("<d", blob, 16)[0]
    if K < 1 or K > _KMAX or M < 1 or M > _MMAX or O >= M or O > _MMAX:
        raise ValueError(40005)
    need = _HDR + K * M * 8
    if n < need:
        raise ValueError(40001)
    if n > need:
        raise ValueError(40005)
    if scale != scale or scale == _INF or scale == -_INF or scale == 0.0:
        raise ValueError(40005)

    # 最早的网格对齐非有限 double（指数位全 1 的字节签名），按存储顺序定位。
    first_bad = -1
    for m in _NONFINITE_RX.finditer(blob):
        p = m.start()
        if (p - _HDR - 6) & 7 == 0:
            first_bad = (p - _HDR - 6) // 8
            break

    dv = memoryview(blob)[_HDR:need].cast("d")
    tol = 0.0 if ver == 1 else (1e-12 if ver == 2 else 1e-6)
    step = M - O
    wrap = O > step

    # 对去重序列做一次全局精确求和（与参照的 math.fsum(seen) 同序列、同结果）。
    total = _math.fsum(_itertools.chain.from_iterable(_kept_slices(dv, K, M, O)))

    lo = _INF
    hi = -_INF
    same_pairs = 0

    for k in range(K):
        bs = k * M
        be = bs + M
        if first_bad >= bs and first_bad < be:
            raise ValueError(40004)
        if k == 0:
            sl = dv[0:M]
            bl = min(sl)
            bh = max(sl)
        else:
            if not wrap:
                abase = (k - 1) * M + M - O
                for j in range(O):
                    v = dv[bs + j]
                    a = dv[abase + j]
                    if a == v:
                        same_pairs += 1
                    else:
                        d = abs(v - a) / max(abs(a), abs(v), 1e-320)
                        if d > tol:
                            raise ValueError(40003)
            else:
                for j in range(O):
                    v = dv[bs + j]
                    q = k * step + j
                    if q < M:
                        g = q
                    else:
                        b = (q - M) // step + 1
                        pl = O + q - M - (b - 1) * step
                        g = b * M + pl
                    a = dv[g]
                    if a == v:
                        same_pairs += 1
                    else:
                        d = abs(v - a) / max(abs(a), abs(v), 1e-320)
                        if d > tol:
                            raise ValueError(40003)
            sl = dv[bs + O:be]
            bl = min(sl)
            bh = max(sl)
        if bl < lo:
            lo = bl
        if bh > hi:
            hi = bh

    kept = K * M - (K - 1) * O
    out[0] = float(kept)
    out[1] = total / scale
    out[2] = total / kept / scale
    out[3] = lo / scale
    out[4] = hi / scale
    out[5] = float((K - 1) * O)
    out[6] = float(same_pairs)
    out[7] = float(K)


def run(blob, out):
    """按头部口径合并分块流，把 8 项结果写入调用方提供的 double 缓冲 ``out``。

    成功时返回 None；畸形输入抛 ``ValueError(固定五位错误编号)``，且不留下任何
    跨调用状态。``out`` 会被完整覆写，可跨调用复用。
    """
    if _NATIVE is not None and type(blob) is bytes:
        addr = _out_address(out)
        if addr is not None:
            try:
                rc = _NATIVE.cm_merge(blob, len(blob), addr)
            except Exception:
                return _run_py(blob, out)
            if rc != 0:
                raise ValueError(rc)
            return
    return _run_py(blob, out)


class ChunkMerger:
    """可复用的合并实例：内部持有 8 个 double 的结果缓冲。

    版本口径由每份 blob 头部的版本字节决定，因此同一实例可在 1/2/3 号版本的
    输入间连续切换；每次 :meth:`run` 都完整复位并覆写全部结果项。
    """

    def __init__(self):
        self._out = _array.array("d", [0.0]) * 8

    def run(self, blob):
        """合并一份 blob，返回内部 double 缓冲（下一次调用会覆写它）。"""
        run(blob, self._out)
        return self._out

    merge = run

    @property
    def out(self):
        return self._out
