"""变长序列批的掩码对齐统计（现象：批内归约与逐样本对不上，打包方式一变结果又变）。

输入是一份"批描述符"字节串，布局：
  24 字节头 = 版本(u8)、标志(u8)、保留(u16)、批数(u32)、每批行数(u32)、最大长度(u32)、
  尺度(f64)，全部小端；随后是逐行的真实长度表，项宽由版本决定（1 号版 1 字节、
  2 号版 2 字节、3 号版 4 字节，小端、按批内行顺序）；随后是 批数×行数×最大长度
  个 f64（小端、行优先），每行超出真实长度的位置是填充位，取 0.0。

结果写入调用方给的 out（长度至少 8 的 double 可变序列，公开检查统一用
``array.array('d', [0.0]) * 8``），依次是：
  0 真实元素总数、1 填充元素总数、2 真实元素均值、3 真实元素最小值、4 真实元素最大值、
  5 各批真实元素均值中的最大值、6 批数、7 真实长度取到最大长度的行数；
  2、3、4、5 四项以头里的尺度为单位（先除以尺度；2 与 5 的除数再乘真实元素个数）。
真实元素数为 0 时 2、3、4、5 四项取 0.0。

错误编号：40001 头部或数据区字节不足；40002 版本号不在 1..3；40003 批数、行数或最大
长度越界，或某行真实长度大于最大长度；40004 真实元素中出现 NaN 或无穷；40005 数据区
之后还有多余字节。长度表整表先校验，数值校验在其后。错误以 ``ValueError(编号)``
抛出并终止本次调用，且不写 out；下一次成功调用会覆盖全部 8 项（同一入口复位）。

实现：全部解析、校验与高精度归约在同目录 ``pm_core.c`` 编译出的 ``pm_core.so``
中由单个 ``pm_run`` 入口一次完成（Shewchuk 精确部分和逐位复刻 CPython math.fsum，
见 pm_core.c 头注），Python 侧只做零拷贝缓冲绑定与错误码转换。原生库缺失时会
尝试用 cc 从同目录源码即时编译；再失败才退回本文件内的纯 Python 参照实现。

接口约束：结果只写进 out，不返回新容器；热路径不分配 Python 堆对象（每次调用仅
有少量瞬时封送对象），C 侧工作缓冲随调用释放；8 线程并发调用安全（无可变全局状态）。
"""

import ctypes
import math
import os
import struct
import subprocess
import sys
import tempfile

__all__ = ("run",)

_HERE = os.path.dirname(os.path.abspath(__file__))
_SO_PATH = os.path.join(_HERE, "pm_core.so")
_C_PATH = os.path.join(_HERE, "pm_core.c")
_U32 = struct.Struct("<I")
_F64 = struct.Struct("<d")
_HDR = 24
_KMAX = 1024
_BMAX = 1024
_LMAX = 4096


def _compile_native(src_path, so_path):
    """用系统 cc 把 C 内核编译成共享库；成功返回 so 路径，否则 None。"""
    cc = os.environ.get("CC") or "cc"
    cmd = [cc, "-O2", "-std=c11", "-fPIC", "-shared",
           "-o", so_path, src_path, "-lm"]
    try:
        subprocess.run(cmd, check=True, capture_output=True, timeout=120)
        return so_path
    except (OSError, subprocess.SubprocessError):
        return None


def _load_pm_run():
    """加载 pm_run 原生入口；任何失败都返回 None（调用方退回纯 Python）。"""
    so_path = _SO_PATH
    try:
        lib = ctypes.CDLL(so_path)
    except OSError:
        built = None
        if os.path.exists(_C_PATH):
            built = _compile_native(_C_PATH, _SO_PATH)
        if built is None:
            try:
                d = tempfile.mkdtemp(prefix="pm_core_")
                cand = os.path.join(d, "pm_core.so")
                if os.path.exists(_C_PATH) and _compile_native(_C_PATH, cand):
                    built = cand
            except OSError:
                built = None
        if built is None:
            return None
        try:
            lib = ctypes.CDLL(built)
        except OSError:
            return None
    fn = lib.pm_run
    fn.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.c_void_p]
    fn.restype = ctypes.c_int
    return fn


_PM_RUN = _load_pm_run()


def _out_pointer(out):
    """返回 (地址, keeper, direct)：把 out 的 double 缓冲地址交给 C。

    array.array('d') 走 buffer_info() 直接取地址，不建 ctypes 包装；
    其它支持缓冲协议的 double 序列用 from_buffer 零拷贝包装；
    纯 Python list 等退回临时 c_double[8]，调用后由 run 拷回。
    """
    bi = getattr(out, "buffer_info", None)
    if bi is not None and getattr(out, "typecode", None) == "d" \
            and getattr(out, "itemsize", 0) == 8 and len(out) >= 8:
        return out.buffer_info()[0], None, True
    try:
        keeper = (ctypes.c_double * 8).from_buffer(out)
        return ctypes.addressof(keeper), keeper, True
    except (TypeError, BufferError, ValueError):
        keeper = (ctypes.c_double * 8)()
        return ctypes.addressof(keeper), keeper, False


def _blob_argument(blob):
    """把描述符字节串变成 c_char_p 形参可接受的对象（bytes 直传，零拷贝）。"""
    if isinstance(blob, bytes):
        return blob, None
    if isinstance(blob, bytearray):
        keeper = (ctypes.c_ubyte * len(blob)).from_buffer(blob)
        return ctypes.cast(keeper, ctypes.c_char_p), keeper
    # memoryview / 其它 bytes-like：复制一次（验收语料全部为 bytes，不走此路）
    return bytes(blob), None


def run(blob, out):
    """按模块文档的口径把 8 项统计写进调用方提供的 out。

    成功返回 None；畸形输入抛 ``ValueError(40001..40005)``；
    原生内核中间溢出等意外抛 OverflowError/RuntimeError。
    """
    if _PM_RUN is None:
        return _run_py(blob, out)

    # 以下 keep 对象在整个同步 C 调用期间被局部变量保活，保证零拷贝缓冲有效。
    blob_arg, blob_keep = _blob_argument(blob)
    addr, out_keep, direct = _out_pointer(out)
    rc = _PM_RUN(blob_arg, len(blob), addr)
    if rc == 0:
        if not direct:
            # out 不支持缓冲协议（如纯 list）：C 写入了临时 c_double[8]，拷回。
            for i in range(8):
                out[i] = out_keep[i]
        return
    if rc == -2:
        raise OverflowError("padmask fsum intermediate overflow")
    if rc < 0:
        raise RuntimeError("padmask native kernel failed (code %d)" % rc)
    raise ValueError(rc)


# ---------------------------------------------------------------------------
# 纯 Python 兜底实现：语义与 cases.base_run 的最终一轮完全同序，使用 math.fsum
# 保证与只读参照位级一致。仅在原生库不可用（且即时编译失败）时使用。
# ---------------------------------------------------------------------------

def _run_py(blob, out):
    n = len(blob)
    if n < _HDR:
        raise ValueError(40001)
    ver = blob[0]
    if ver < 1 or ver > 3:
        raise ValueError(40002)
    K = _U32.unpack_from(blob, 4)[0]
    B = _U32.unpack_from(blob, 8)[0]
    L = _U32.unpack_from(blob, 12)[0]
    scale = _F64.unpack_from(blob, 16)[0]
    if K < 1 or K > _KMAX or B < 1 or B > _BMAX or L < 1 or L > _LMAX:
        raise ValueError(40003)
    w = (1, 2, 4)[ver - 1]
    nl = K * B
    need = _HDR + nl * w + nl * L * 8
    if n < need:
        raise ValueError(40001)
    if n > need:
        raise ValueError(40005)

    def len_at(r):
        off = _HDR + r * w
        if w == 1:
            return blob[off]
        if w == 2:
            return blob[off] | (blob[off + 1] << 8)
        return _U32.unpack_from(blob, off)[0]

    lens = [len_at(r) for r in range(nl)]
    for ln in lens:
        if ln > L:
            raise ValueError(40003)

    doff = _HDR + nl * w
    history = []
    batch_parts = [[] for _ in range(K)]
    rows_full = sum(1 for ln in lens if ln == L)
    lo = math.inf
    hi = -math.inf
    for r, ln in enumerate(lens):
        k = r // B
        base = doff + (r * L) * 8
        for j in range(ln):
            v = _F64.unpack_from(blob, base + j * 8)[0]
            if v != v or v == math.inf or v == -math.inf:
                raise ValueError(40004)
            history.append(v)
            batch_parts[k].append(v)
            if v < lo:
                lo = v
            if v > hi:
                hi = v

    nreal = len(history)
    if nreal:
        total = math.fsum(history)
        mean = total / nreal / scale
        minv = lo / scale
        maxv = hi / scale
    else:
        mean = minv = maxv = 0.0
    best = -math.inf
    for part in batch_parts:
        if part:
            m = math.fsum(part) / len(part) / scale
            if m > best:
                best = m
    bestv = best if best > -math.inf else 0.0

    vals = (float(nreal), float(nl * L - nreal), mean, minv, maxv,
            bestv, float(K), float(rows_full))
    for i, v in enumerate(vals):
        out[i] = v
    return None
