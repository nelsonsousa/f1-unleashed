"""Dp reckoner."""

from datetime import datetime
from typing import NamedTuple, Optional
import logging

logger = logging.getLogger(__name__)

MIN_CAL_N = 30
CAL_DDP_MIN = 0.001
CAL_DDP_MAX = 10.0
CAL_CARDATA_DT_MAX_S = 5.0
CAL_LOG_AT_N = 400

EST_THRESHOLD_S = 1.0

SAFE_MAX_DT_S = 3600.0


class AdvanceResult(NamedTuple):
    dp: Optional[float]
    ddp: Optional[float]
    dt: float
    calibrated: bool


class DpReckoner:
    def __init__(self) -> None:
        self._C: Optional[float] = None
        self._cal_dp_sum: float = 0.0
        self._cal_sv_sum: float = 0.0
        self._cal_n: int = 0
        self._cal_prev_dp: dict[str, float] = {}
        self._cal_car_ts: dict[str, datetime] = {}

        self._dp: dict[str, float] = {}
        self._ts: dict[str, datetime] = {}

        self._real_dp: dict[str, float] = {}
        self._real_ts: dict[str, datetime] = {}

    @property
    def C(self) -> Optional[float]:
        return self._C

    @property
    def calibrated(self) -> bool:
        return self._C is not None and self._cal_n >= MIN_CAL_N

    def is_seeded(self, num: str) -> bool:
        return num in self._ts

    def current_dp(self, num: str) -> Optional[float]:
        return self._dp.get(num)

    def dp_snapshot(self) -> dict[str, float]:
        return dict(self._dp)

    def observe_real_position(
        self, num: str, dp: float, clock_time: datetime,
        refresh_real_anchor: bool = True,
    ) -> None:
        prev_dp = self._cal_prev_dp.get(num)
        if prev_dp is not None:
            ddp = (dp - prev_dp) % 100.0
            if CAL_DDP_MIN < ddp < CAL_DDP_MAX:
                self._cal_dp_sum += ddp
                self._cal_n += 1
                if self._cal_sv_sum > 0:
                    self._C = self._cal_dp_sum / self._cal_sv_sum
                    if self._cal_n == CAL_LOG_AT_N:
                        logger.info(
                            f"[recon] calibrated C={self._C:.5f} dp%/(kph·s) "
                            f"(~0.0083 expected for a 3.3 km lap)"
                        )
        self._cal_prev_dp[num] = dp
        self._dp[num] = dp
        self._ts[num] = clock_time
        if refresh_real_anchor:
            self._real_dp[num] = dp
            self._real_ts[num] = clock_time

    def last_known_dp(self, num: str) -> Optional[float]:
        return self._real_dp.get(num)

    def ms_since_last_known(self, num: str, clock_time: datetime) -> Optional[float]:
        ts = self._real_ts.get(num)
        if ts is None:
            return None
        return (clock_time - ts).total_seconds() * 1000.0

    def advance(self, num: str, speed: float, clock_time: datetime) -> AdvanceResult:
        prev_car_ts = self._cal_car_ts.get(num)
        self._cal_car_ts[num] = clock_time
        if prev_car_ts is not None:
            dtc = (clock_time - prev_car_ts).total_seconds()
            if 0 < dtc < CAL_CARDATA_DT_MAX_S:
                self._cal_sv_sum += speed * dtc

        last_ts = self._ts.get(num)
        if last_ts is None:
            return AdvanceResult(dp=None, ddp=None, dt=0.0, calibrated=self.calibrated)

        dt = (clock_time - last_ts).total_seconds()
        self._ts[num] = clock_time
        if dt <= 0:
            return AdvanceResult(dp=None, ddp=None, dt=max(dt, 0.0), calibrated=self.calibrated)

        dt = min(dt, SAFE_MAX_DT_S)
        if not self.calibrated:
            return AdvanceResult(dp=None, ddp=None, dt=dt, calibrated=False)

        ddp = self._C * speed * dt
        new_dp = (self._dp.get(num, 0.0) + ddp) % 100.0
        self._dp[num] = new_dp
        return AdvanceResult(dp=new_dp, ddp=ddp, dt=dt, calibrated=True)

    def set_dp(self, num: str, dp: float) -> None:
        self._dp[num] = dp % 100.0
