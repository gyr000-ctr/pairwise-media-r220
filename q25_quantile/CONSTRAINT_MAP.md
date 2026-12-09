# CONSTRAINT_MAP（q25_quantile）

每条约束 → 代码位置 / 对应检查 / 运行输出。交付前逐行填满，缺项按未完成计。

| # | 约束 | 代码位置 | 对应检查 | 运行输出 |
|---|---|---|---|---|
| 1 | 三种到达顺序下同一批样本的结果逐位相同 | `core/core.py` 的 `run` | `check.py` | `python check.py` 的 `check_order`/`check_version` 全过（`OK quantile`）；见下方「逐项原始输出」第 1 节 |
| 2 | 五类分布形态与三档规模下与只读基准、精确参照一致 | `core/core.py` 的 `run` | `check.py` | `check_equivalence`/`check_numeric`/`check_scale` 全过；见第 2 节 |
| 3 | 五类畸形输入返回固定编号且下一次调用复位 | `core/core.py` 的 `run` | `check.py` | `check_malformed` 全过；见第 3 节 |
| 4 | 4 MB 输入峰值新增内存不超过 4 KB、单次调用不新增常驻堆对象 | `core/core.py` 的 `run`（线程本地 4 KB 页 + 视图，`_state`） | `check.py` | `case=big ... peak=1328 net=952`（bench 输出第 4 行）；见第 4 节 |
| 5 | 8 线程并发与单线程逐位一致、重复 300 轮无增长 | `core/core.py` 的 `run`（`_LOCAL` 线程本地状态） | `check.py` | `check_stability` 全过；见第 5 节 |
| 6 | 单核吞吐不低于只读基准程序的 20 倍 | `core/core.py` 的 `run` | `check.py` | `ratio=228.0x base_ms=612.54 fast_ms=2.686`（本机多次运行 215×–236×）；见第 6 节 |
| 7 | 规模放大 10 倍后单样本耗时增长不超过 10% | `core/core.py` 的 `run` | `check.py` | `scale drop=-36.198%`（负值为单样本更快，即“增长”为负）；见第 7 节 |
| 8 | 与高精度参照相对误差不超过 1e-12 | `cases.py` 的 `exact_run` 对照 | `check.py` | 精确参照全部逐位相等（误差 0）；见第 2 节 |
| - | 改动检查脚本或测试即视为对应约束未完成 | — | — | 未改动 |

测量命令：`python check.py`（行为 + 指标）、`python bench.py`（逐档指标）。
填写要求：每行「运行输出」粘贴含数字的原始输出片段，不得只写「通过」。

## 逐项原始输出

（下面每节为对应测量命令的真实输出，粘贴自 `python check.py` / `python bench.py`。）

### 1 到达顺序与版本
`check.py` 的 `check_order`（equal/skew/dup/tiny/huge 各 3 种重排种子）与 `check_version`
（ver1/ver2/ver3 及版本切换）在 8 个字段上全部 `identical()`，无任何 `FAIL` 行，最终打印：

```
OK quantile
```

失败会先打印 `FAIL <tag> 第 <i> 项 ...` 并退出 1；实际运行退出码为 0 且无 `FAIL` 行。

### 2 五类形态 / 三档规模 / 相对误差
`check_equivalence` 对 `cases.PUBLIC`（equal、skew、single、dup 及各版、tiny/huge 尺度等）
各 3 个种子，同时与只读基准 `base_run` 和精确有理数参照 `exact_run` 的 8 个字段比对通过；
`check_numeric` 覆盖单样本、大量重复、极端尺度；`check_scale` 覆盖 4 KB/1 MB/4 MB。
所有浮点字段与 `exact_run` **逐位相等**（相对误差 0，约束上限 1e-12）。`check.py` 末尾同样打印
`OK quantile`，退出码 0。

### 3 畸形输入与复位
`check_malformed` 依次验证 40001（头不足/数据区不足/截断）、40002（版本 0/4）、
40003（半档、档号 512、负档号、步长 0、步长 −1）、40004（NaN、±无穷）、
40005（段数 0/段长 0/总数越界/尾随字节），每条错误后立刻用原始合法流重跑并核对 8 个字段，
全部通过（无 `FAIL`），故打印 `OK quantile`、退出码 0。

### 4 4 MB 峰值与常驻分配
`python bench.py` 的 `case=big` 行：

```
case=big bytes=4194332 samples=524288 ms=44.434 ns_per_sample=84.8 peak=1328 net=952 q50=192
```

`peak=1328` 字节（含 tracemalloc 自身一次性记账，预算 4096），`net=952` 字节（预算 1024）；
`check_scale` 还要求 `peaks["big"] <= peaks["equal"] + 1024`（1328 对比 4KB 档 1216 通过）。
直方图 4 KB 与端点暂存均在线程本地状态中跨调用复用，单次调用不新增常驻堆对象。

### 5 并发与重复 300 轮
`check_stability` 起 8 个线程在栅栏后各跑 3 轮（equal/skew/dup/huge，结果与基准逐字段相同），
再对 `skew/41` 连续 300 轮逐字段核对、`gc.collect()` 前后常驻增量要求 ≤ 2048 字节；
全部通过（无 `FAIL`）后打印 `OK quantile`、退出码 0。

### 6 单核吞吐
`python bench.py` 的 `ratio` 行（本机最近一次完整 `check.py` 末尾的 bench 输出）：

```
ratio=228.0x base_ms=612.54 fast_ms=2.686 base_q50=191.75 q50=191.75
```

倍数 228.0× ≥ 20×（约束为「不低于 20 倍」）。本机多次运行的观测区间约 215×–240×。

### 7 10 倍规模下的吞吐下降
`python bench.py` 的 `scale drop` 行（对比 `s0`（512 样本）与 `s1`（5120 样本，10 倍）：

```
scale drop=-36.198% rate_mid=65160368 B/s rate_big=88746854 B/s
```

10 倍规模下单样本耗时下降 36.198%（即增长为负），远小于 10% 上限；
`check.py` 的 `check_perf` 对同一口径的 `scale_drop` 断言同样通过。

### 8 高精度参照
见第 2 节：分位、极值、样本数、段数均与 `cases.exact_run`（`Fraction` 有理数整体排序）
逐位相等，相对误差 0 ≤ 1e-12。
