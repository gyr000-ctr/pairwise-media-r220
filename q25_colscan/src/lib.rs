//! 列式变长整数块的列扫描高频调用段：现状实现与待提速入口。
//!
//! 块布局：20 字节头（版本 u8、标志 u8、保留 u16、行数 u32、列数 u32、尺度 f64，小端），
//! 随后是 行数×列数 个 LEB128 变长整数。1 号版按列优先、zigzag 编码；2 号版按行优先、
//! zigzag 编码；3 号版按列优先、无符号编码（取值不超过 i64::MAX）。

use std::alloc::{GlobalAlloc, Layout, System};
use std::cell::Cell;

// ---- 堆分配观测：记录本线程的新增峰值与分配次数 ----

thread_local! {
    static LIVE: Cell<isize> = const { Cell::new(0) };
    static PEAK: Cell<isize> = const { Cell::new(0) };
    static ALLOCS: Cell<u64> = const { Cell::new(0) };
}

pub struct Tracker;

unsafe impl GlobalAlloc for Tracker {
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        let p = System.alloc(layout);
        if !p.is_null() {
            count();
            bump(layout.size() as isize);
        }
        p
    }

    unsafe fn dealloc(&self, ptr: *mut u8, layout: Layout) {
        System.dealloc(ptr, layout);
        shrink(layout.size() as isize);
    }

    unsafe fn realloc(&self, ptr: *mut u8, layout: Layout, new_size: usize) -> *mut u8 {
        let p = System.realloc(ptr, layout, new_size);
        if !p.is_null() {
            count();
            bump(new_size as isize - layout.size() as isize);
        }
        p
    }
}

fn count() {
    let _ = ALLOCS.try_with(|c| c.set(c.get() + 1));
}

fn bump(d: isize) {
    let _ = LIVE.try_with(|live| {
        let n = live.get() + d;
        live.set(n);
        let _ = PEAK.try_with(|peak| {
            if n > peak.get() {
                peak.set(n);
            }
        });
    });
}

fn shrink(d: isize) {
    let _ = LIVE.try_with(|live| live.set(live.get() - d));
}

#[global_allocator]
static GLOBAL: Tracker = Tracker;

/// 一次调用的分配记账。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Mem {
    pub peak: usize,
    pub allocs: u64,
}

/// 在闭包执行期间记录本线程的新增分配峰值与分配次数。
pub fn measure<R>(f: impl FnOnce() -> R) -> (R, Mem) {
    let base = LIVE.with(|c| c.get());
    PEAK.with(|p| p.set(base));
    ALLOCS.with(|c| c.set(0));
    let r = f();
    let peak = PEAK.with(|p| p.get());
    let allocs = ALLOCS.with(|c| c.get());
    (r, Mem { peak: (peak - base).max(0) as usize, allocs })
}

// ---- 错误码 ----

#[repr(u32)]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Code {
    /// 某个变长整数超过 10 字节。
    VarintTooLong = 40001,
    /// 头部不足 20 字节，或解码某个数时字节不够。
    Truncated = 40002,
    /// 列数超过 512、行数×列数超过 1048576、out 短于列数，或 3 号版的取值超过 i64::MAX。
    TooLarge = 40003,
    /// 按声明条数解完后仍有多余字节。
    CountMismatch = 40004,
    /// 版本号不在 1..3，或尺度为 NaN、无穷、零。
    BadHeader = 40005,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Report {
    pub rows: usize,
    pub cols: usize,
    pub values: u64,
}

const HDR: usize = 20;
const MAX_VALUES: usize = 1_048_576;
const MAX_COLS: usize = 512;

fn header(data: &[u8]) -> Result<(u8, usize, usize, f64), Code> {
    if data.len() < HDR {
        return Err(Code::Truncated);
    }
    let ver = data[0];
    if !(1..=3).contains(&ver) {
        return Err(Code::BadHeader);
    }
    let rows = u32::from_le_bytes([data[4], data[5], data[6], data[7]]) as usize;
    let cols = u32::from_le_bytes([data[8], data[9], data[10], data[11]]) as usize;
    let scale = f64::from_le_bytes([
        data[12], data[13], data[14], data[15], data[16], data[17], data[18], data[19],
    ]);
    if !scale.is_finite() || scale == 0.0 {
        return Err(Code::BadHeader);
    }
    if cols > MAX_COLS || rows.saturating_mul(cols) > MAX_VALUES {
        return Err(Code::TooLarge);
    }
    Ok((ver, rows, cols, scale))
}

fn decode(raw: u64, ver: u8) -> i64 {
    if ver == 3 {
        raw as i64
    } else {
        ((raw >> 1) as i64) ^ -((raw & 1) as i64)
    }
}

/// 现状实现：每个数先拷进临时缓冲，铺成三元组表后逐列重扫一遍。
pub fn baseline(data: &[u8], out: &mut [f64]) -> Result<Report, Code> {
    let (ver, rows, cols, scale) = header(data)?;
    if out.len() < cols {
        return Err(Code::TooLarge);
    }
    let n = rows * cols;
    let mut it = data[HDR..].iter().copied();
    let mut triples: Vec<(usize, usize, i64)> = Vec::with_capacity(n);
    for k in 0..n {
        let mut staged: Vec<u8> = Vec::new();
        loop {
            let b = it.next().ok_or(Code::Truncated)?;
            staged.push(b);
            if b & 0x80 == 0 {
                break;
            }
            if staged.len() >= 10 {
                return Err(Code::VarintTooLong);
            }
        }
        let mut raw: u64 = 0;
        for (i, b) in staged.iter().enumerate() {
            raw |= ((b & 0x7f) as u64) << (7 * i);
        }
        if ver == 3 && raw > i64::MAX as u64 {
            return Err(Code::TooLarge);
        }
        let (r, c) = if ver == 2 {
            (k / cols, k % cols)
        } else {
            (k % rows, k / rows)
        };
        triples.push((r, c, decode(raw, ver)));
    }
    if it.next().is_some() {
        return Err(Code::CountMismatch);
    }
    for c in 0..cols {
        let mut acc: i128 = 0;
        for (r, cc, v) in triples.iter() {
            let _ = r;
            if *cc == c {
                acc += *v as i128;
            }
        }
        out[c] = acc as f64 * scale;
    }
    Ok(Report { rows, cols, values: n as u64 })
}

// ---- 高性能列扫描 ----

/// 解码一个 LEB128 变长无符号整数，最多消费 10 个字节。
///
/// 语义与只读参照 `baseline` 中逐字节暂存的解码循环严格对齐：
/// - 字节流在终止字节之前结束 → [`Code::Truncated`]；
/// - 第 10 个字节仍带续位（说明该整数超过 10 字节）→ [`Code::VarintTooLong`]；
/// - 恰为 10 字节且第 10 字节终止则接受（i64::MIN 的 zigzag 编码
///   为 u64::MAX，正好是 10 字节：9 个 0xff 加 1 个 0x01）。
#[inline(always)]
fn read_varint(buf: &[u8], pos: &mut usize) -> Result<u64, Code> {
    let mut raw = 0u64;
    let mut shift = 0u32;
    for _ in 0..10 {
        let b = match buf.get(*pos) {
            Some(&b) => b,
            None => return Err(Code::Truncated),
        };
        *pos += 1;
        raw |= ((b & 0x7f) as u64).wrapping_shl(shift);
        if b & 0x80 == 0 {
            return Ok(raw);
        }
        shift += 7;
    }
    Err(Code::VarintTooLong)
}

/// zigzag 解码；表达式与参照 `decode` 完全一致，保证输出逐位相同。
#[inline(always)]
fn zigzag_decode(raw: u64) -> i64 {
    ((raw >> 1) as i64) ^ -((raw & 1) as i64)
}

/// 逐列求和：out[c] 写入第 c 列的加权总和（列内整数和乘以尺度），返回块的行数、
/// 列数与解的数值个数；错误码见 Code。
///
/// 实现要点：
/// - 单次顺序扫描字节流，边解码边按版式归入对应列；不复制字节、不构造三元组表、
///   不做 O(cols·n) 的二次重扫，因此相对 `baseline` 有数量级以上的提速；
/// - 列累加器是栈上 `[i128; 512]`（至多 8 KiB），整数和用 i128 精确累加，
///   整个调用零堆分配、零新增峰值，`out` 由调用方持有并可跨调用复用；
/// - 每列最后执行与参照相同的 `sum as f64 * scale`，舍入路径一致。
pub fn scan(data: &[u8], out: &mut [f64]) -> Result<Report, Code> {
    let (ver, rows, cols, scale) = header(data)?;
    if out.len() < cols {
        return Err(Code::TooLarge);
    }
    let values = rows * cols;

    let body = &data[HDR..];
    let mut pos = 0usize;

    // cols <= MAX_COLS 已由 header 校验，故栈数组索引不会越界。
    let mut sums = [0i128; MAX_COLS];

    match ver {
        1 => {
            // 1 号版：列优先 + zigzag。流按列连续排列，每列恰好 rows 个值，
            // 列内累加器留在寄存器中，列结束时落一次栈数组。
            for c in 0..cols {
                let mut acc = 0i128;
                for _ in 0..rows {
                    let raw = read_varint(body, &mut pos)?;
                    acc += zigzag_decode(raw) as i128;
                }
                sums[c] = acc;
            }
        }
        2 => {
            // 2 号版：行优先 + zigzag。流序 k = r*cols + c，按行展开，
            // 每个值直接累加到其所属列的栈累加器。
            for _ in 0..rows {
                for c in 0..cols {
                    let raw = read_varint(body, &mut pos)?;
                    sums[c] += zigzag_decode(raw) as i128;
                }
            }
        }
        _ => {
            // 3 号版：列优先 + 无符号；契约要求取值不超过 i64::MAX。
            for c in 0..cols {
                let mut acc = 0i128;
                for _ in 0..rows {
                    let raw = read_varint(body, &mut pos)?;
                    if raw > i64::MAX as u64 {
                        return Err(Code::TooLarge);
                    }
                    acc += raw as i128;
                }
                sums[c] = acc;
            }
        }
    }

    // 按声明的 rows*cols 个值解完后，流中不得再有多余字节。
    if pos < body.len() {
        return Err(Code::CountMismatch);
    }

    // 与 baseline 完全相同的收尾舍入：先把精确 i128 和转 f64，再乘尺度。
    for c in 0..cols {
        out[c] = (sums[c] as f64) * scale;
    }

    Ok(Report {
        rows,
        cols,
        values: values as u64,
    })
}
