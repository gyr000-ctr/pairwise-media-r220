/*
 * pm_core.c — q25_padmask 掩码对齐统计的原生内核。
 *
 * 单一入口 pm_run() 完成一份批描述符的全部校验与归约，结果直接写入调用方
 * 提供的 8 个 double（out[0..7]）：
 *   0 真实元素数  1 填充元素数  2 真实均值(已除尺度)  3 最小值(已除尺度)
 *   4 最大值(已除尺度)  5 各批真实均值最大值(已除尺度)  6 批数  7 满长行数
 *
 * 行为口径与 q25_padmask/cases.py 内嵌的只读参照 solve() 完全一致，包括：
 *   - 五类畸形的判定顺序与编号 40001..40005；
 *   - 长度表整表先校验（ln > L -> 40003），数值有限性校验在其后（-> 40004）；
 *   - 全局和与每批和都使用 CPython math.fsum 的 Shewchuk 精确部分和算法
 *     （逐行优先、同序喂入），最终除法按 (sum/cnt)/scale 左结合；
 *   - min/max 使用严格 < / > 比较，保留首个极值的符号零位模式。
 *
 * 线程安全：无任何可变全局状态；所有工作缓冲均为本次调用的栈/堆临时量，
 * 返回前释放。Python 侧经 ctypes 调用，C 堆分配不经过 tracemalloc。
 *
 * 编译：cc -O2 -std=c11 -fPIC -shared -o pm_core.so pm_core.c -lm
 * （不要加 -ffast-math / -fassociative-math，以免破坏 two-sum 精度）
 */
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>

/* 返回码：0 成功；其余即错误编号（与 Python 侧 ValueError.args[0] 相同）；
 * -2 表示有限输入在 fsum 中间溢出（参照会抛 OverflowError，验收语料不出现）。 */

static uint32_t rd_u32le(const unsigned char *p)
{
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) |
           ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

/* ---------------------------------------------------------------------------
 * Faithful, element-streaming port of CPython 3.14 Modules/mathmodule.c
 * math_fsum() 的部分和引擎（NUM_PARTIALS=32 内联槽 + 倍增堆扩容）。
 * 喂入顺序必须与参照调用 math.fsum(list) 时的迭代顺序一致。
 * ------------------------------------------------------------------------- */

typedef struct {
    double *p;          /* 当前部分和数组；初始指向内联 ps */
    double ps[32];      /* 初始栈上容量（等价 CPython 的 ps[NUM_PARTIALS]） */
    size_t n;           /* 有效部分和个数 */
    size_t cap;         /* p 的容量（内联时为 32） */
    int overflow;       /* 1 = 中间溢出（对应 CPython OverflowError）；2 = OOM */
} Fsum;

static void fsum_init(Fsum *s)
{
    s->p = s->ps;
    s->n = 0;
    s->cap = 32;
    s->overflow = 0;
}

/* 等价 _fsum_realloc：容量翻倍并保留已有部分和。 */
static int fsum_grow(Fsum *s)
{
    size_t m = s->cap * 2;
    if (m < s->cap || m > (size_t)-1 / sizeof(double))
        return -1;
    double *np;
    if (s->p == s->ps) {
        np = (double *)malloc(m * sizeof(double));
        if (np != NULL)
            memcpy(np, s->ps, s->n * sizeof(double));
    } else {
        np = (double *)realloc(s->p, m * sizeof(double));
    }
    if (np == NULL)
        return -1;
    s->p = np;
    s->cap = m;
    return 0;
}

static void fsum_free(Fsum *s)
{
    if (s->p != s->ps)
        free(s->p);
    s->p = s->ps;
}

/* 喂入一个 double，逐字对应 math_fsum 主循环对单个 x 的处理。 */
static void fsum_feed(Fsum *s, double xsave)
{
    double x = xsave;
    size_t i = 0, j;

    for (j = 0; j < s->n; j++) {          /* for y in partials */
        double y = s->p[j];
        if (fabs(x) < fabs(y)) {
            double t = x;
            x = y;
            y = t;
        }
        double hi = x + y;
        double yr = hi - x;
        double lo = y - yr;
        if (lo != 0.0)
            s->p[i++] = lo;
        x = hi;
    }

    s->n = i;                             /* ps[i:] = [x] */
    if (x != 0.0) {
        if (!isfinite(x)) {
            /* 输入已在调用前保证有限；走到这里只能是合并中间溢出，
             * 对应 CPython 的 "intermediate overflow in fsum"。 */
            if (isfinite(xsave))
                s->overflow = 1;
            s->n = 0;                     /* 参照会 reset partials 后报错退出 */
            return;
        }
        if (s->n >= s->cap) {
            if (fsum_grow(s) != 0) {
                s->overflow = 2;
                return;
            }
        }
        s->p[s->n++] = x;
    }
}

/* 逐字对应 math_fsum 的收尾折叠 + half-even 修正，返回最终 double。 */
static double fsum_result(const Fsum *s_in)
{
    Fsum s = *s_in;                      /* 只读使用；n/p 拷贝即可 */
    double hi = 0.0;
    double lo = 0.0;
    size_t n = s.n;

    if (n > 0) {
        hi = s.p[--n];
        while (n > 0) {
            double x = hi;
            double y = s.p[--n];
            hi = x + y;
            double yr = hi - x;
            lo = y - yr;
            if (lo != 0.0)
                break;
        }
        if (n > 0 && ((lo < 0.0 && s.p[n - 1] < 0.0) ||
                      (lo > 0.0 && s.p[n - 1] > 0.0))) {
            double y = lo * 2.0;
            double x = hi + y;
            double yr = x - hi;
            if (y == yr)
                hi = x;
        }
    }
    return hi;
}

typedef struct {
    Fsum fs;
    uint64_t cnt;
} BatchState;

static uint32_t read_len(const unsigned char *b, size_t off, unsigned w, size_t r)
{
    if (w == 1)
        return (uint32_t)b[off + r];
    if (w == 2)
        return (uint32_t)b[off + 2 * r] |
               ((uint32_t)b[off + 2 * r + 1] << 8);
    return rd_u32le(b + off + 4 * r);
}

int pm_run(const unsigned char *b, size_t n, double *out)
{
    if (b == NULL || out == NULL)
        return 40001;

    /* ---- 1. 头部与版本（顺序与参照一致） ---- */
    if (n < 24)
        return 40001;                    /* 头部不足 */
    unsigned ver = b[0];
    if (ver < 1 || ver > 3)
        return 40002;                    /* 版本非法 */

    uint32_t K = rd_u32le(b + 4);
    uint32_t B = rd_u32le(b + 8);
    uint32_t L = rd_u32le(b + 12);
    double scale;
    memcpy(&scale, b + 16, sizeof(double));

    if (K < 1 || K > 1024 || B < 1 || B > 1024 || L < 1 || L > 4096)
        return 40003;                    /* 批数/行数/最大长度越界 */

    unsigned w = (ver == 1) ? 1u : (ver == 2) ? 2u : 4u;
    size_t nl = (size_t)K * (size_t)B;
    size_t need = 24 + nl * (size_t)w + nl * (size_t)L * 8u;

    if (n < need)
        return 40001;                    /* 长度表或数据区不足 */
    if (n > need)
        return 40005;                    /* 尾部多出字节 */

    const size_t ltab = 24;
    const size_t doff = 24 + nl * (size_t)w;

    /* ---- 2. 长度表整表解析 + 行长校验（先于任何数值校验） ---- */
    uint64_t rows_full = 0;
    for (size_t r = 0; r < nl; r++) {
        uint32_t ln = read_len(b, ltab, w, r);
        if (ln > L)
            return 40003;                /* 某行真实长度 > 最大长度 */
        if (ln == L)
            rows_full++;
    }

    /* ---- 3. 单行优先扫描：有限性、全局/分批精确和、全局极值、计数 ---- */
    Fsum global;
    fsum_init(&global);

    BatchState *batches = (BatchState *)calloc((size_t)K, sizeof(BatchState));
    if (batches == NULL) {
        fsum_free(&global);
        return -1;
    }
    for (unsigned k = 0; k < K; k++)
        fsum_init(&batches[k].fs);

    uint64_t nreal = 0;
    double lo = INFINITY;
    double hi = -INFINITY;
    int rc = 0;

    for (size_t r = 0; r < nl; r++) {
        uint32_t ln = read_len(b, ltab, w, r);
        unsigned k = (unsigned)(r / (size_t)B);
        size_t row_base = doff + r * (size_t)L * 8u;

        for (uint32_t j = 0; j < ln; j++) {
            double v;
            memcpy(&v, b + row_base + (size_t)j * 8u, sizeof(double));

            /* 真实元素中的 NaN / ±Inf -> 40004（填充位不在读取范围内） */
            if (v != v || v == INFINITY || v == -INFINITY) {
                rc = 40004;
                goto done;
            }

            fsum_feed(&global, v);
            if (global.overflow) { rc = -2; goto done; }

            BatchState *bs = &batches[k];
            fsum_feed(&bs->fs, v);
            if (bs->fs.overflow) { rc = -2; goto done; }
            bs->cnt++;

            if (v < lo) lo = v;          /* 与 Python `v < lo` 相同的严格比较 */
            if (v > hi) hi = v;
            nreal++;
        }
    }

    /* ---- 4. 收尾归约，按参照的运算顺序写 8 个结果 ---- */
    double total = fsum_result(&global);

    double out0 = (double)nreal;
    double out1 = (double)((uint64_t)nl * (uint64_t)L - nreal);
    double out2 = (nreal != 0) ? (total / (double)nreal / scale) : 0.0;
    double out3 = (nreal != 0) ? (lo / scale) : 0.0;
    double out4 = (nreal != 0) ? (hi / scale) : 0.0;

    double best = -INFINITY;
    for (unsigned k = 0; k < K; k++) {
        uint64_t cnt = batches[k].cnt;
        if (cnt != 0) {
            double part = fsum_result(&batches[k].fs);
            double m = part / (double)cnt / scale;
            if (m > best)
                best = m;
        }
    }
    double out5 = (best > -INFINITY) ? best : 0.0;
    double out6 = (double)K;
    double out7 = (double)rows_full;

    /* 全部计算成功后才一次性写 out：错误调用不触碰调用方缓冲，
     * 下一次成功调用会把 8 项全部覆盖（同一入口复位）。 */
    out[0] = out0;
    out[1] = out1;
    out[2] = out2;
    out[3] = out3;
    out[4] = out4;
    out[5] = out5;
    out[6] = out6;
    out[7] = out7;

    rc = 0;

done:
    fsum_free(&global);
    for (unsigned k = 0; k < K; k++)
        fsum_free(&batches[k].fs);
    free(batches);
    return rc;
}
