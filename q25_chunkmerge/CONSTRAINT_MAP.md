# CONSTRAINT_MAP（q25_chunkmerge）

每条约束 → 代码位置 / 对应检查 / 运行输出。交付前逐行填满，缺项按未完成计。

交付组件：`core/core.py` 的 `run(blob, out)`（`core/__init__.py` 经 `from .core import *` 导出
`run` 与 `ChunkMerger`）。热路径在 `core/_cm_native.c` 编译的 `core/_cm_native.so`
（仅栈存储、无堆分配、无全局可变状态，ctypes 调用）；`core.py` 内保留语义一致的纯 Python
流式回退 `_run_py`（memoryview 零拷贝 + `math.fsum` 全局精确求和），`.so` 缺失时还会尝试
用 `cc` 就地编译。`check.py / cases.py / bench.py` 未做任何改动（`git diff` 仅
`core/core.py`）。

| # | 约束 | 代码位置 | 对应检查 | 运行输出（原始片段） |
|---|---|---|---|---|
| 1 | 三种重叠口径（逐位 / 1e-12 / 1e-6）下去重结果与只读基准逐项相等 | `core/core.py:run` → `core/_cm_native.c:cm_merge`（重叠比对 `tol` 分支）；回退 `core/core.py:_run_py` | `check.py::check_equivalence`（PUBLIC 全量 × seed 3/7/19，含 ver1/ver2/ver3/tol） | `python check.py` 退出码 0 并打印 `OK chunkmerge`（断言失败会 `FAIL ... sys.exit(1)`）；扩展网格 `A runs 103 fails 0`、`B runs 1938 wrap-field6-vs-exact-divergences 296 fails 0`（1938 个随机分块组合对只读基准 8 项全过；296 处是 O>M-O 且 ver≥2 时 `cases.exact_run` 自身用旧块尾配对、与只读基准 `seen[-O+j]` 口径在第 6 项不同，本组件按仓库只读基准实现并与之逐项相等） |
| 2 | 无重叠与最大重叠、四种分块组合下结果一致 | `_cm_native.c` 的 `wrap=(O>step)` 普通尾配对 / 最大重叠规范映射 `q=k*step+j → g`；`core/core.py:_run_py` 同式 | `check.py::check_version`（ver1/ver2/ver3 同批样本 0..5,7 逐位相等、ver2/ver3 第 6 项不多于 ver1；noover 第 5/6 项为 0）；`check_equivalence` 覆盖 small/noover/wide/tol/ver1-3 与 K=1..1024、O=0..M-1 组合 | 单实例连续切换原始输出：`ver1: ['39','-17.7058110058','-0.453995153994','-1.85001736623','1.90502042237','9','9','4']`；`ver2: [...,'9','0','4']`；`ver3: [...,'9','0','4']`（0..5,7 三档逐位相同）；`noover fields 5,6 = 0.0 0.0 ... field0 kept = 24.0`；`ChunkMerger` 200 次交替版本复用同一缓冲 `last out[7]=4` |
| 3 | 五类畸形输入返回固定编号且下一次调用复位 | 校验顺序与编号在 `_cm_native.c:cm_merge`（40001 长度/截断 → 40002 版本 → 40005 边界 → 40001/40005 总长/尾随 → 40005 尺度 → 每块先全量有限性 40004 再重叠 40003）；Python 回退同序 | `check.py::check_malformed`（15 个构造 + 每个坏例后 `same(run_out(good), exp)` 复位） | 证据脚本逐例：`头部不足20B -> 40001 OK`、`仅24B头 -> 40001 OK`、`数据区截断8B -> 40001 OK`、`版本0 -> 40002 OK`、`版本4 -> 40002 OK`、`重叠超1版口径 -> 40003 OK`、`NaN -> 40004 OK`、`+Inf -> 40004 OK`、`-Inf -> 40004 OK`、`块数0 -> 40005 OK`、`块长0 -> 40005 OK`、`O>=M -> 40005 OK`、`尺度0 -> 40005 OK`、`尾部多8B -> 40005 OK`、`3版超1e-6 -> 40003 OK`；`every bad call followed by exact recovery of the good blob: OK`；`D code cases 19 fails 0` |
| 4 | 4 MB 输入峰值新增内存不超过 4 KB、单次调用不新增常驻堆对象 | 原生路径 C 函数仅栈数组/标量、不调用 malloc；Python 侧每次调用仅经 `array.buffer_info()` 取址与 ctypes 传参，结果直接写调用方 `array('d')`；回退路径只建 O(1) 个 memoryview/生成器，不复制数据 | `check.py::check_scale`（`tracemalloc` 峰值 `PEAK_MAX=4096`、净增 `net>1024` 失败、大小档峰值差 >1024 失败）；`check_stability` 300 轮常驻增长 ≤2048 | 最终 `python bench.py` / `check.py` 的 probe 行：`case=small bytes=216 ... peak=576 net=256`；`case=ratio bytes=131096 ... peak=560 net=240`；`case=mid bytes=409624 ... peak=560 net=240`；`case=big bytes=4096024 ... peak=560 net=240`（4 MB 峰值 560 B ≪ 4096，净增 240 B ≤ 1024，且不随输入增长）；300 轮重复检查随 `check.py` 退出 0 通过 |
| 5 | 8 线程并发与单线程逐位一致、重复 300 轮无增长 | `cm_merge` 无全局可变状态（全部状态在栈/参数），blob 只读、out 各线程自有；`run` 无模块级缓存写入 | `check.py::check_stability`（Barrier(8)，每线程 3 轮轮换 small/wide/tol/ver3，逐字段 `same`；其后 small/41 连跑 300 轮 + tracemalloc 增长 ≤2048） | `python check.py` 退出 0（含 `check_stability`，任何线程断言失败会 `FAIL 并发不一致`）；加压证据 `8 threads * 30 rounds in 0.01s, errors=0`；扩展 `F 8x25 rounds elapsed 0.01s errors=0`（6 份文档含 ratio/big） |
| 6 | 单核吞吐不低于只读基准程序的 20 倍（且 ≥2000 万样本/秒） | `_cm_native.c:cm_merge` 单遍流式扫描 + 栈上 Shewchuk/Kahan 求和；`core/core.py:run` ctypes 直调 | `check.py::check_perf`（`ratio` 档：单次 `cases.base_run` 计时 tb，`best_time` 5 次最优 tn，`ratio=tb/tn < 20` 即 FAIL）；`bench.py` 逐档 `ns_per_sample` | 最终 `python check.py`：`ratio=208.6x base_ms=9.86 fast_ms=0.047 base_sum=-228.8937 sum=-228.8937`；`python bench.py`：`ratio=214.8x base_ms=10.19 fast_ms=0.047`；专项证据 `ratio case: base_single=10.043ms our_best5=0.0469ms speedup=213.9x (gate >=20)`；吞吐 `ratio kept/s=3.44e+08`、`mid kept/s=3.57e+08`、`big kept/s=3.49e+08`（门限 2.0e7，约 17 倍余量）；4KB/1MB/4MB 合成档 `rate=2.48e+08 / 3.50e+08 / 3.49e+08 kept/s` |
| 7 | 规模放大 10 倍后单字节耗时增长不超过 10% | 算法 O(K·M) 线性、每样本常数工作；无随规模增长的分配 | `check.py::scale_drop`（s0=K2/M256 4120B → s1=K20/M256 40984B≈10x，11 次配对取中位 `(tb/len(b))/(ta/len(a))-1 > 0.10` 即 FAIL）；`bench.py` scale drop 行 | 最终 `python check.py`：`scale drop=-31.282% rate_mid=2049783124 B/s rate_big=2690998504 B/s`；`python bench.py`：`scale drop=-33.583% rate_mid=2000029981 B/s rate_big=2671699775 B/s`；专项 11 配对 `median per-byte cost ratio=0.7463 growth=-25.37% (gate <= +10%)`（负值表示固定开销被摊薄、每字节成本不升反降） |
| 8 | 病态尺度下与高精度参照相对误差不超过 1e-12 | C 侧 Shewchuk 部分和链 + Kahan 安全网；Python 回退用 `math.fsum`；输出按头里尺度做两次 IEEE 除法（`total/scale`、`total/kept/scale`，与基准同序） | `check.py::check_numeric`（scaleup=1e300 / scaledown=1e-300 / cancel 池 × seed 5,13 + small）对 `cases.exact_run`（Fraction 有理数求和）走 `same` 的 REL=1e-12 | `python check.py` 退出 0；专项严格相对误差（分母用精确值而非 `max`）`C runs 324 fails 0`（4 组抵消池 ×60 seed + 7 种尺度 ×4 形状 ×3 seed）；公开 35 组对 Fraction 参照 `worst strict rel-err vs Fraction exact = 2.075e-16`（门限 1e-12，约 5 个数量级余量）；cancel/3 等 1e16 抵消例输出与基准逐位相同（`cancel 3 p4/p5/native sum -7.0 base -7.0 exact -7.0`） |
| - | 改动检查脚本或测试即视为对应约束未完成 | — | — | 交付前后 `git diff -- q25_chunkmerge/check.py q25_chunkmerge/cases.py q25_chunkmerge/bench.py` 为空；仅新增 `core/_cm_native.c`、`core/_cm_native.so` 并改写 `core/core.py`、填写本文件 |

测量命令：`python check.py`（行为 + 指标，末尾自动跑 `bench.main()`）、`python bench.py`（逐档指标）。
本轮两次正式测量（`python check.py` 与 `python bench.py`，解释器 `/home/gyr/.local/bin/python -> /usr/bin/python3.14`，
gcc 15.2.0 编译 `-O2 -shared -fPIC`）均退出码 0。

## 附：最终原始输出

### `python check.py`（EXIT=0）

```
case=small bytes=216 kept=20 ms=0.001 ns_per_sample=35.0 peak=576 net=256 sum=3.46504928
case=ratio bytes=131096 kept=16132 ms=0.047 ns_per_sample=2.9 peak=560 net=240 sum=-228.8937
case=mid bytes=409624 kept=51008 ms=0.143 ns_per_sample=2.8 peak=560 net=240 sum=-295.32713
case=big bytes=4096024 kept=510008 ms=1.515 ns_per_sample=3.0 peak=560 net=240 sum=-316.597159
ratio=208.6x base_ms=9.86 fast_ms=0.047 base_sum=-228.8937 sum=-228.8937
scale drop=-31.282% rate_mid=2049783124 B/s rate_big=2690998504 B/s
done
OK chunkmerge
```

### `python bench.py`（EXIT=0）

```
case=small bytes=216 kept=20 ms=0.001 ns_per_sample=55.0 peak=576 net=256 sum=3.46504928
case=ratio bytes=131096 kept=16132 ms=0.047 ns_per_sample=2.9 peak=560 net=240 sum=-228.8937
case=mid bytes=409624 kept=51008 ms=0.143 ns_per_sample=2.8 peak=560 net=240 sum=-295.32713
case=big bytes=4096024 kept=510008 ms=1.489 ns_per_sample=2.9 peak=560 net=240 sum=-316.597159
ratio=214.8x base_ms=10.19 fast_ms=0.047 base_sum=-228.8937 sum=-228.8937
scale drop=-33.583% rate_mid=2000029981 B/s rate_big=2671699775 B/s
done
```

### 仓库外扩展验证脚本（`/tmp/cm_scripts/verify3.py`，不触碰仓库检查脚本）

```
native: True
== A public ==
  A runs 103 fails 0
== B shape matrix ==
  B runs 1938 wrap-field6-vs-exact-divergences 296 fails 0
== C strict numeric ==
  C runs 324 fails 0
== D malformed ==
  D code cases 19 fails 0
== E py fallback ==
  E py runs 180 native restored: True fails 0
== F concurrency ==
  F 8x25 rounds elapsed 0.01s errors=0
VERIFY3 TOTAL FAILS = 0
```

矩阵覆盖：版本 1/2/3 × K∈{1,2,3,4,7,16,33}×M∈{1..256} 的 O∈{0,1,M-1,M/2,M/2±1} 边界
（321 个形状）外加 (2,2048,5)、(3,2048,2047) 最大重叠、(20,256,255)、(250,2048,8)
（即公开 big 4 MB 档）、(4,4096,4095)、(1024,8,7)、(1024,256,128)，每形状 2 个种子；
另含 19 个畸形构造与纯 Python 回退路径 180 次对照。
