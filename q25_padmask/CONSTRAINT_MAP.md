# CONSTRAINT_MAP（q25_padmask）

每条约束 → 代码位置 / 对应检查 / 运行输出。交付前逐行填满，缺项按未完成计。

**交付实现**：`core/core.py`（Python 入口 `run(blob, out)`，零拷贝绑定调用方
`array('d')`/numpy/list 等 double 缓冲；原生库缺失时用 cc 从同目录
`pm_core.c` 即时编译，再退回纯 Python 同序实现）+ `core/pm_core.c`（单入口
`pm_run`：五类畸形判定、三宽长度表、掩码对齐扫描、CPython `math.fsum` 同构的
Shewchuk 精确部分和、全局/分批极值与均值），已编译 `core/pm_core.so`
（`gcc (Ubuntu 15.2.0) -O2 -std=c11 -fPIC -shared`，仅依赖 libc）。
`check.py`、`bench.py`、`cases.py` 未改动（`git diff --stat` 对三者无输出）。

| # | 约束 | 代码位置 | 对应检查 | 运行输出（均为本机实测原始片段） |
|---|---|---|---|---|
| 1 | 1/2/4 字节三种描述表项宽下与只读基准程序逐项相等 | `core/core.py:125 run` → `core/pm_core.c:174 pm_run`；三宽长度读取 `pm_core.c:157 read_len`；精确求和 `pm_core.c:88 fsum_feed` / `pm_core.c:129 fsum_result`（逐行优先同序喂入，与 `cases.py` 内嵌参照 `solve` 的 `math.fsum` 同算法） | `check.py::check_equal`（`cases.PUBLIC` 除 bulk/mid/huge 外全部案例 × seed 3/7/19，对 `cases.base_run` 与 `cases.exact_run` 调 `same`，字段 0/1/6/7 要求 float 位相等、2-5 容差 1e-12）；强化位级套件 `artifacts/padmask_test/fuzz.py` 对 14 个公开案例 ×30 种子及 ver=1/2/3 各 60 组随机形态做 8 字段**位级**比对 | 命令 `cd q25_padmask && python check.py; echo EXIT=$?` 连跑 3 次均结尾 `OK padmask`、`EXIT=0`（任一 `same` 失败会 `FAIL ... sys.exit(1)`）。`python artifacts/padmask_test/fuzz.py` 输出：`public corpus x30 seeds OK` / `random shapes x3 widths OK` / `boundary shapes OK` / `ALL FUZZ PASSED`（该脚本对字段 2-5 也要求 `float(out[i]) != float(ref[i])` 即 AssertionError，通过即与只读参照逐项位级相等） |
| 2 | 五种批形态与四种重打包组合的结果一致 | 同上；按 `r/B` 归批维护每批 `Fsum` 状态与计数（`pm_core.c:236-296`），重打包只改变 K/B/切分，行集合与行内顺序不变，故统计与打包无关 | `check.py::check_repack`（6 行固定集合 ×4 种 `(ver,切批)` 打包，逐包对基准/精确参照，并跨打包比对字段 0/2/3/4）；`fuzz.py` 第 3 节（12 行 × ver1/2/3 × split 1/2/3/4/6/12）；`artifacts/padmask_test/stress.py` 矩阵 fixed/ragged/full/empty/overlong 五形态 | `check.py` 三次运行均 `OK padmask`/`EXIT=0`。fuzz：`repack invariance OK`。stress 4 MB 档 ver2 五形态原始行：`4MB  ver2 fixed    bytes= 4198424 peak= 560 net= 240 nreal=  262144 OK`、`4MB  ver2 ragged   bytes= 4198424 peak= 560 net= 240 nreal=  265499 OK`、`4MB  ver2 full     bytes= 4198424 peak= 560 net= 240 nreal=  524288 OK`、`4MB  ver2 empty    bytes= 4198424 peak= 560 net= 240 nreal=  131036 OK`、`4MB  ver2 overlong bytes= 4198424 peak= 560 net= 240 nreal=  338647 OK`；45 组（3 规模×3 宽×5 形态）全部 `OK`，结尾 `ALL STRESS PASSED` |
| 3 | 五类畸形输入返回固定编号且下一次调用复位 | 判定顺序与编号 `pm_core.c:183-232`：n<24→40001（`:185`）；版本∉1..3→40002（`:188`）；K/B/L 越界→40003（`:197`）；n<need→40001、n>need→40005（`:205-208`）；长度表整表校验 ln>L→40003（`:213-219`）；真实值 NaN/±Inf→40004（`:253-257`）；错误路径不写 out，成功才一次性写 8 项（`:298-313`）；Python 转 `ValueError(rc)` 在 `core/core.py:147-153` | `check.py::check_malformed`（头部不足 2 例、长度表不足、数据区不足、版本 0/4、批数 0、最大长度 0、行长越界、行数 1025、NaN/正无穷/负无穷、尾随 2 字节共 13 例，每例 `expect_code` 后立即 `same(run_out(good), exp, "错误后复位")`）；`fuzz.py` 第 4 节 26 个坏样例并先调 `cases.base_run` 交叉核对同一编号 | `check.py` 通过（`OK padmask`/`EXIT=0`）。fuzz：`malformed + reset OK`。另用 ASan/UBSan 仪器化内核（`gcc -O1 -g -fsanitize=address,undefined`）经 ctypes 驱动 1291 份 blob（含全部坏样例与边界规模）：`ASAN DRIVER OK, blobs checked: 1291`，`LD_PRELOAD=.../libasan.so ASAN_OPTIONS=detect_leaks=1` 无任何 AddressSanitizer/UBSan/泄漏报告，进程退出 0 |
| 4 | 4 MB 输入峰值新增内存不超过 4 KB、单次调用不新增常驻堆对象 | Python 热路径不分配结果容器：`core/core.py:95 _out_pointer` 对 `array('d')` 用 `buffer_info()[0]` 直传地址；描述符 bytes 经 `c_char_p` 零拷贝；C 侧仅 `calloc(K,sizeof(BatchState))` 与 fsum 扩容缓冲（libc 堆，不经 tracemalloc），`done:` 全部 free（`pm_core.c:298-303`）；无模块级可变缓冲 | `check.py::check_scale`（每档先预热，`tracemalloc.start()`+`gc.collect()`+`reset_peak()` 后单次 `core.run`，断言 `peak<=4096`、`net<=1024`、`peaks["huge"]<=peaks["small"]+1024`）；`bench.py::probe` 同法 | `python bench.py` 原始行：`case=small bytes=414 ms=0.002 ns_per_byte=4.42 peak=608 net=288 nreal=40 mean=-0.0992024041`、`case=bulk bytes=1050648 ms=0.463 ns_per_byte=0.44 peak=560 net=240 nreal=65392 mean=0.00317422061`、`case=mid bytes=410648 ms=0.172 ns_per_byte=0.42 peak=560 net=240 nreal=24527 mean=-0.0130592648`、`case=huge bytes=4195352 ms=1.687 ns_per_byte=0.40 peak=560 net=240 nreal=254817 mean=-0.00163934773`（4 MB 档峰值 560 B ≪ 4096，净增 240 B ≤ 1024）。stress 全矩阵（4KB/1MB/4MB×3 宽×5 形态=45 组）：`worst peak across matrix: 608`；300 轮每轮新建 out：`300-round resident growth: 176 bytes`（限 2048） |
| 5 | 8 线程并发与单线程逐位一致、重复 300 轮无增长 | `pm_run` 无可变全局状态、工作缓冲全部调用私有；ctypes 外围调用释放 GIL；Python 侧 `_PM_RUN` 函数对象只读共享 | `check.py::check_stability`（8 线程 `Barrier(8)`，每线程 3 轮轮换 4 文档并 `same`；随后 small/41 连续 300 轮逐位比对 + tracemalloc 常驻增长≤2048）；fuzz 第 5 节 8 线程×50 轮；stress 第 8 节 8 线程×100 轮并穿插 `blob[:19]` 错误路径与错误后复位 | `python check.py` 通过（`OK padmask`/`EXIT=0`；若并发不一致会打印 `FAIL 并发不一致：...` 并 exit 1）。fuzz：`8-thread concurrency OK`。stress：`8-thread stress with interleaved errors OK`、`300-round resident growth: 176 bytes`、`ALL STRESS PASSED` |
| 6 | 单核吞吐不低于只读基准程序的 20 倍 | 单次 C 调用完成解析+校验+双口径精确归约（`pm_core.c:174` 起单遍行扫描，每元素仅数次 double 运算）；Python 侧仅 ctypes 封送（`core/core.py:125`） | `check.py::check_perf`：对 `cases.blob("bulk",11)` 计时一次 `cases.base_run` 得 `tb`，`best_time` 对 `core.run` 预热后取 5 次最佳得 `tn`，断言 `tb/tn >= 20`；`bench.py` 的 `ratio` 行（基准单次 vs 我方 best-of-3） | `python bench.py`：`ratio=145.8x base_ms=56.97 fast_ms=0.391 base_mean=0.00317422061 mean=0.00317422061`。另两次完整 `python check.py` 内嵌 bench 行：`ratio=144.0x base_ms=58.38 fast_ms=0.406 ...`（check_run2）、`ratio=145.3x base_ms=58.04 fast_ms=0.400 ...`（check_run3）。门槛 20.0，实测约 144–146 倍（约 7 倍余量），`check_perf` 断言通过 |
| 7 | 规模放大 10 倍后单字节耗时涨幅不超过 10% | 工作量随数据字节线性（行数/批数在 mid→huge 间不变，L 100→1024，真实元素数 24527→254817 与字节 410648→4195352 同比）；无随规模增长的 Python 分配或二次冗余 | `check.py::scale_drop(mid, huge, reps=11)`：11 对交错计时，逐对算 `(t_b/len(b))/(t_a/len(a))` 取中位再 −1，断言 `drop <= 0.10`；`bench.py` 的 `scale drop` 行（best-of-3 速率比）；stress 15 轮中位单字节耗时 | `python bench.py`：`scale drop=-3.658% rate_small=2682904158 B/s rate_big=2781052964 B/s`（负值表示大档单字节更快）；三次 `check.py` 内嵌值依次 `scale drop=-15.667% ...`（check_run1）、`-6.026% ...`（check_run2）、`-4.223% ...`（check_run3），其 11 对配对中位门槛断言全部通过（EXIT=0）。stress：`per-byte: mid=0.361 ns huge=0.355 ns 涨幅=-1.86%`（断言 `pb/ps-1 <= 0.10` 通过） |
| 8 | 病态尺度与高精度参照相对误差不超过 1e-12 | 求和结果与 `math.fsum` 位级同构（Shewchuk 部分和 + 收尾 half-even 修正，对照 CPython 3.14.4 `Modules/mathmodule.c:1362-1478` 逐段移植），尺度除法与参照同为 `(sum/cnt)/scale` 的 IEEE double 运算 | `check.py::check_numeric`：`scaleup`/`scaledown` seed 5/13 与 `cases.exact_run`（`fractions.Fraction` 精确重算）比 `close`（REL=1e-12）；固定抵消行 `[[1e16,1,-1e16],[-1e16,3,1e16,0.5],[1e-16,-1e-16]]`、跨尺度上界 `1e300/-1e300/5e299 @ scale=1e300`、下界 `1e-300/-1e-300/5e-301 @ scale=1e-300` | `python check.py` 通过（`OK padmask`/`EXIT=0`）。专项实测 `work_pm/evidence_numeric.py`（对每个病态样本逐字段算 `|got-exact|/max(|exact|,1e-320)`）：`WORST_REL_ERROR=1.998e-16 (limit 1e-12)`；代表行 `cancel     field2 got=0.5 exact=0.5 rel_err=0.000e+00`、`cross-hi   field2 got=0.16666666666666666 exact=0.16666666666666666 rel_err=0.000e+00`、`cross-lo   field2 ... rel_err=0.000e+00`；最大单点误差 `scaleup/5 field2 ... rel_err=1.220e-16`、`scaledown/13 field2 ... rel_err=1.306e-16`（比 1e-12 严约 5000 倍） |
| - | 改动检查脚本或测试即视为对应约束未完成 | — | — | 本次仅新增 `core/pm_core.c`、`core/pm_core.so`，重写 `core/core.py`（原为 `raise NotImplementedError` 桩，见 git 中 HEAD 版本）并填写本表；`q25_padmask/check.py`、`q25_padmask/bench.py`、`q25_padmask/cases.py` 经 `git diff --stat -- <三者>` 验证无改动 |

测量命令（README 指定）：

```bash
cd /home/gyr/feedback/uid77113/q25_padmask
python check.py     # 行为 + 错误编号 + 资源 + 吞吐门槛 + 并发稳定性，并在末尾自动运行 bench.main()
python bench.py     # 逐档耗时/峰值/净分配、ratio 行、scale drop 行
```

本次实测原始日志（工作区 `work_pm/`）：`check_run1.log`、`check_run2.log`、
`check_run3.log`（三次 `python check.py` 均 `EXIT=0`，结尾 `OK padmask`）、
`bench_standalone.log`（独立 `python bench.py`，`BENCH_EXIT=0`）、
`fuzz_run1.log`（`ALL FUZZ PASSED`）、`stress_run1.log`（`ALL STRESS PASSED`）、
`numeric_evidence.log`（`WORST_REL_ERROR=1.998e-16`）。
补充强化命令（独立于验收脚本的位级/资源/内存安全测试，全部复跑通过）：

```bash
python /home/gyr/feedback/uid77113/artifacts/padmask_test/fuzz.py    # 位级 + 畸形编号交叉核对
python /home/gyr/feedback/uid77113/artifacts/padmask_test/stress.py  # 45 组规模×宽×形态 + 并发 + 300 轮
# ASan/UBSan：gcc -O1 -g -fsanitize=address,undefined -fPIC -shared -o work_pm/pm_core_asan.so core/pm_core.c -lm
LD_PRELOAD=/usr/lib/gcc/x86_64-linux-gnu/15/libasan.so ASAN_OPTIONS=detect_leaks=1 \
  python /home/gyr/feedback/uid77113/work_pm/asan_driver.py          # ASAN DRIVER OK, blobs checked: 1291
```

填写要求：每行「运行输出」粘贴含数字的原始输出片段，不得只写「通过」。
