# CONSTRAINT_MAP

每条约束 → 代码位置 / 测试 / 运行输出。运行输出一列请贴 `cargo test --release --offline -q`
与 `cargo run --release --offline --bin bench` 的原始行。改动检查脚本或测试即视为对应
约束未完成。

| # | 约束 | 代码位置 | 测试 | 运行输出 |
|---|---|---|---|---|
| 1 | 输出与只读参照逐项相等 | src/lib.rs `Joiner::join` | tests/spec.rs `check_corpus` | 待粘贴 `cargo test` 的 `test result: ok` 行 |
| 2 | 加速 ≥20 倍 | src/lib.rs `Joiner::join` | tests/spec.rs `check_speed` | 待粘贴 bench 的 `gate ... speedup=` 行与测试打印的 `speedup=` |
| 3 | 放大 10 倍吞吐降 ≤10% | src/lib.rs `Joiner::join` | tests/spec.rs `check_scale` | 待粘贴 bench 的 `case n=` 行 |
| 4 | 单次调用堆分配 0 | src/lib.rs `Joiner::join` 无辅助缓冲 | tests/spec.rs `check_alloc` | 待粘贴 `test result: ok` 行 |
| 5 | 额外占用 ≤4 KB | src/lib.rs 顺序扫描 | tests/spec.rs `check_alloc` | 待粘贴 `test result: ok` 行 |
| 6 | 五类畸形编号精确 | src/lib.rs `Joiner::join` | tests/spec.rs `check_errors` | 待粘贴 `test result: ok` 行 |
| 7 | 出错后实例可复用 | src/lib.rs `Joiner::clear` | tests/spec.rs `check_errors` / `check_fuzz` | 待粘贴 `test result: ok` 行 |
| 8 | 随机批零崩溃 | src/lib.rs `Joiner::join` | tests/spec.rs `check_fuzz` | 待粘贴 `test result: ok` 行 |
| 9 | 大语料对数守恒 | src/lib.rs `Joiner::join` | tests/spec.rs `check_big` | 待粘贴 `test result: ok` 行 |

## 测量命令（原样执行，输出贴回上表）

```bash
cd <题目录> && cargo test --release --offline -q -- --nocapture
cd <题目录> && cargo run --release --offline --bin bench
```
