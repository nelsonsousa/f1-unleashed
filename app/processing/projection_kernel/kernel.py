import itertools
import logging
from pathlib import Path

import numpy as np

from .build import default_path

logger = logging.getLogger(__name__)

OUT_N = 12
MODE_NAMES = {-1: "GATE", 2: "NEAREST", 3: "NEAREST_IN_REGION", 4: "INTEGRATED", 5: "WINDOW_A",
              6: "NEAREST_FALLBACK"}
_EMPTY = np.empty((0, 6))

_CDEF = """
void project_one(const double *pts, const double *seg_len, const double *station, const double *vt,
                 int64_t n, double length, int kind, double fx, double fy, double prev, double dt,
                 double t_prev, double t, const double *samp, int64_t sc, double *out);
void locate_one(const double *pts, const double *seg_len, const double *station, const double *vt, int64_t n,
                double length, double gx0, double gy0, double cell, int64_t gnx, int64_t gny,
                const int64_t *gstart, const int64_t *gitems, double margin, double fx, double fy, double prev,
                double dt, double *out);
"""


class KernelUnavailable(RuntimeError):
    pass


GRID_CELL_M = 50.0


class Geometry:
    def __init__(self, pts, seg_len, station, vt, length):
        self.pts = np.ascontiguousarray(pts, dtype=np.float64)
        self.seg_len = np.ascontiguousarray(seg_len, dtype=np.float64)
        self.station = np.ascontiguousarray(station, dtype=np.float64)
        self.vt = np.ascontiguousarray(vt, dtype=np.float64)
        self.n = int(len(self.pts))
        self.length = float(length)
        self.margin = 2.0 * float(self.seg_len.max())
        self.cell = GRID_CELL_M
        lo = self.pts.min(axis=0)
        self.gx0, self.gy0 = float(lo[0]), float(lo[1])
        cells = np.floor((self.pts - lo) / self.cell).astype(np.int64)
        self.gnx, self.gny = int(cells[:, 0].max()) + 1, int(cells[:, 1].max()) + 1
        ids = cells[:, 1] * self.gnx + cells[:, 0]
        self.gitems = np.ascontiguousarray(np.argsort(ids, kind="stable"), dtype=np.int64)
        counts = np.bincount(ids, minlength=self.gnx * self.gny)
        self.gstart = np.ascontiguousarray(np.concatenate([[0], np.cumsum(counts)]), dtype=np.int64)

    @classmethod
    def from_projector(cls, proj):
        return cls(proj.pts, proj.seg_len, proj.station, proj.vertex_tangent, proj.length)


def samples_array(samples):
    if not samples:
        return _EMPTY
    return np.array(list(itertools.chain.from_iterable(samples)), dtype=np.float64).reshape(-1, 6)


class Backend:
    name = "c"

    def __init__(self, path):
        import cffi
        self.path = Path(path)
        self.ffi = cffi.FFI()
        self.ffi.cdef(_CDEF)
        self.lib = self.ffi.dlopen(str(self.path))

    def bind(self, geom):
        ffi, lib = self.ffi, self.lib
        pts = ffi.from_buffer("double[]", geom.pts)
        sl = ffi.from_buffer("double[]", geom.seg_len)
        st = ffi.from_buffer("double[]", geom.station)
        vt = ffi.from_buffer("double[]", geom.vt)
        n, length = geom.n, geom.length
        fn = lib.project_one
        from_buffer = ffi.from_buffer
        null = ffi.NULL

        def one(kind, fx, fy, prev, dt, t_prev, t, samp, out):
            m = len(samp)
            fn(pts, sl, st, vt, n, length, kind, fx, fy, prev, dt, t_prev, t,
               from_buffer("double[]", samp) if m else null, m, from_buffer("double[]", out))

        gs = ffi.from_buffer("int64_t[]", geom.gstart)
        gi = ffi.from_buffer("int64_t[]", geom.gitems)
        loc = lib.locate_one
        gx0, gy0, cell, gnx, gny, margin = geom.gx0, geom.gy0, geom.cell, geom.gnx, geom.gny, geom.margin

        def locate(fx, fy, prev, dt, out):
            loc(pts, sl, st, vt, n, length, gx0, gy0, cell, gnx, gny, gs, gi, margin, fx, fy, prev, dt,
                from_buffer("double[]", out))

        one.locate = locate
        return one


def _self_test(backend):
    pts = np.array([[0.0, 0.0], [10.0, 0.0], [10.0, 10.0], [0.0, 10.0]])
    geom = Geometry(pts, np.full(4, 10.0), np.arange(4) * 10.0,
                    np.array([[1, -1], [1, 1], [-1, 1], [-1, -1]]) / 2 ** 0.5, 40.0)
    out = np.empty(OUT_N)
    bound = backend.bind(geom)
    bound(0, 5.0, 1.0, np.nan, np.nan, np.nan, np.nan, _EMPTY, out)
    if not np.isfinite(out[0]) or not 0.0 <= out[0] <= 40.0:
        raise KernelUnavailable(f"self-test returned station {out[0]}")
    bound.locate(5.0, 1.0, np.nan, np.nan, out)
    if not np.isfinite(out[0]) or not 0.0 <= out[0] <= 40.0 or out[10] < 0.5:
        raise KernelUnavailable(f"locate self-test returned station {out[0]}")
    bound.locate(500.0, 500.0, np.nan, np.nan, out)
    if out[10] > 0.5 or np.isfinite(out[0]):
        raise KernelUnavailable("locate self-test accepted a point far from the track")


_LOADED = {}


def load(path=None, refresh=False):
    path = Path(path) if path else default_path()
    key = str(path)
    if not refresh and key in _LOADED:
        return _LOADED[key]
    try:
        backend = Backend(path)
        _self_test(backend)
    except KernelUnavailable:
        raise
    except Exception as exc:
        raise KernelUnavailable(f"{type(exc).__name__}: {exc}") from exc
    _LOADED[key] = backend
    return backend


class FastProjector:
    def __init__(self, backend, geom):
        self.backend = backend
        self.geom = geom
        self.one = backend.bind(geom)

    @staticmethod
    def _projection(cls, o):
        v = o.tolist()
        return cls(v[0], o[4:6], o[6:8], v[1], v[2], int(v[8]), v[3], int(v[9]), v[10] > 0.5), v

    def project(self, cls, xy, prev, dt):
        o = np.empty(OUT_N)
        self.one(0, float(xy[0]), float(xy[1]), np.nan if prev is None else prev, np.nan if dt is None else dt,
                 np.nan, np.nan, _EMPTY, o)
        return self._projection(cls, o)[0]

    def locate(self, cls, xy, prev, dt):
        o = np.empty(OUT_N)
        self.one.locate(float(xy[0]), float(xy[1]), np.nan if prev is None else prev, np.nan if dt is None else dt, o)
        if o[10] < 0.5:
            nan = float("nan")
            return cls(nan, np.full(2, nan), np.full(2, nan), nan, nan, -1, nan, 0, False)
        return self._projection(cls, o)[0]

    def project_with_samples(self, cls, sel_cls, xy, prev, t_prev, t, samples):
        o = np.empty(OUT_N)
        self.one(1, float(xy[0]), float(xy[1]), np.nan if prev is None else prev, np.nan,
                 np.nan if t_prev is None else t_prev, np.nan if t is None else t, samples_array(samples), o)
        res, v = self._projection(cls, o)
        return res, sel_cls(None, MODE_NAMES[int(v[11])], None, None, "")
