"""Personal baselines: what is usual for this athlete, and whether today's reading is unusual.

Information only. Shown next to the plan, never used to change it. A learned estimate may only add caution,
and only once qualified people approve that use.

Typical value is the median of recent weeks; spread is the MAD scaled to match a standard deviation, and never
below the test's typical error. A reading is unusual when it is more than THRESHOLD spreads from the median
and there are at least MIN_READINGS earlier readings.

ILLUSTRATIVE: window, threshold and minimum history are not validated.
"""
from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timedelta
from statistics import median
from typing import Literal

from pydantic import BaseModel

from .models import Observation
from .policy import Policy

WINDOW = timedelta(days=42)
MIN_READINGS = 5
THRESHOLD = 2.5      # robust z-score
MAD_TO_SD = 1.4826   # makes the median absolute deviation comparable to a standard deviation
FLOOR_SHARE = 0.03   # a spread of at least 3% of the typical value, when no measurement error is known

Status = Literal["usual", "unusually_high", "unusually_low", "not_enough_history"]


class PersonalRange(BaseModel):
    metric: str
    label: str
    unit: str
    latest: float
    latest_at: datetime
    typical: float | None    # the median of the earlier readings
    low: float | None        # the usual range: typical +/- 2 spreads
    high: float | None
    readings: int            # how many earlier readings the estimate rests on
    score: float | None      # how many spreads from typical; the sign says above or below
    status: Status
    statement: str
    detail: str = ""         # the statement without the reading itself, for a screen that already shows it


def personal_ranges(log: Iterable[Observation], as_of: datetime, policy: Policy, errors: dict[str, float],
                    hidden: set[str] = frozenset()) -> list[PersonalRange]:
    """One range per numeric metric that has a current reading. `errors` holds each test's typical measurement error;
    `hidden` lists metrics this reader may not see."""
    by_metric: dict[str, list[Observation]] = {}
    for o in log:
        spec = policy.metrics.get(o.metric)
        if (spec is None or o.metric in hidden or o.quality != "good" or o.observed_at > as_of
                or isinstance(o.value, bool) or not isinstance(o.value, int | float)):
            continue
        by_metric.setdefault(o.metric, []).append(o)
    ranges = []
    for metric, rows in sorted(by_metric.items()):
        rows.sort(key=lambda o: o.observed_at)
        latest = rows[-1]
        spec = policy.metrics[metric]
        if spec.ttl_hours is not None and as_of - latest.observed_at > timedelta(hours=spec.ttl_hours):
            continue  # only a current reading is compared; an old one has nothing to say about today
        earlier = [float(o.value) for o in rows[:-1] if latest.observed_at - WINDOW <= o.observed_at]
        ranges.append(_range(metric, spec.label, spec.unit or "", float(latest.value), latest.observed_at, earlier,
                             errors.get(metric)))
    return ranges


def _range(metric: str, label: str, unit: str, latest: float, at: datetime, earlier: list[float],
           error: float | None) -> PersonalRange:
    shown = joined(_fmt(latest), unit)
    if len(earlier) < MIN_READINGS:
        have = ("This is the first reading, so there is nothing to compare it with yet" if not earlier else
                f"{MIN_READINGS} earlier readings from the last 6 weeks are needed to say what is usual for you, and there "
                f"{'is' if len(earlier) == 1 else 'are'} {len(earlier)}")
        return PersonalRange(metric=metric, label=label, unit=unit, latest=latest, latest_at=at, typical=None, low=None,
                             high=None, readings=len(earlier), score=None, status="not_enough_history",
                             statement=f"{label}: {shown}. {have}.", detail=f"{have}.")
    typical = median(earlier)
    step = 0.5 if all(x.is_integer() for x in [*earlier, latest]) else 0.0  # a whole-number scale cannot vary by less
    spread = max(MAD_TO_SD * median(abs(x - typical) for x in earlier), error or 0.0, abs(typical) * FLOOR_SHARE, step, 1e-9)
    score = round((latest - typical) / spread, 1)
    status: Status = "unusually_high" if score >= THRESHOLD else "unusually_low" if score <= -THRESHOLD else "usual"
    # Shown to the precision the reading itself has: "6.5 to 9.5 h", not "6.52 to 9.48 h".
    digits = 2 if abs(typical) < 10 and not step and spread < 0.5 else 1
    low, high = round(typical - 2 * spread, digits), round(typical + 2 * spread, digits)
    usual = f"usually {_fmt(low)} to {joined(_fmt(high), unit)}"
    words = {"usual": "within your usual range", "unusually_high": "unusually high for you",
             "unusually_low": "unusually low for you"}[status]
    return PersonalRange(metric=metric, label=label, unit=unit, latest=latest, latest_at=at, typical=round(typical, 2),
                         low=low, high=high, readings=len(earlier), score=score, status=status,
                         statement=f"{label}: {shown} is {words} ({usual}, from {len(earlier)} readings).",
                         detail=f"Today's reading is {words}.")


def joined(value: str, unit: str) -> str:
    """8/10, 17%, 8.5 h: a value with its unit, as a person would write it."""
    return f"{value}{unit}" if unit.startswith("/") or unit == "%" else f"{value} {unit}".strip()


def _fmt(x: float) -> str:
    return f"{x:.2f}".rstrip("0").rstrip(".")
