#pragma STDC FP_CONTRACT OFF
#include <math.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#define NEWTON_MAX 40
#define NEWTON_TOL 1e-13
#define GATE_SPEED 100.0
#define GATE_CAP 200.0
#define GATE_BACK 0.1
#define EPS 1e-9
#define W_MIN_M 30.0
#define W_MAX 0.5
#define W_MIN_REL 0.10
#define BACK_M 10.0
#define MAX_GAP_S 1.0
#define TEL_JOIN_S 1.0
#define END_JOIN_S 2.0
#define HELD_RUN_S 1.0
#define MAX_INTERVAL_S 20.0
#define MAX_SPEED_KMH 432.0
#define MAX_PERCENT 100.0
#define WINDOW_BACK_M 50.0
#define WINDOW_FWD_M 200.0
#define WINDOW_FRESH_S 1.0
#define LOC_R1 50.0
#define LOC_R2 100.0
#define LOC_BACK_M 50.0
#define LOC_FAST_MS (400.0 / 3.6)
#define LOC_SLOW_MS (100.0 / 3.6)
#define LOC_OUTAGE_S 3.0
#define LOC_STALE_S 60.0
#define LOC_CAND 64
#define STACK_CAND 64
#define STACK_SAMP 256
#define OUT_N 12

static double pymod(double a, double b)
{
    double m = fmod(a, b);
    if (m == 0.0) {
        return copysign(0.0, b);
    }
    if ((b < 0.0) != (m < 0.0)) {
        m += b;
    }
    return m;
}

static double wrapd(double st, double prev, double length)
{
    double half = length / 2.0;
    return pymod(st - prev + half, length) - half;
}

static void herm(const double *pts, const double *seg_len, const double *vt, int64_t n, int64_t i, double u,
                 double *cx, double *cy, double *dx, double *dy)
{
    int64_t j = (i + 1) % n;
    double h = seg_len[i];
    double p0x = pts[2 * i], p0y = pts[2 * i + 1];
    double p1x = pts[2 * j], p1y = pts[2 * j + 1];
    double m0x = vt[2 * i] * h, m0y = vt[2 * i + 1] * h;
    double m1x = vt[2 * j] * h, m1y = vt[2 * j + 1] * h;
    double u2 = u * u;
    double u3 = u * u * u;
    double h00 = 2 * u3 - 3 * u2 + 1;
    double h10 = u3 - 2 * u2 + u;
    double h01 = -2 * u3 + 3 * u2;
    double h11 = u3 - u2;
    double d00 = 6 * u2 - 6 * u;
    double d10 = 3 * u2 - 4 * u + 1;
    double d01 = -6 * u2 + 6 * u;
    double d11 = 3 * u2 - 2 * u;
    *cx = h00 * p0x + h10 * m0x + h01 * p1x + h11 * m1x;
    *cy = h00 * p0y + h10 * m0y + h01 * p1y + h11 * m1y;
    *dx = d00 * p0x + d10 * m0x + d01 * p1x + d11 * m1x;
    *dy = d00 * p0y + d10 * m0y + d01 * p1y + d11 * m1y;
}

static double solve(const double *pts, const double *seg_len, const double *vt, int64_t n, double fx, double fy,
                    int64_t i)
{
    int64_t j = (i + 1) % n;
    double h = seg_len[i];
    double p0x = pts[2 * i], p0y = pts[2 * i + 1];
    double p1x = pts[2 * j], p1y = pts[2 * j + 1];
    double m0x = h * vt[2 * i], m0y = h * vt[2 * i + 1];
    double m1x = h * vt[2 * j], m1y = h * vt[2 * j + 1];
    double sx = p1x - p0x, sy = p1y - p0y;
    double u = ((fx - p0x) * sx + (fy - p0y) * sy) / (sx * sx + sy * sy);
    u = u < 0.0 ? 0.0 : (u > 1.0 ? 1.0 : u);
    double lo = 0.0, hi = 1.0;
    for (int it = 0; it < NEWTON_MAX; it++) {
        double u2 = u * u;
        double u3 = u2 * u;
        double h00 = 2 * u3 - 3 * u2 + 1, h10 = u3 - 2 * u2 + u, h01 = -2 * u3 + 3 * u2, h11 = u3 - u2;
        double d00 = 6 * u2 - 6 * u, d10 = 3 * u2 - 4 * u + 1, d01 = -6 * u2 + 6 * u, d11 = 3 * u2 - 2 * u;
        double e00 = 12 * u - 6, e10 = 6 * u - 4, e01 = -12 * u + 6, e11 = 6 * u - 2;
        double cx = h00 * p0x + h10 * m0x + h01 * p1x + h11 * m1x;
        double cy = h00 * p0y + h10 * m0y + h01 * p1y + h11 * m1y;
        double dx = d00 * p0x + d10 * m0x + d01 * p1x + d11 * m1x;
        double dy = d00 * p0y + d10 * m0y + d01 * p1y + d11 * m1y;
        double ex = e00 * p0x + e10 * m0x + e01 * p1x + e11 * m1x;
        double ey = e00 * p0y + e10 * m0y + e01 * p1y + e11 * m1y;
        double rx = fx - cx, ry = fy - cy;
        double g = rx * dx + ry * dy;
        if (g >= 0.0) {
            lo = u;
        } else {
            hi = u;
        }
        double gp = -(dx * dx + dy * dy) + rx * ex + ry * ey;
        double un = gp != 0.0 ? u - g / gp : 0.5 * (lo + hi);
        if (!(lo < un && un < hi)) {
            un = 0.5 * (lo + hi);
        }
        if (fabs(un - u) < NEWTON_TOL) {
            return un;
        }
        u = un;
    }
    return u;
}

static int64_t argmin_v(const double *v, const unsigned char *mask, int64_t m, int use_mask)
{
    int64_t best = -1;
    double bv = 0.0;
    for (int64_t k = 0; k < m; k++) {
        double x = v[k];
        if (use_mask && !mask[k]) {
            x = INFINITY;
        }
        if (isnan(x)) {
            return k;
        }
        if (best < 0 || x < bv) {
            best = k;
            bv = x;
        }
    }
    return best;
}

static double interp1(double x, const double *xp, const double *fp, int64_t m)
{
    if (x > xp[m - 1]) {
        return fp[m - 1];
    }
    if (x < xp[0]) {
        return fp[0];
    }
    int64_t lo = 0, hi = m;
    while (lo < hi) {
        int64_t mid = (lo + hi) >> 1;
        if (xp[mid] <= x) {
            lo = mid + 1;
        } else {
            hi = mid;
        }
    }
    int64_t j = lo - 1;
    if (j == m - 1) {
        return fp[j];
    }
    if (xp[j] == x) {
        return fp[j];
    }
    double slope = (fp[j + 1] - fp[j]) / (xp[j + 1] - xp[j]);
    double r = slope * (x - xp[j]) + fp[j];
    if (isnan(r)) {
        r = slope * (x - xp[j + 1]) + fp[j + 1];
        if (isnan(r) && fp[j] == fp[j + 1]) {
            r = fp[j];
        }
    }
    return r;
}

static double pairwise(const double *a, int64_t n)
{
    if (n < 8) {
        double res = 0.0;
        for (int64_t i = 0; i < n; i++) {
            res += a[i];
        }
        return res;
    }
    if (n <= 128) {
        double r0 = a[0], r1 = a[1], r2 = a[2], r3 = a[3], r4 = a[4], r5 = a[5], r6 = a[6], r7 = a[7];
        int64_t i;
        for (i = 8; i < n - (n % 8); i += 8) {
            r0 += a[i];
            r1 += a[i + 1];
            r2 += a[i + 2];
            r3 += a[i + 3];
            r4 += a[i + 4];
            r5 += a[i + 5];
            r6 += a[i + 6];
            r7 += a[i + 7];
        }
        double res = ((r0 + r1) + (r2 + r3)) + ((r4 + r5) + (r6 + r7));
        for (; i < n; i++) {
            res += a[i];
        }
        return res;
    }
    int64_t n2 = n / 2;
    n2 -= n2 % 8;
    return pairwise(a, n2) + pairwise(a + n2, n - n2);
}

static int key_eq(const double *a, const double *b)
{
    for (int c = 1; c < 6; c++) {
        double x = a[c], y = b[c];
        if (isnan(x) && isnan(y)) {
            continue;
        }
        if (x != y) {
            return 0;
        }
    }
    return 1;
}

static int integrate(const double *samp, int64_t cnt, double ta, double tb, double *dist_out, int64_t *n_out)
{
    double span = tb - ta;
    *dist_out = 0.0;
    *n_out = 1;
    if (!(isfinite(span) && 0.0 < span && span <= MAX_INTERVAL_S)) {
        return 0;
    }
    int64_t sorder[STACK_SAMP];
    double sbuf[STACK_SAMP * 3];
    int64_t *order = sorder;
    double *buf = sbuf;
    if (cnt > STACK_SAMP) {
        order = (int64_t *)malloc(sizeof(int64_t) * cnt);
        buf = (double *)malloc(sizeof(double) * cnt * 3);
    }
    int fresh = 0;
    int64_t m = 0;
    for (int64_t r = 0; r < cnt; r++) {
        const double *row = samp + 6 * r;
        double t = row[0], v = row[1];
        if (!isfinite(t) || !isfinite(v)) {
            continue;
        }
        if (!(0.0 <= v && v <= MAX_SPEED_KMH)) {
            continue;
        }
        if (row[4] > MAX_PERCENT || row[5] > MAX_PERCENT) {
            continue;
        }
        int64_t k = m;
        while (k > 0 && samp[6 * order[k - 1]] > t) {
            order[k] = order[k - 1];
            k--;
        }
        order[k] = r;
        m++;
    }
    int64_t n = 0;
    for (int64_t k = 0; k < m; k++) {
        double t = samp[6 * order[k]];
        if (ta < t && t <= tb) {
            n++;
        }
    }
    if (n < 1) {
        n = 1;
    }
    *n_out = n;
    if (m == 0) {
        goto done;
    }
    double mina = INFINITY, minb = INFINITY;
    for (int64_t k = 0; k < m; k++) {
        double t = samp[6 * order[k]];
        double d = fabs(t - ta);
        if (d < mina) {
            mina = d;
        }
        d = fabs(t - tb);
        if (d < minb) {
            minb = d;
        }
    }
    if (mina > TEL_JOIN_S + EPS || minb > END_JOIN_S + EPS) {
        goto done;
    }
    for (int64_t k = 0; k + 1 < m; k++) {
        double a = samp[6 * order[k]], b = samp[6 * order[k + 1]];
        if (b - a > MAX_GAP_S + EPS && b > ta && a < tb) {
            goto done;
        }
    }
    int64_t start = 0;
    for (int64_t i = 1; i <= m; i++) {
        if (i < m && key_eq(samp + 6 * order[i], samp + 6 * order[start])) {
            continue;
        }
        const double *first = samp + 6 * order[start];
        const double *last = samp + 6 * order[i - 1];
        if (first[1] > 0 && last[0] - first[0] >= HELD_RUN_S - EPS && last[0] > ta && first[0] < tb) {
            goto done;
        }
        start = i;
    }
    double *ts = buf;
    double *vs = buf + m;
    for (int64_t k = 0; k < m; k++) {
        ts[k] = samp[6 * order[k]];
        vs[k] = samp[6 * order[k] + 1] / 3.6;
    }
    int64_t ni = 0;
    for (int64_t k = 0; k < m; k++) {
        if (ts[k] > ta && ts[k] < tb) {
            ni++;
        }
    }
    double *g = (double *)malloc(sizeof(double) * (ni + 2) * 2 + sizeof(double) * (ni + 1));
    double *gv = g + ni + 2;
    double *terms = gv + ni + 2;
    g[0] = ta;
    int64_t q = 1;
    for (int64_t k = 0; k < m; k++) {
        if (ts[k] > ta && ts[k] < tb) {
            g[q++] = ts[k];
        }
    }
    g[ni + 1] = tb;
    for (int64_t k = 0; k < ni + 2; k++) {
        gv[k] = interp1(g[k], ts, vs, m);
    }
    for (int64_t k = 0; k < ni + 1; k++) {
        terms[k] = 0.5 * (gv[k + 1] + gv[k]) * (g[k + 1] - g[k]);
    }
    double total = pairwise(terms, ni + 1);
    free(g);
    *dist_out = total;
    fresh = 1;
done:
    if (cnt > STACK_SAMP) {
        free(order);
        free(buf);
    }
    return fresh;
}

void project_one(const double *pts, const double *seg_len, const double *station, const double *vt, int64_t n,
                 double length, int kind, double fx, double fy, double prev, double dt, double t_prev, double t,
                 const double *samp, int64_t sc, double *out)
{
    double g0 = (fx - pts[0]) * vt[0] + (fy - pts[1]) * vt[1];
    int64_t sidx[STACK_CAND];
    int64_t cnt = 0;
    double gk = g0;
    for (int64_t k = 0; k < n; k++) {
        int64_t kn = k + 1;
        double gn = kn == n ? g0 : (fx - pts[2 * kn]) * vt[2 * kn] + (fy - pts[2 * kn + 1]) * vt[2 * kn + 1];
        if (gk >= 0.0 && gn < 0.0) {
            if (cnt < STACK_CAND) {
                sidx[cnt] = k;
            }
            cnt++;
        }
        gk = gn;
    }
    if (cnt == 0) {
        int64_t best = 0;
        double bd = INFINITY;
        for (int64_t k = 0; k < n; k++) {
            double d = hypot(pts[2 * k] - fx, pts[2 * k + 1] - fy);
            if (isnan(d)) {
                best = k;
                break;
            }
            if (d < bd) {
                bd = d;
                best = k;
            }
        }
        int64_t i = best, j = (i + 1) % n;
        double sx = pts[2 * j] - pts[2 * i], sy = pts[2 * j + 1] - pts[2 * i + 1];
        double u = ((fx - pts[2 * i]) * sx + (fy - pts[2 * i + 1]) * sy) / (sx * sx + sy * sy);
        u = u < 0.0 ? 0.0 : (u > 1.0 ? 1.0 : u);
        double cx, cy, dx, dy;
        herm(pts, seg_len, vt, n, i, u, &cx, &cy, &dx, &dy);
        double nrm = hypot(dx, dy);
        double tx = dx / nrm, ty = dy / nrm;
        double vx = fx - cx, vy = fy - cy;
        out[0] = pymod(station[i] + u * seg_len[i], length);
        out[1] = tx * vy - ty * vx;
        out[2] = hypot(vx, vy);
        out[3] = u;
        out[4] = cx;
        out[5] = cy;
        out[6] = tx;
        out[7] = ty;
        out[8] = (double)i;
        out[9] = 0;
        out[10] = 0;
        out[11] = kind == 1 ? 2 : -1;
        return;
    }
    double sbuf[STACK_CAND * 7];
    unsigned char smask[STACK_CAND];
    int64_t *idx = sidx;
    double *buf = sbuf;
    unsigned char *mask = smask;
    int64_t q = 0;
    if (cnt > STACK_CAND) {
        idx = (int64_t *)malloc(sizeof(int64_t) * cnt);
        buf = (double *)malloc(sizeof(double) * cnt * 7);
        mask = (unsigned char *)malloc(cnt);
        gk = g0;
        for (int64_t k = 0; k < n; k++) {
            int64_t kn = k + 1;
            double gn = kn == n ? g0 : (fx - pts[2 * kn]) * vt[2 * kn] + (fy - pts[2 * kn + 1]) * vt[2 * kn + 1];
            if (gk >= 0.0 && gn < 0.0) {
                idx[q++] = k;
            }
            gk = gn;
        }
    }
    double *us = buf, *sts = buf + cnt, *dist = buf + 2 * cnt, *cxs = buf + 3 * cnt, *cys = buf + 4 * cnt;
    double *dxs = buf + 5 * cnt, *dys = buf + 6 * cnt;
    for (q = 0; q < cnt; q++) {
        int64_t i = idx[q];
        double u = solve(pts, seg_len, vt, n, fx, fy, i);
        double cx, cy, dx, dy;
        herm(pts, seg_len, vt, n, i, u, &cx, &cy, &dx, &dy);
        us[q] = u;
        cxs[q] = cx;
        cys[q] = cy;
        dxs[q] = dx;
        dys[q] = dy;
        dist[q] = hypot(fx - cx, fy - cy);
        sts[q] = pymod(station[i] + u * seg_len[i], length);
    }
    memset(mask, 0, (size_t)cnt);
    int use_mask = 0;
    int mode = -1;
    int64_t k;
    if (kind == 0) {
        if (isfinite(prev) && isfinite(dt) && dt > 0.0) {
            double limit = fmin(GATE_SPEED * dt, GATE_CAP);
            int anym = 0;
            for (q = 0; q < cnt; q++) {
                double d = wrapd(sts[q], prev, length);
                int ok = d >= -GATE_BACK * limit && d <= limit;
                mask[q] = (unsigned char)ok;
                anym |= ok;
            }
            use_mask = anym;
        }
        k = argmin_v(dist, mask, cnt, use_mask);
    } else {
        int64_t nearest = argmin_v(dist, mask, cnt, 0);
        k = nearest;
        mode = 2;
        if (!(cnt == 1 || !(isfinite(prev) && isfinite(t_prev) && isfinite(t)))) {
            double integ_d;
            int64_t integ_n;
            int fresh = integrate(samp, sc, t_prev, t, &integ_d, &integ_n);
            int done = 0;
            if (fresh) {
                double w = fmin(W_MAX, fmax(W_MIN_REL, W_MAX / sqrt((double)integ_n)));
                double h = fmax(W_MIN_M, w * integ_d);
                double rlo = fmax(-BACK_M, integ_d - h);
                double rhi = integ_d + h;
                int anym = 0;
                for (q = 0; q < cnt; q++) {
                    double d = wrapd(sts[q], prev, length);
                    int ok = d >= rlo - EPS && d <= rhi + EPS;
                    mask[q] = (unsigned char)ok;
                    anym |= ok;
                }
                if (mask[nearest]) {
                    k = nearest;
                    mode = 3;
                    done = 1;
                } else if (anym) {
                    k = argmin_v(dist, mask, cnt, 1);
                    mode = 4;
                    done = 1;
                }
            }
            if (!done) {
                mode = 6;
                k = nearest;
                if (t - t_prev <= WINDOW_FRESH_S + EPS) {
                    int anym = 0;
                    for (q = 0; q < cnt; q++) {
                        double d = wrapd(sts[q], prev, length);
                        int ok = d >= -WINDOW_BACK_M - EPS && d <= WINDOW_FWD_M + EPS;
                        mask[q] = (unsigned char)ok;
                        anym |= ok;
                    }
                    if (anym) {
                        k = argmin_v(dist, mask, cnt, 1);
                        mode = 5;
                    }
                }
            }
        }
    }
    double dx = dxs[k], dy = dys[k];
    double nrm = hypot(dx, dy);
    double tx = dx / nrm, ty = dy / nrm;
    double vx = fx - cxs[k], vy = fy - cys[k];
    out[0] = sts[k];
    out[1] = tx * vy - ty * vx;
    out[2] = dist[k];
    out[3] = us[k];
    out[4] = cxs[k];
    out[5] = cys[k];
    out[6] = tx;
    out[7] = ty;
    out[8] = (double)idx[k];
    out[9] = (double)cnt;
    out[10] = 1;
    out[11] = mode;
    if (cnt > STACK_CAND) {
        free(idx);
        free(buf);
        free(mask);
    }
}

typedef struct {
    int64_t k;
    double u, st, dist, cx, cy, dx, dy;
} LocCand;

static void loc_try(const double *pts, const double *seg_len, const double *station, const double *vt, int64_t n,
                    double length, double r, double fx, double fy, int64_t k, LocCand *c, int64_t *cnt)
{
    int64_t kn = (k + 1) % n;
    double gk = (fx - pts[2 * k]) * vt[2 * k] + (fy - pts[2 * k + 1]) * vt[2 * k + 1];
    double gn = (fx - pts[2 * kn]) * vt[2 * kn] + (fy - pts[2 * kn + 1]) * vt[2 * kn + 1];
    if (!(gk >= 0.0 && gn < 0.0)) {
        return;
    }
    double u = solve(pts, seg_len, vt, n, fx, fy, k);
    double cx, cy, dx, dy;
    herm(pts, seg_len, vt, n, k, u, &cx, &cy, &dx, &dy);
    double dist = hypot(fx - cx, fy - cy);
    if (!(dist <= r) || *cnt >= LOC_CAND) {
        return;
    }
    LocCand *p = &c[*cnt];
    p->k = k;
    p->u = u;
    p->st = pymod(station[k] + u * seg_len[k], length);
    p->dist = dist;
    p->cx = cx;
    p->cy = cy;
    p->dx = dx;
    p->dy = dy;
    (*cnt)++;
}

static int64_t loc_gather(const double *pts, const double *seg_len, const double *station, const double *vt,
                          int64_t n, double length, double gx0, double gy0, double cell, int64_t gnx, int64_t gny,
                          const int64_t *gstart, const int64_t *gitems, double reach, double r, double fx,
                          double fy, LocCand *c)
{
    int64_t cnt = 0;
    int64_t ix0 = (int64_t)floor((fx - reach - gx0) / cell), ix1 = (int64_t)floor((fx + reach - gx0) / cell);
    int64_t iy0 = (int64_t)floor((fy - reach - gy0) / cell), iy1 = (int64_t)floor((fy + reach - gy0) / cell);
    if (ix0 < 0) {
        ix0 = 0;
    }
    if (iy0 < 0) {
        iy0 = 0;
    }
    if (ix1 > gnx - 1) {
        ix1 = gnx - 1;
    }
    if (iy1 > gny - 1) {
        iy1 = gny - 1;
    }
    double reach2 = reach * reach;
    for (int64_t iy = iy0; iy <= iy1; iy++) {
        for (int64_t ix = ix0; ix <= ix1; ix++) {
            int64_t id = iy * gnx + ix;
            for (int64_t e = gstart[id]; e < gstart[id + 1]; e++) {
                int64_t v = gitems[e];
                double ax = pts[2 * v] - fx, ay = pts[2 * v + 1] - fy;
                if (ax * ax + ay * ay > reach2) {
                    continue;
                }
                loc_try(pts, seg_len, station, vt, n, length, r, fx, fy, v, c, &cnt);
                int64_t p = v == 0 ? n - 1 : v - 1;
                double bx = pts[2 * p] - fx, by = pts[2 * p + 1] - fy;
                if (bx * bx + by * by > reach2) {
                    loc_try(pts, seg_len, station, vt, n, length, r, fx, fy, p, c, &cnt);
                }
            }
        }
    }
    for (int64_t i = 1; i < cnt; i++) {
        LocCand x = c[i];
        int64_t j = i;
        while (j > 0 && c[j - 1].k > x.k) {
            c[j] = c[j - 1];
            j--;
        }
        c[j] = x;
    }
    return cnt;
}

static int64_t loc_select(const LocCand *c, int64_t cnt, double length, double prev, double dt, int *mode)
{
    if (cnt == 1) {
        *mode = 0;
        return 0;
    }
    if (!(isfinite(prev) && isfinite(dt) && dt > 0.0 && dt <= LOC_STALE_S)) {
        int64_t nearest = 0;
        for (int64_t q = 1; q < cnt; q++) {
            if (c[q].dist < c[nearest].dist) {
                nearest = q;
            }
        }
        *mode = 1;
        return nearest;
    }
    double rank[LOC_CAND], fwd[LOC_CAND];
    unsigned char alive[LOC_CAND], ok[LOC_CAND];
    for (int64_t q = 0; q < cnt; q++) {
        rank[q] = pymod(c[q].st - prev + LOC_BACK_M, length);
        fwd[q] = rank[q] - LOC_BACK_M;
        alive[q] = 1;
    }
    *mode = 2;
    int any = 0;
    for (int64_t q = 0; q < cnt; q++) {
        ok[q] = !(fwd[q] / dt > LOC_FAST_MS);
        any |= ok[q];
    }
    if (any) {
        memcpy(alive, ok, (size_t)cnt);
        *mode += 1;
    }
    if (dt > LOC_OUTAGE_S) {
        any = 0;
        for (int64_t q = 0; q < cnt; q++) {
            ok[q] = alive[q] && !(fwd[q] / dt < LOC_SLOW_MS);
            any |= ok[q];
        }
        if (any) {
            memcpy(alive, ok, (size_t)cnt);
            *mode += 2;
        }
    }
    int64_t best = -1;
    for (int64_t q = 0; q < cnt; q++) {
        if (alive[q] && (best < 0 || rank[q] < rank[best])) {
            best = q;
        }
    }
    return best;
}

void locate_one(const double *pts, const double *seg_len, const double *station, const double *vt, int64_t n,
                double length, double gx0, double gy0, double cell, int64_t gnx, int64_t gny,
                const int64_t *gstart, const int64_t *gitems, double margin, double fx, double fy, double prev,
                double dt, double *out)
{
    LocCand c[LOC_CAND];
    int64_t cnt = 0;
    int wide = 0;
    cnt = loc_gather(pts, seg_len, station, vt, n, length, gx0, gy0, cell, gnx, gny, gstart, gitems,
                     LOC_R1 + margin, LOC_R1, fx, fy, c);
    if (cnt == 0) {
        wide = 1;
        cnt = loc_gather(pts, seg_len, station, vt, n, length, gx0, gy0, cell, gnx, gny, gstart, gitems,
                         LOC_R2 + margin, LOC_R2, fx, fy, c);
    }
    if (cnt == 0) {
        for (int i = 0; i < OUT_N; i++) {
            out[i] = NAN;
        }
        out[9] = 0;
        out[10] = 0;
        out[11] = -1;
        return;
    }
    int mode = 0;
    int64_t k = loc_select(c, cnt, length, prev, dt, &mode);
    double nrm = hypot(c[k].dx, c[k].dy);
    double tx = c[k].dx / nrm, ty = c[k].dy / nrm;
    double vx = fx - c[k].cx, vy = fy - c[k].cy;
    out[0] = c[k].st;
    out[1] = tx * vy - ty * vx;
    out[2] = c[k].dist;
    out[3] = c[k].u;
    out[4] = c[k].cx;
    out[5] = c[k].cy;
    out[6] = tx;
    out[7] = ty;
    out[8] = (double)c[k].k;
    out[9] = (double)cnt;
    out[10] = 1;
    out[11] = mode + (wide ? 10 : 0);
}

void project_batch(const double *pts, const double *seg_len, const double *station, const double *vt, int64_t n,
                   double length, int64_t count, const int8_t *kind, const double *xy, const double *prev,
                   const double *dt, const double *t_prev, const double *t, const int64_t *soff,
                   const double *samp, double *out)
{
    for (int64_t r = 0; r < count; r++) {
        project_one(pts, seg_len, station, vt, n, length, kind[r], xy[2 * r], xy[2 * r + 1], prev[r], dt[r],
                    t_prev[r], t[r], samp + 6 * soff[r], soff[r + 1] - soff[r], out + OUT_N * r);
    }
}
