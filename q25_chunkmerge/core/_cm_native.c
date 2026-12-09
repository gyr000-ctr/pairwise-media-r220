/*
 * q25_chunkmerge native hot path.
 *
 * Layout of a chunk stream blob (little-endian):
 *   24-byte header: ver(u8) + reserved(3) + K(u32) + M(u32) + O(u32) + scale(f64)
 *   then K*M f64 samples in row-major block order.
 *
 * Semantics are identical to the in-repo read-only reference
 * (cases.base_run -> embedded solve):
 *   - validation order: header length -> version -> bounds -> total length -> scale
 *   - per block: every sample must be finite (40004) before that block's overlap
 *     pairs are compared (40003); blocks are processed in storage order
 *   - overlap pair k,j compares block k prefix[j] against the canonical copy in
 *     the dedup sequence's last O slots (which equals the previous block tail for
 *     the normal O <= M-O layout, and chains to the earliest kept copy for the
 *     O > M-O maximum-overlap boundary)
 *   - dedup sequence = block 0 all samples + block k>=1 samples [O:M]
 *   - outputs 0..7 written into the caller's double[8] buffer
 *
 * Return value: 0 on success, otherwise the fixed five-digit error code.
 * The function uses only stack/local storage: no heap allocation, no global
 * mutable state, so concurrent calls with distinct blobs/outputs are safe.
 */
#include <stdint.h>
#include <stddef.h>
#include <math.h>
#include <string.h>

#define CM_HDR 24
#define CM_KMAX 1024
#define CM_MMAX 4096
#define CM_PMAX 512

static uint32_t cm_u32(const unsigned char *p) {
    return (uint32_t)p[0]
         | ((uint32_t)p[1] << 8)
         | ((uint32_t)p[2] << 16)
         | ((uint32_t)p[3] << 24);
}

static double cm_f64(const unsigned char *p) {
    double v;
    memcpy(&v, p, sizeof(v)); /* x86_64 is little-endian; memcpy is alignment-safe */
    return v;
}

/*
 * Correctly-rounded-ish exact summation via Shewchuk's TwoSum partial chain.
 * The stack array holds non-overlapping partial sums.  The number of live
 * partials is bounded by the mantissa/exponent structure of IEEE doubles and
 * is far below CM_PMAX for any valid corpus; the overflow branch keeps a
 * Kahan accumulator as a safety net (still ~1e-15 relative).
 */
static double cm_fsum_kept(const unsigned char *blob, size_t data_off,
                          uint32_t K, uint32_t M, uint32_t O) {
    double p[CM_PMAX];
    int m = 0;
    int overflow = 0;
    double ksum = 0.0, kc = 0.0; /* safety Kahan state */

    /* Iterate the dedup (kept) sequence in canonical order. */
    for (uint32_t k = 0; k < K; k++) {
        uint32_t start = (k == 0) ? 0u : O;
        uint32_t base = k * M;
        for (uint32_t j = start; j < M; j++) {
            double x = cm_f64(blob + data_off + (size_t)(base + j) * 8u);

            /* Kahan safety net (always maintained). */
            {
                double y = x - kc;
                double t = ksum + y;
                kc = (t - ksum) - y;
                ksum = t;
            }

            /* Shewchuk fold. */
            for (int i = 0; i < m; i++) {
                double y = p[i];
                if (fabs(x) < fabs(y)) {
                    double tmp = x;
                    x = y;
                    y = tmp;
                }
                double hi = x + y;
                double lo = y - (hi - x); /* exact TwoSum residual */
                p[i] = hi;
                x = lo;
            }
            if (x != 0.0) {
                if (m < CM_PMAX) {
                    p[m++] = x;
                } else {
                    overflow = 1;
                }
            }
        }
    }

    if (overflow) {
        return ksum;
    }
    /* Sum the non-overlapping partials with Kahan; m is tiny. */
    double s = 0.0, c = 0.0;
    for (int i = 0; i < m; i++) {
        double y = p[i] - c;
        double t = s + y;
        c = (t - s) - y;
        s = t;
    }
    return s;
}

/* Exported for differential testing against Python math.fsum. */
double cm_fsum_test(const double *x, size_t n) {
    double p[CM_PMAX];
    int m = 0;
    int overflow = 0;
    double ksum = 0.0, kc = 0.0;
    for (size_t i = 0; i < n; i++) {
        double xv = x[i];
        {
            double y = xv - kc;
            double t = ksum + y;
            kc = (t - ksum) - y;
            ksum = t;
        }
        double x = xv;
        for (int j = 0; j < m; j++) {
            double y = p[j];
            if (fabs(x) < fabs(y)) {
                double tmp = x;
                x = y;
                y = tmp;
            }
            double hi = x + y;
            double lo = y - (hi - x);
            p[j] = hi;
            x = lo;
        }
        if (x != 0.0) {
            if (m < CM_PMAX) {
                p[m++] = x;
            } else {
                overflow = 1;
            }
        }
    }
    if (overflow) {
        return ksum;
    }
    double s = 0.0, c = 0.0;
    for (int i = 0; i < m; i++) {
        double y = p[i] - c;
        double t = s + y;
        c = (t - s) - y;
        s = t;
    }
    return s;
}

int cm_merge(const unsigned char *blob, size_t n, double *out) {
    if (n < CM_HDR) {
        return 40001;
    }
    unsigned ver = blob[0];
    if (ver < 1u || ver > 3u) {
        return 40002;
    }
    uint32_t K = cm_u32(blob + 4);
    uint32_t M = cm_u32(blob + 8);
    uint32_t O = cm_u32(blob + 12);
    double scale = cm_f64(blob + 16);

    if (K < 1u || K > CM_KMAX || M < 1u || M > CM_MMAX || O >= M || O > CM_MMAX) {
        return 40005;
    }
    size_t need = CM_HDR + (size_t)K * (size_t)M * 8u;
    if (n < need) {
        return 40001;
    }
    if (n > need) {
        return 40005;
    }
    if (!isfinite(scale) || scale == 0.0) {
        return 40005;
    }

    double tol = (ver == 1u) ? 0.0 : ((ver == 2u) ? 1e-12 : 1e-6);
    uint32_t step = M - O;
    int wrap = (O > step);
    size_t data_off = CM_HDR;

    /* Global accurate sum over the dedup sequence (same order as reference). */
    double total = cm_fsum_kept(blob, data_off, K, M, O);

    double lo = INFINITY;
    double hi = -INFINITY;
    long long same_pairs = 0;

    for (uint32_t k = 0; k < K; k++) {
        uint32_t bs = k * M;

        /* The reference parses and finite-checks every sample of block k
         * before running that block's overlap comparison. */
        for (uint32_t j = 0; j < M; j++) {
            double v = cm_f64(blob + data_off + (size_t)(bs + j) * 8u);
            if (!isfinite(v)) {
                return 40004;
            }
        }

        if (k > 0u) {
            if (!wrap) {
                /* Canonical last-O slots of the dedup sequence are exactly
                 * the previous block's tail [M-O, M). */
                uint32_t abase = (k - 1u) * M + (M - O);
                for (uint32_t j = 0; j < O; j++) {
                    double v = cm_f64(blob + data_off + (size_t)(bs + j) * 8u);
                    double a = cm_f64(blob + data_off + (size_t)(abase + j) * 8u);
                    if (a == v) {
                        same_pairs++;
                    } else {
                        double den = fmax(fmax(fabs(a), fabs(v)), 1e-320);
                        double d = fabs(v - a) / den;
                        if (d > tol) {
                            return 40003;
                        }
                    }
                }
            } else {
                /* O > M-O: seen[-O+j] maps to kept-seq index q=k*step+j,
                 * which may chain into an earlier block's kept segment. */
                for (uint32_t j = 0; j < O; j++) {
                    double v = cm_f64(blob + data_off + (size_t)(bs + j) * 8u);
                    uint32_t q = k * step + j;
                    uint32_t g;
                    if (q < M) {
                        g = q;
                    } else {
                        uint32_t b = (q - M) / step + 1u;
                        uint32_t pl = O + q - M - (b - 1u) * step;
                        g = b * M + pl;
                    }
                    double a = cm_f64(blob + data_off + (size_t)g * 8u);
                    if (a == v) {
                        same_pairs++;
                    } else {
                        double den = fmax(fmax(fabs(a), fabs(v)), 1e-320);
                        double d = fabs(v - a) / den;
                        if (d > tol) {
                            return 40003;
                        }
                    }
                }
            }
        }

        /* Extrema over the kept part of this block. */
        uint32_t start = (k == 0u) ? 0u : O;
        for (uint32_t j = start; j < M; j++) {
            double v = cm_f64(blob + data_off + (size_t)(bs + j) * 8u);
            if (v < lo) {
                lo = v;
            }
            if (v > hi) {
                hi = v;
            }
        }
    }

    double kept = (double)((uint64_t)K * (uint64_t)M - (uint64_t)(K - 1u) * (uint64_t)O);
    out[0] = kept;
    out[1] = total / scale;
    out[2] = total / kept / scale;
    out[3] = lo / scale;
    out[4] = hi / scale;
    out[5] = (double)((uint64_t)(K - 1u) * (uint64_t)O);
    out[6] = (double)same_pairs;
    out[7] = (double)K;
    return 0;
}
