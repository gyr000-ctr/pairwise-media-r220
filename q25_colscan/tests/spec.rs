use std::time::Instant;

use q25_colscan::{baseline, measure, scan, Code, Report};

// ---- 造块与对照用的编码器（只给测试与基准脚本用） ----

fn put(out: &mut Vec<u8>, mut x: u64) {
    loop {
        let b = (x & 0x7f) as u8;
        x >>= 7;
        if x == 0 {
            out.push(b);
            break;
        }
        out.push(b | 0x80);
    }
}

fn zigzag(v: i64) -> u64 {
    ((v << 1) ^ (v >> 63)) as u64
}

fn block(ver: u8, rows: usize, cols: usize, scale: f64, val: impl Fn(usize) -> i64) -> Vec<u8> {
    let mut out = Vec::with_capacity(20 + rows * cols * 3);
    out.push(ver);
    out.push(0);
    out.extend_from_slice(&0u16.to_le_bytes());
    out.extend_from_slice(&(rows as u32).to_le_bytes());
    out.extend_from_slice(&(cols as u32).to_le_bytes());
    out.extend_from_slice(&scale.to_le_bytes());
    for k in 0..rows * cols {
        let v = val(k);
        let raw = if ver == 3 { v as u64 } else { zigzag(v) };
        put(&mut out, raw);
    }
    out
}

fn col_sums(ver: u8, rows: usize, cols: usize, val: impl Fn(usize) -> i64) -> Vec<i128> {
    let mut acc = vec![0i128; cols];
    for k in 0..rows * cols {
        let c = if ver == 2 { k % cols } else { k / rows };
        if c < cols {
            acc[c] += val(k) as i128;
        }
    }
    acc
}

fn close(a: f64, b: f64) -> bool {
    if a == b {
        return true;
    }
    (a - b).abs() <= 1e-12 * a.abs().max(b.abs()).max(1e-300)
}

fn same_report(a: Report, b: Report, tag: &str) {
    assert_eq!(a.rows, b.rows, "{} 行数不一致", tag);
    assert_eq!(a.cols, b.cols, "{} 列数不一致", tag);
    assert_eq!(a.values, b.values, "{} 数值个数不一致", tag);
}

fn check_block(ver: u8, rows: usize, cols: usize, scale: f64, tag: &str, val: impl Fn(usize) -> i64 + Copy) {
    // 3 号版是无符号编码，测试里把负值折成正数，两条参照与主实现看同一批值
    let val = move |k: usize| -> i64 {
        let v = val(k);
        if ver == 3 && v < 0 {
            v.wrapping_abs()
        } else {
            v
        }
    };
    let d = block(ver, rows, cols, scale, val);
    let mut out = vec![0.0f64; cols];
    let mut base_out = vec![0.0f64; cols];
    let got = scan(&d, &mut out).expect("scan 应当成功");
    let base = baseline(&d, &mut base_out).expect("baseline 应当成功");
    same_report(got, base, tag);
    let exact = col_sums(ver, rows, cols, val);
    for c in 0..cols {
        assert!(
            close(out[c], base_out[c]),
            "{} 第 {} 列 {} 与现状实现 {} 不一致",
            tag,
            c,
            out[c],
            base_out[c]
        );
        assert!(
            close(out[c], exact[c] as f64 * scale),
            "{} 第 {} 列 {} 与精确值 {} 不一致",
            tag,
            c,
            out[c],
            exact[c] as f64 * scale
        );
    }
}

// ---- 一、版本与形状矩阵 ----

#[test]
fn versions_and_shapes() {
    for ver in 1..=3u8 {
        check_block(ver, 1, 1, 1.0, "单值", |i| i as i64 + 3);
        check_block(ver, 7, 5, 1.0, "小方块", |i| (i as i64 % 61) - 30);
        check_block(ver, 64, 64, 0.5, "方块", |i| ((i as i64 * 2654435761) % 9_000_000) - 4_500_000);
        check_block(ver, 1, 512, 2.0, "单行满列", |i| i as i64);
        check_block(ver, 300, 512, 1.0, "高块", |i| (i as i64 % 1000) - 500);
    }
}

#[test]
fn empty_shapes() {
    for ver in 1..=3u8 {
        let d = block(ver, 0, 5, 3.0, |_i| 0);
        let mut out = vec![7.5f64; 5];
        let got = scan(&d, &mut out).expect("空行块应当成功");
        assert_eq!(got, Report { rows: 0, cols: 5, values: 0 });
        for c in 0..5 {
            assert_eq!(out[c], 0.0, "空块第 {} 列应为 0", c);
        }
        let d2 = block(ver, 4, 0, 3.0, |_i| 0);
        let mut out2 = Vec::new();
        let got2 = scan(&d2, &mut out2).expect("空列块应当成功");
        assert_eq!(got2, Report { rows: 4, cols: 0, values: 0 });
    }
}

// ---- 二、畸形矩阵 ----

fn code_of(data: &[u8], cols: usize) -> u32 {
    let mut out = vec![0.0f64; cols];
    match scan(data, &mut out) {
        Err(c) => c as u32,
        Ok(r) => panic!("期望报错，实际返回 {:?}", r),
    }
}

#[test]
fn error_codes_are_fixed_numbers() {
    assert_eq!(Code::VarintTooLong as u32, 40001);
    assert_eq!(Code::Truncated as u32, 40002);
    assert_eq!(Code::TooLarge as u32, 40003);
    assert_eq!(Code::CountMismatch as u32, 40004);
    assert_eq!(Code::BadHeader as u32, 40005);

    // 40002：头部不足
    assert_eq!(code_of(&[], 4), 40002);
    assert_eq!(code_of(&[1u8; 19], 4), 40002);

    // 40005：版本号与尺度
    let mut d = block(1, 2, 2, 1.0, |i| i as i64);
    d[0] = 0;
    assert_eq!(code_of(&d, 2), 40005);
    let mut d = block(1, 2, 2, 1.0, |i| i as i64);
    d[0] = 4;
    assert_eq!(code_of(&d, 2), 40005);
    let mut d = block(1, 2, 2, 1.0, |i| i as i64);
    d[12..20].copy_from_slice(&f64::NAN.to_le_bytes());
    assert_eq!(code_of(&d, 2), 40005);
    let mut d = block(1, 2, 2, 1.0, |i| i as i64);
    d[12..20].copy_from_slice(&0.0f64.to_le_bytes());
    assert_eq!(code_of(&d, 2), 40005);

    // 40001：连续 10 个续位字节
    let mut d = block(1, 1, 1, 1.0, |_i| 0)[..20].to_vec();
    d.extend_from_slice(&[0x80u8; 11]);
    d.push(0x01);
    assert_eq!(code_of(&d, 1), 40001);

    // 40002：数值字节不够
    let full = block(2, 3, 4, 1.0, |i| (i as i64) * 1_000_000_000);
    let cut = full[..full.len() - 2].to_vec();
    assert_eq!(code_of(&cut, 4), 40002);

    // 40003：列数超限、行数×列数超限、out 过短、3 号版取值超界
    let mut big = block(1, 0, 0, 1.0, |_i| 0);
    big[8..12].copy_from_slice(&513u32.to_le_bytes());
    assert_eq!(code_of(&big, 513), 40003);
    let mut big2 = block(1, 0, 0, 1.0, |_i| 0);
    big2[4..8].copy_from_slice(&4096u32.to_le_bytes());
    big2[8..12].copy_from_slice(&512u32.to_le_bytes());
    assert_eq!(code_of(&big2, 512), 40003);
    let d = block(1, 4, 4, 1.0, |i| i as i64);
    let mut short = vec![0.0f64; 3];
    match scan(&d, &mut short) {
        Err(c) => assert_eq!(c as u32, 40003),
        Ok(r) => panic!("out 过短应当报错，实际 {:?}", r),
    }
    let mut over = block(3, 1, 1, 1.0, |_i| 0);
    over.truncate(20);
    put(&mut over, u64::MAX);
    assert_eq!(code_of(&over, 1), 40003);

    // 40004：按声明解完后还有多余字节
    let mut extra = block(2, 2, 2, 1.0, |i| i as i64);
    extra.push(0x00);
    assert_eq!(code_of(&extra, 2), 40004);
}

// ---- 三、数值矩阵 ----

#[test]
fn numeric_extremes() {
    // 极值：i64::MIN 与 i64::MAX 混排，整数和落在 i128 里仍然精确
    check_block(1, 6, 5, 1.0, "极值", |i| {
        if i % 2 == 0 {
            i64::MAX - i as i64
        } else {
            i64::MIN + i as i64
        }
    });
    // 近抵消：大偏置加小扰动，和只由扰动决定
    check_block(2, 32, 8, 1.0, "近抵消", |i| {
        if i % 2 == 0 {
            9_007_199_254_740_992i64
        } else {
            -9_007_199_254_740_992i64 + 1
        }
    });
    // 极端尺度与次正规尺度
    for scale in [1e300f64, 1e-300f64, 5e-324f64, -2.5e299f64] {
        check_block(3, 4, 3, scale, "尺度", |i| (i as i64) * 7 - 3);
    }
    // 单值最大值与最小值
    check_block(1, 1, 2, 1.0, "边界值", |i| if i == 0 { i64::MAX } else { i64::MIN });
}

// ---- 四、资源：零堆分配 ----

#[test]
fn zero_heap_allocation() {
    let small = block(1, 100, 50, 1.0, |i| (i as i64 % 999) - 499);
    let big = block(2, 3000, 100, 1.0, |i| (i as i64 % 999_999) - 499_999);
    let mut out_s = vec![0.0f64; 50];
    let mut out_b = vec![0.0f64; 100];
    let (r0, m0) = measure(|| scan(&small, &mut out_s));
    assert_eq!(r0.unwrap().values, 5000);
    assert_eq!(m0.allocs, 0, "小块的堆分配次数 {} 不是 0", m0.allocs);
    assert_eq!(m0.peak, 0, "小块的分配峰值 {} 不是 0", m0.peak);
    let (r1, m1) = measure(|| scan(&big, &mut out_b));
    assert_eq!(r1.unwrap().values, 300_000);
    assert_eq!(m1.allocs, 0, "大块的堆分配次数 {} 不是 0", m1.allocs);
    assert_eq!(m1.peak, 0, "大块的分配峰值 {} 不是 0", m1.peak);
}

// ---- 五、吞吐：同一份块上比现状实现快 20 倍以上 ----

#[test]
fn speedup_over_baseline() {
    let rows = 4688usize;
    let cols = 64usize;
    let d = block(1, rows, cols, 1.0, |i| (i as i64 % 2_000_000) - 1_000_000);
    let mut base_out = vec![0.0f64; cols];
    let t0 = Instant::now();
    let base = baseline(&d, &mut base_out).unwrap();
    let tb = t0.elapsed().as_secs_f64();
    let mut out = vec![0.0f64; cols];
    let mut tn = f64::INFINITY;
    for _ in 0..3 {
        let t0 = Instant::now();
        let rep = scan(&d, &mut out).unwrap();
        let dt = t0.elapsed().as_secs_f64();
        if dt < tn {
            tn = dt;
        }
        same_report(rep, base, "提速档");
    }
    for c in 0..cols {
        assert!(close(out[c], base_out[c]), "第 {} 列与现状实现不一致", c);
    }
    let ratio = tb / tn.max(1e-9);
    assert!(
        ratio >= 20.0,
        "加速比 {:.2}x 未到 20x（现状 {:.3} ms，当前 {:.3} ms）",
        ratio,
        tb * 1e3,
        tn * 1e3
    );
}

// ---- 六、规模放大 10 倍后单值耗时增长不超过 10% ----

fn per_value_time(rows: usize, cols: usize) -> f64 {
    let d = block(2, rows, cols, 1.0, |i| (i as i64 % 1_000_000) - 500_000);
    let mut out = vec![0.0f64; cols];
    scan(&d, &mut out).unwrap();
    let mut best = f64::INFINITY;
    for _ in 0..5 {
        let t0 = Instant::now();
        let rep = scan(&d, &mut out).unwrap();
        let dt = t0.elapsed().as_secs_f64();
        assert_eq!(rep.values, (rows * cols) as u64);
        if dt < best {
            best = dt;
        }
    }
    best / (rows * cols) as f64
}

#[test]
fn scale_stays_flat() {
    let mut ratios: Vec<f64> = Vec::new();
    for _ in 0..5 {
        let small = per_value_time(300, 100);
        let big = per_value_time(3000, 100);
        ratios.push(big / small);
    }
    ratios.sort_by(|a, b| a.partial_cmp(b).unwrap());
    let med = ratios[ratios.len() / 2];
    assert!(
        med <= 1.10,
        "规模放大 10 倍后单值耗时增长 {:.1}% 超过 10%",
        (med - 1.0) * 100.0
    );
}

// ---- 七、并发：8 线程结果与单线程一致 ----

#[test]
fn concurrent_matches_single() {
    let blocks: Vec<Vec<u8>> = (0..4u8)
        .map(|k| {
            block(
                (k % 3) + 1,
                200,
                50,
                1.0 + k as f64,
                move |i| (i as i64 * 7919 + k as i64) % 100_000,
            )
        })
        .collect();
    let single: Vec<Vec<f64>> = blocks
        .iter()
        .map(|b| {
            let mut out = vec![0.0f64; 50];
            scan(b, &mut out).unwrap();
            out
        })
        .collect();
    let results: Vec<Vec<Vec<f64>>> = std::thread::scope(|s| {
        let mut handles = Vec::new();
        for k in 0..8usize {
            let blocks = &blocks;
            handles.push(s.spawn(move || {
                let mut got = Vec::new();
                for r in 0..2 {
                    let b = &blocks[(k + r) % blocks.len()];
                    let mut out = vec![0.0f64; 50];
                    scan(b, &mut out).unwrap();
                    got.push(out);
                }
                got
            }));
        }
        handles.into_iter().map(|h| h.join().expect("线程 panic")).collect()
    });
    for (k, got) in results.into_iter().enumerate() {
        for (r, cols) in got.iter().enumerate() {
            let exp = &single[(k + r) % single.len()];
            for c in 0..cols.len() {
                assert!(close(cols[c], exp[c]), "线程 {} 第 {} 列不一致", k, c);
            }
        }
    }
}


