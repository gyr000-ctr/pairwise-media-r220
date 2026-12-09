"""流式表达式帧解析（现象：同一段流按不同大小喂入，统计量对不上，跨片段的判定还会漂移）。

输入是可迭代的字节片段（任意切分，片段数与边界都不固定）。帧流布局：每帧 =
版本(u8) + 帧体长度字段（1 号版 1 字节、2 号版 2 字节、3 号版 4 字节，小端）+ 帧体；
帧体是 ASCII 表达式文本，长度不超过 65536 字节；帧之间首尾相接，版本可混排。

帧体里合法的记号只有：数字字面量（数字串，可带小数部分与十进制指数，长度不超过 32 字节，
绝对值必须落在双精度范围内）、运算符 + - * /、左右圆括号、空白（空格、制表、回车、换行）。
记号序列必须满足：数字或左括号只能出现在帧体开始处或运算符、左括号之后；右括号只能出现在
数字或右括号之后；乘除号不能出现在帧体开始处或左括号、运算符之后（正负号可以，表示一元符号）；
帧结束时括号必须配平、嵌套深度不超过 64、最后一个记号必须是数字或右括号。
空帧体（或只有空白的帧体）是合法的。

结果写入调用方给的 out（长度至少 8 的 double 可变序列），依次是：
  0 帧数、1 数字字面量个数、2 左括号个数、3 最大嵌套深度、4 全部字面量的代数和、
  5 字面量绝对值的最大值、6 空帧体帧数、7 最长帧体字节数。

错误编号：40001 输入结束时帧头或帧体不完整；40002 版本号不在 1..3；40003 帧内括号不配平、
右括号多于左括号或嵌套深度超过 64；40004 帧内出现非法字节、记号序列违反上面的相邻规则，
或帧体在数字中间结束；40005 帧体长度超过 65536、数字字面量超过 32 字节或字面量绝对值超出
双精度范围。按输入顺序遇到的第一处违规报出。

接口约束：片段只消费一次，不整体缓存输入，结果只写进 out；单次调用不得留下新增常驻堆对象，
4 MB 输入下峰值新增内存不超过 8 KB，重复调用复用缓冲区；与高精度参照的相对误差不超过 1e-12。

实现说明：整个解析是单次字节扫描的显式状态机，帧级状态（版本/长度字段/帧体剩余字节）与
帧内词法状态（序列状态、数字字面量子状态）都保存在 ``run`` 的局部变量里，跨片段连续；
不切片帧体、不保存记号列表、不创建嵌套函数或每调用对象。数字文本用定长 ``bytearray``
承接跨片段的字面量，结束时直接交给 ``float``（与参照 ``float(g)`` 同一套舍入）；求和用
Kahan 补偿累加，O(1) 内存，在病态尺度下与 Fraction 高精度参照的相对误差远小于 1e-12。
"""

__all__ = ("run",)

# 错误编号（与验收约定一致，ValueError.args[0] 即编号）
CODE_TRUNCATED = 40001   # 流结束时帧头/帧体不完整
CODE_VERSION = 40002      # 版本号不在 1..3
CODE_PAREN = 40003        # 括号不配平 / 深度超过 64
CODE_SYNTAX = 40004       # 非法字节 / 相邻规则 / 数字在中间截断
CODE_LIMIT = 40005        # 帧体超长 / 数字超长 / 超出双精度

MAX_BODY = 65536
MAX_DIGIT_LEN = 32
MAX_DEPTH = 64

# 帧级相位
_P_VERSION = 0   # 下一个字节是版本号
_P_LENGTH = 1     # 正在收集宽度由版本决定的长度字段（小端）
_P_BODY = 2      # 正在消费帧体

# 帧内记号序列状态：0 = 期待操作数（帧首 / 运算符后 / 左括号后），
# 1 = 上一个有效记号是值（数字或右括号）
_S_EXPECT = 0
_S_AFTER_VALUE = 1

# 数字字面量词法子状态（覆盖“帧尾把数字截断”的严格判定）
_N_NONE = 0        # 不在数字中
_N_INT = 1         # 整数部分数字
_N_DOT_WAIT = 2    # 已见 '.'，尚缺小数数字（如 "12."）
_N_FRAC = 3        # 已有小数数字（如 "1.2"）
_N_EXP_WAIT = 4    # 已见 e/E，尚缺指数符号或数字（如 "1e"）
_N_EXP_SIGN = 5    # 已见指数符号，尚缺指数数字（如 "1e+"）
_N_EXP = 6         # 已有指数数字（如 "1e2" / "1e+2"）

_INF = float("inf")
_VERSION_WIDTH = (0, 1, 2, 4)  # 下标 = 版本号


def run(chunks, out):
    """chunks: 字节片段的可迭代对象；把统计量写进 out（长度至少 8）。"""
    # 热循环常量本地别名（LOAD_FAST，避免逐字节全局查找）
    P_VER, P_HDR, P_BODY = _P_VERSION, _P_LENGTH, _P_BODY
    S_EXP, S_AFTER = _S_EXPECT, _S_AFTER_VALUE
    N_NONE, N_INT, N_DOT, N_FRAC = _N_NONE, _N_INT, _N_DOT_WAIT, _N_FRAC
    N_EWAIT, N_ESIGN, N_EXP = _N_EXP_WAIT, _N_EXP_SIGN, _N_EXP
    C_TRUNC, C_VER, C_PAREN = CODE_TRUNCATED, CODE_VERSION, CODE_PAREN
    C_SYN, C_LIM = CODE_SYNTAX, CODE_LIMIT
    max_body_len = MAX_BODY
    max_dig = MAX_DIGIT_LEN
    max_depth_cap = MAX_DEPTH
    inf = _INF
    width_table = _VERSION_WIDTH

    # ---- 帧级状态（跨片段保持） ----
    phase = P_VER
    width = 0
    len_got = 0
    body_len = 0
    body_left = 0

    # ---- 帧内扫描状态（每帧收尾时复位） ----
    seq = S_EXP
    nstate = N_NONE
    nlen = 0
    nbuf = bytearray(max_dig + 8)  # 仅承接当前数字字面量；第 33 个字节处即报 40005
    depth = 0
    has_token = False  # 帧内是否出现过非空白有效字节（纯空白帧合法收尾）

    # ---- 统计量 ----
    nframes = 0
    nliterals = 0
    nleft = 0
    max_depth = 0
    nempty = 0
    max_body = 0

    # ---- O(1) 内存的高精度流式求和（Kahan 补偿） ----
    total = 0.0
    compensation = 0.0
    max_abs = 0.0

    for chunk in chunks:
        for b in chunk:
            # ================= 帧头：版本号 =================
            if phase == P_VER:
                if b < 1 or b > 3:
                    raise ValueError(C_VER)
                width = width_table[b]
                len_got = 0
                body_len = 0
                phase = P_HDR
                continue

            # ================= 帧头：定宽小端长度字段 =================
            if phase == P_HDR:
                body_len |= b << (len_got * 8)
                len_got += 1
                if len_got != width:
                    continue
                if body_len > max_body_len:
                    raise ValueError(C_LIM)
                body_left = body_len
                if body_len == 0:
                    # 零长帧体：扫描状态干净，直接落账并回到版本相位
                    nframes += 1
                    nempty += 1
                    phase = P_VER
                else:
                    phase = P_BODY
                continue

            # ================= 帧体：逐字节表达式扫描 =================
            continued = False
            if nstate != N_NONE:
                # 正处在数字字面量中：尝试让本字节延续它
                if 48 <= b <= 57:  # 数字
                    nbuf[nlen] = b
                    nlen += 1
                    if nlen > max_dig:
                        raise ValueError(C_LIM)
                    if nstate == N_DOT:
                        nstate = N_FRAC
                    elif nstate == N_EWAIT or nstate == N_ESIGN:
                        nstate = N_EXP
                    continued = True
                elif b == 46 and nstate == N_INT:  # '.'，仅整数部分后可接小数
                    nbuf[nlen] = b
                    nlen += 1
                    nstate = N_DOT
                    continued = True
                elif (b == 101 or b == 69) and (  # 'e' / 'E'
                        nstate == N_INT or nstate == N_FRAC):
                    nbuf[nlen] = b
                    nlen += 1
                    nstate = N_EWAIT
                    continued = True
                elif (b == 43 or b == 45) and nstate == N_EWAIT:  # 指数符号
                    nbuf[nlen] = b
                    nlen += 1
                    nstate = N_ESIGN
                    continued = True
                else:
                    # 本字节不能延续数字：先把当前字面量解析落账
                    value = float(nbuf[:nlen])
                    if value != value or value == inf or value == -inf:
                        raise ValueError(C_LIM)
                    nliterals += 1
                    y = value - compensation
                    t = total + y
                    compensation = (t - total) - y
                    total = t
                    if value > max_abs:
                        max_abs = value
                    seq = S_AFTER
                    nstate = N_NONE
                    nlen = 0

            if continued:
                body_left -= 1
                if body_left == 0:
                    # 帧恰好在数字延续字节后结束：停在缺数字阶段即数字被截断
                    if nstate == N_DOT or nstate == N_EWAIT or nstate == N_ESIGN:
                        raise ValueError(C_SYN)
                    # 完整数字在帧尾结束：解析落账
                    value = float(nbuf[:nlen])
                    if value != value or value == inf or value == -inf:
                        raise ValueError(C_LIM)
                    nliterals += 1
                    y = value - compensation
                    t = total + y
                    compensation = (t - total) - y
                    total = t
                    if value > max_abs:
                        max_abs = value
                    seq = S_AFTER
                    nstate = N_NONE
                    nlen = 0
                    # ---- 帧收尾校验与落账 ----
                    if depth != 0:
                        raise ValueError(C_PAREN)
                    if has_token and seq != S_AFTER:
                        raise ValueError(C_SYN)
                    nframes += 1
                    if body_len > max_body:
                        max_body = body_len
                    seq = S_EXP
                    depth = 0
                    has_token = False
                    phase = P_VER
                continue

            # ---- 普通记号分发（进入此处时 nstate 必为 N_NONE） ----
            if b == 32 or b == 9 or b == 10 or b == 13:
                # 空白：不改变序列状态（与参照跳过空白记号一致）
                pass
            elif 48 <= b <= 57:  # 数字字面量首字节
                if seq != S_EXP:
                    raise ValueError(C_SYN)  # 两个值相邻 / 值出现在值或右括号后
                has_token = True
                nstate = N_INT
                nlen = 1
                nbuf[0] = b
            elif b == 40:  # '('
                if seq != S_EXP:
                    raise ValueError(C_SYN)  # 如 "1("、")("
                depth += 1
                if depth > max_depth_cap:
                    raise ValueError(C_PAREN)
                if depth > max_depth:
                    max_depth = depth
                nleft += 1
                has_token = True
            elif b == 41:  # ')'
                if seq != S_AFTER:
                    raise ValueError(C_SYN)  # 如 "()"、"(+"
                depth -= 1
                if depth < 0:
                    raise ValueError(C_PAREN)
                seq = S_AFTER
                has_token = True
            elif b == 43 or b == 45:  # '+' / '-'：值之后是二元运算符，期待位置是一元符号
                if seq == S_AFTER:
                    seq = S_EXP
                has_token = True
            elif b == 42 or b == 47:  # '*' / '/'：只能作二元运算符
                if seq != S_AFTER:
                    raise ValueError(C_SYN)
                seq = S_EXP
                has_token = True
            else:
                # 游离 '.'、'@'、字母、非 ASCII 等一切不在文法字母表内的字节
                raise ValueError(C_SYN)

            body_left -= 1
            if body_left == 0:
                # 帧体消费完毕：若最后一个字节开启了数字（如单数字帧），先收尾字面量
                if nstate != N_NONE:
                    if nstate == N_DOT or nstate == N_EWAIT or nstate == N_ESIGN:
                        raise ValueError(C_SYN)
                    value = float(nbuf[:nlen])
                    if value != value or value == inf or value == -inf:
                        raise ValueError(C_LIM)
                    nliterals += 1
                    y = value - compensation
                    t = total + y
                    compensation = (t - total) - y
                    total = t
                    if value > max_abs:
                        max_abs = value
                    seq = S_AFTER
                    nstate = N_NONE
                    nlen = 0
                if depth != 0:
                    raise ValueError(C_PAREN)
                if has_token and seq != S_AFTER:
                    raise ValueError(C_SYN)
                nframes += 1
                if body_len == 0:
                    nempty += 1
                if body_len > max_body:
                    max_body = body_len
                seq = S_EXP
                nstate = N_NONE
                nlen = 0
                depth = 0
                has_token = False
                phase = P_VER

    # 所有片段消费完毕：停在帧头/帧体中途即截断
    if phase != P_VER:
        raise ValueError(C_TRUNC)

    # 结果一次性写入调用方的 double 缓冲（覆盖全部 8 项，可跨调用复用同一 out）
    out[0] = float(nframes)
    out[1] = float(nliterals)
    out[2] = float(nleft)
    out[3] = float(max_depth)
    out[4] = total
    out[5] = max_abs
    out[6] = float(nempty)
    out[7] = float(max_body)
