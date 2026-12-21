"""Sensor fusion: what to do when sources disagree about the same thing.

Each reading gets a reliability R = Q x T x P x C x H x M:
    Q  measurement quality, times the device's own score when it sends one
    T  freshness: halves every half of the metric's time-to-live
    P  provenance: verified, connected source, or typed in by a person
    C  calibration as reported by the device; unknown counts for less
    H  the source's recent share of good-quality readings for this metric
    M  how directly it measures the thing: direct, related or subjective

A conflict in a safety-critical group stays unresolved: the cautious reading and its limits stand and a person
is asked to look. Other groups are settled by reliability, and only for the athlete-state estimate.

ILLUSTRATIVE: the factors in policies/fusion.yaml must be calibrated against real data.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from .baselines import joined
from .history import ObservationLog
from .models import Conflict, Observation, Snapshot, SourceReading
from .policy import FusionPolicy, Phenomenon, Policy
from .trust import CHANNELS, INTEGRATION, SELF_ENTERED, VERIFIED, trust

DERIVED_FROM = {"vertical_jump_change_pct": "vertical_jump_in"}  # a derived value takes its provenance from its input
PROVENANCE = {VERIFIED: "verified", INTEGRATION: "connected", SELF_ENTERED: "self_entered"}
FROM_DEVICES = {"device", "camera_service"}


def conflicts(snapshot: Snapshot, log: ObservationLog, policy: Policy) -> list[Conflict]:
    if policy.fusion is None:
        return []
    found = []
    for group in policy.fusion.phenomena:
        readings = [r for m in group.members if (r := _reading(snapshot, log, policy, policy.fusion, m.metric, group))]
        usable = [r for r in readings if r.reliability >= policy.fusion.min_reliability]
        worried, calm = [r for r in usable if r.concern], [r for r in usable if not r.concern]
        if worried and calm:
            found.append(_settle(group, readings, worried, calm))
    return found


def _settle(group: Phenomenon, readings: list[SourceReading], worried: list[SourceReading], calm: list[SourceReading]) -> Conflict:
    top = max(worried, key=lambda r: r.reliability)
    if group.safety_critical:
        others = "; ".join(_say(r) for r in calm)
        outcome = (f"The cautious reading stands: {_say(top)}. It disagrees with {others}, which "
                   f"{'looks' if len(calm) == 1 else 'look'} normal. Every limit the cautious reading causes stays in the "
                   "plan until a qualified person has looked. A warning is never averaged away.")
        return Conflict(phenomenon=group.id, title=group.title, safety_critical=True, status="unresolved", outcome=outcome,
                        readings=readings)
    best = max([*worried, *calm], key=lambda r: (r.reliability, r.concern))  # a tie goes to the cautious side
    other = max(calm if best.concern else worried, key=lambda r: r.reliability)
    outcome = (f"Weighted toward {_say(best)} over {_say(other)}, the more reliable source, for the athlete-state "
               "estimate. Today's rules still see both readings, and can "
               "only add limits.")
    return Conflict(phenomenon=group.id, title=group.title, safety_critical=False, status="resolved", outcome=outcome,
                    readings=readings)


def _reading(snapshot: Snapshot, log: ObservationLog, policy: Policy, fusion: FusionPolicy, metric: str,
             group: Phenomenon) -> SourceReading | None:
    reading = snapshot.readings.get(metric)
    if reading is None:
        return None
    member = next(m for m in group.members if m.metric == metric)
    base = DERIVED_FROM.get(metric, metric)
    row = _row(log, snapshot.readings.get(base), base, snapshot.as_of)
    if row is None:
        return None
    spec = policy.metrics[base]
    ttl = spec.ttl_hours if spec.ttl_hours is not None else 24 * 14
    age = max(0.0, (snapshot.as_of - row.observed_at).total_seconds() / 3600)
    device = CHANNELS.get(row.source) in FROM_DEVICES
    factors = {
        "Q": fusion.quality[row.quality] * (row.signal_quality if row.signal_quality is not None else 1.0),
        "T": 0.5 ** (age / (ttl / 2)),
        "P": fusion.provenance[PROVENANCE[trust(row)]],
        "C": (1.0 if row.calibrated else 0.5 if row.calibrated is False else fusion.calibration_unknown) if device else 1.0,
        "H": _track_record(log, row, snapshot.as_of, fusion.history_days),
        "M": fusion.measures[member.measures],
    }
    reliability = 1.0
    for value in factors.values():
        reliability *= value
    return SourceReading(metric=metric, label=reading.label, value=reading.value, unit=reading.unit or "", source=row.source, observed_at=row.observed_at,
                         concern=member.concern.holds({metric: reading.value}), reliability=round(reliability, 2),
                         factors={k: round(v, 2) for k, v in factors.items()})


def _row(log: ObservationLog, reading, metric: str, as_of: datetime) -> Observation | None:
    """The stored observation behind a standing reading."""
    if reading is None:
        return None
    return next((o for o in log.newest_first(metric, as_of) if o.observed_at == reading.observed_at
                 and o.source == reading.source and o.value == reading.value), None)


def _track_record(log: ObservationLog, row: Observation, as_of: datetime, days: int) -> float:
    since = as_of - timedelta(days=days)
    mine = [o for o in log.newest_first(row.metric, as_of) if o.source == row.source and o.observed_at >= since]
    if len(mine) < 3:
        return 0.8  # too short a record to judge either way
    return round(sum(o.quality == "good" for o in mine) / len(mine), 2)


def _source(source: str) -> str:
    return {"daily_checkin": "daily check-in"}.get(source, source.replace("_", " "))


def _say(r: SourceReading) -> str:
    """"Left/right loading asymmetry 17% (pressure wearable, reliability 0.84)"."""
    number = isinstance(r.value, int | float) and not isinstance(r.value, bool)
    said = f"{r.label} {joined(f'{r.value:g}', r.unit)}" if number else f"{r.label}: {r.value}"
    return f"{said} ({_source(r.source)}, reliability {r.reliability:.2f})"
