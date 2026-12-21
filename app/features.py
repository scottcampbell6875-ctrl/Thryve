"""Derived athlete-state features and how far each may reach into decisions.

policies/features.yaml gives each feature a status:
  information_only           shown in the athlete state, never used by a decision
  approved_for_development   may size gaps and judge blocks, never the daily safety limits
  approved_for_caution       may tighten today's limits by the bounded amount in its entry

No feature can loosen a limit. Shifts are computed when the snapshot is built, so every assessment sees the
same ones.

ILLUSTRATIVE approvals. A real approval names the validation study and the expert who signed it.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from statistics import mean, pstdev
from typing import Any, Literal

from pydantic import BaseModel

from .baselines import joined
from .history import ObservationLog

TREND_WINDOW = timedelta(days=28)
CUSUM_K = 0.5          # slack, in robust spreads
CUSUM_H = 4.0          # alarm level, in robust spreads
CUSUM_MIN = 8          # earlier readings needed before shifts are looked for
CUSUM_CAP = 3.0        # one extreme reading adds at most this much, so it alone can never look like a shift
CUSUM_RUN = 3          # a shift needs at least this many readings


class ChangePoint(BaseModel):
    since: datetime
    direction: Literal["up", "down"]
    readings: int
    statement: str


def daily(log: ObservationLog, metric: str, now: datetime) -> list[tuple[datetime, float]]:
    """The last good numeric reading of each day in the trend window, oldest first."""
    days: dict[Any, tuple[datetime, float]] = {}
    for o in log.newest_first(metric, now):
        if now - o.observed_at > TREND_WINDOW:
            break
        if o.quality == "good" and isinstance(o.value, int | float) and not isinstance(o.value, bool):
            days.setdefault(o.observed_at.date(), (o.observed_at, float(o.value)))
    return sorted(days.values())


def shift_size(series: list[tuple[datetime, float]], point: ChangePoint) -> float:
    """How far the readings since the shift began sit from those before it, in the reading's own unit."""
    before = [v for t, v in series if t < point.since]
    after = [v for t, v in series if t >= point.since]
    return abs(mean(after) - mean(before)) if before and after else 0.0


def cusum(series: list[tuple[datetime, float]], unit: str = "") -> ChangePoint | None:
    """A sustained shift away from the athlete's usual level, and when it began. The reference comes from
    readings before the most recent week, so a shift cannot hide itself by moving the reference.
    """
    if len(series) < CUSUM_MIN:
        return None
    cut = series[-1][0] - timedelta(days=7)
    reference = [v for t, v in series if t < cut] or [v for _, v in series[:-3]]
    if len(reference) < 5:
        return None
    # Uses the reference period's mean and standard deviation. MAD collapses to zero when most days read the
    # same, which would make normal variation look like a shift.
    level = mean(reference)
    whole = all(float(v).is_integer() for _, v in series)
    spread = max(pstdev(reference), 0.5 if whole else 0.0, abs(level) * 0.03, 1e-9)
    up = down = 0.0
    up_start = down_start = None
    for i, (t, v) in enumerate(series):
        z = max(-CUSUM_CAP, min(CUSUM_CAP, (v - level) / spread))
        up, down = max(0.0, up + z - CUSUM_K), max(0.0, down - z - CUSUM_K)
        up_start = (up_start if up_start is not None else i) if up > 0 else None
        down_start = (down_start if down_start is not None else i) if down > 0 else None
    for score, start, direction in ((up, up_start, "up"), (down, down_start, "down")):
        if score >= CUSUM_H and start is not None and len(series) - start >= CUSUM_RUN:
            since = series[start][0]
            n = len(series) - start
            now_level = mean(v for _, v in series[start:])

            return ChangePoint(since=since, direction=direction, readings=n,
                               statement=f"{'Higher' if direction == 'up' else 'Lower'} than before since {since:%B} {since.day}: "
                                         f"{joined(_one(now_level), unit)} on average over {n} reading{'s' if n > 1 else ''}, "
                                         f"against {joined(_one(level), unit)} earlier. A run of days, not one unusual day.")
    return None


def _one(x: float) -> str:
    return f"{x:.1f}".rstrip("0").rstrip(".")
