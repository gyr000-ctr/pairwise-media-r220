use std::time::Instant;

use q25_colscan::{baseline, measure, scan};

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

fn per_value(ver: u8, rows: usize, cols: usize) -> (f64, f64) {
    let d = block(ver, rows, cols, 1.0, |i| (i as i64 % 1_000_000) - 500_000);
    let mut out = vec![0.0f64; cols];
    scan(&d, &mut out).unwrap();
    let mut best = f64::INFINITY;
    for _ in 0..5 {
        let t0 = Instant::now();
        let rep = scan(&d, &mut out).unwrap();
        let dt = t0.elapsed().as_secs_f64();
        std::hint::black_box(rep);
        if dt < best {
            best = dt;
        }
    }
    (best / (rows * cols) as f64, best)
}

fn main() {
    let rows = 4688usize;
    let cols = 64usize;
    let d = block(1, rows, cols, 1.0, |i| (i as i64 % 2_000_000) - 1_000_000);
    let mut base_out = vec![0.0f64; cols];
    let t0 = Instant::now();
    let base = baseline(&d, &mut base_out).unwrap();
    let tb = t0.elapsed().as_secs_f64();

    let mut out = vec![0.0f64; cols];
    let mut tn = f64::INFINITY;
    let mut peak = 0usize;
    let mut allocs = 0u64;
    for _ in 0..3 {
        let t0 = Instant::now();
        let (rep, mem) = measure(|| scan(&d, &mut out).unwrap());
        let dt = t0.elapsed().as_secs_f64();
        if dt < tn {
            tn = dt;
        }
        peak = mem.peak;
        allocs = mem.allocs;
        std::hint::black_box(rep);
    }
    println!(
        "colscan bytes={} values={} base_ms={:.3} scan_ms={:.3} ns_per_value={:.2}",
        d.len(),
        rows * cols,
        tb * 1e3,
        tn * 1e3,
        tn * 1e9 / (rows * cols) as f64
    );
    println!(
        "colscan ratio={:.2}x peak_extra={} B allocs={} total_base={:.17e}",
        tb / tn.max(1e-9),
        peak,
        allocs,
        base.rows as f64
    );
    let (small, ts) = per_value(2, 300, 100);
    let (big, tb2) = per_value(2, 3000, 100);
    println!(
        "colscan scale small_values=30000 big_values=300000 ns_small={:.2} ns_big={:.2} drop={:.2}% small_ms={:.3} big_ms={:.3}",
        small * 1e9,
        big * 1e9,
        (big / small - 1.0) * 100.0,
        ts * 1e3,
        tb2 * 1e3
    );
}
