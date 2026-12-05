from __future__ import annotations

import numpy as np

DS_IN_M = 1.0
DS_GRID_M = 0.5


def resample_arc(P, ds):
    Q = np.vstack([P, P[:1]])
    seg = np.hypot(*np.diff(Q, axis=0).T)
    s = np.concatenate([[0.0], np.cumsum(seg)])
    L = s[-1]
    n = max(8, round(float(L) / ds))
    t = np.arange(n) * (L / n)
    return np.column_stack([np.interp(t, s, Q[:, 0]), np.interp(t, s, Q[:, 1])])
