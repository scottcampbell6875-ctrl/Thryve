"""Builds the shared athlete profile from the observation log, as of a point in time."""
from __future__ import annotations

from datetime import datetime, time, timedelta
from typing import Iterable

from .features import cusum, daily, shift_size
from .fusion import conflicts
from .history import ObservationLog
from .models import Athlete, Excluded, Observation, Reading, Shift, Snapshot
from .policy import Condition, MetricSpec, Policy
from .trust import HOLD_WITHOUT_EXPIRY, TRUST_WORDS, VERIFIED, trust

GAME_LENGTH = timedelta(minutes=90)  # illustrative


def build_snapshot(athlete: Athlete, log: ObservationLog | Iterable[Observation], as_of: datetime, policy: Policy) -> Snapshot:
    """`log` is in arrival order; a later arrival wins a tie on observation time."""
    if not isinstance(log, ObservationLog):
        log = ObservationLog(log)
    readings: dict[str, Reading] = {}
    missing: list[str] = []
    excluded: list[Excluded] = []
    expired: dict[str, Reading] = {}

    for name, spec in policy.metrics.items():
        baseline = next((o for o in log.newest_first(name, as_of, baseline=True) if o.quality == "good"), None)
        latest = next(log.newest_first(name, as_of), None)
        if latest and latest.quality == "low":
            excluded.append(Excluded(metric=name, label=spec.label, reason=f"Latest reading not used: {latest.quality_note}"))

        current = _standing(log, name, as_of, spec, excluded)
        if current and spec.ttl_hours is not None and as_of - current.observed_at > timedelta(hours=spec.ttl_hours):
            age = (as_of - current.observed_at).total_seconds() / 3600
            excluded.append(Excluded(metric=name, label=spec.label,
                                     reason=f"Out of date: {age:.0f} h old, limit is {spec.ttl_hours:g} h"))
            expired[name] = _reading(name, spec, current, baseline)
            current = None
        if current is None:
            if spec.expected:
                missing.append(name)
            continue
        readings[name] = _reading(name, spec, current, baseline)

    schedule = _schedule(log, as_of)
    if "games" in readings:
        readings["games"].value = [g.isoformat() for g in schedule]
    games = [g for g in schedule if g + GAME_LENGTH > as_of]  # in progress or upcoming
    _derive(readings, schedule, games, as_of, policy)

    expected = [n for n, s in policy.metrics.items() if s.expected]
    share = 1 - len(missing) / len(expected)
    snapshot = Snapshot(
        athlete=athlete, as_of=as_of, readings=readings, expired=expired, games=games, missing=missing, excluded=excluded,
        coverage=f"{len(expected) - len(missing)} of {len(expected)} expected readings are current",
        confidence="High" if share >= 0.9 else "Moderate" if share >= 0.6 else "Low",
    )
    # Fusion runs here, so every assessment (plan, development, Copilot, state) sees the same conflicts.
    snapshot.conflicts = conflicts(snapshot, log, policy)
    snapshot.shifts = approved_shifts(log, as_of, policy)
    return snapshot


def approved_shifts(log: ObservationLog, as_of: datetime, policy: Policy) -> list[Shift]:
    """Sustained changes, only for features approved to add caution (policies/features.yaml). Like a held
    signal, a shift keeps acting until newer readings end it.
    """
    out = []
    for f in policy.features:
        if f.status != "approved_for_caution" or f.kind != "shift":
            continue
        series = daily(log, f.metric, as_of)
        spec = policy.metrics.get(f.metric)
        point = cusum(series, (spec.unit or "") if spec else "")
        if point and point.direction == f.direction and shift_size(series, point) >= f.min_change:
            out.append(Shift(feature=f.id, metric=f.metric, direction=point.direction, since=point.since,
                             readings=point.readings, statement=point.statement))
    return out


def _standing(log: ObservationLog, name: str, as_of: datetime, spec: MetricSpec, excluded: list[Excluded]) -> Observation | None:
    """The newest good reading, unless a more trusted one still stands. A self-entered value cannot clear
    what a verified or connected source showed.
    """
    current = None
    hold = timedelta(hours=spec.ttl_hours) if spec.ttl_hours is not None else HOLD_WITHOUT_EXPIRY
    for o in log.newest_first(name, as_of):
        if o.quality != "good":
            continue
        if current is None:
            current = o
            if trust(o) == VERIFIED:
                break
        elif as_of - o.observed_at > hold:
            break
        elif trust(o) > trust(current):
            excluded.append(Excluded(metric=name, label=spec.label, reason=(
                f"A newer {TRUST_WORDS[trust(current)]} reading was not used: the {TRUST_WORDS[trust(o)]} reading "
                f"from {o.observed_at:%B} {o.observed_at.day} still stands")))
            current = o
            if trust(o) == VERIFIED:
                break
    return current


def _reading(name: str, spec: MetricSpec, row: Observation, baseline: Observation | None) -> Reading:
    return Reading(metric=name, label=spec.label, value=row.value, unit=spec.unit, kind=spec.kind, source=row.source,
                   observed_at=row.observed_at, baseline=baseline.value if baseline else None)


def _schedule(log: ObservationLog, as_of: datetime) -> list[datetime]:
    """Games in the latest schedule, plus any already started that a newer schedule left out. A list of
    upcoming games drops games already played, but the body still has to recover from them.
    """
    games: set[datetime] = set()
    replaced_at = None
    for row in log.newest_first("games", as_of):
        listed = [datetime.fromisoformat(g).astimezone(as_of.tzinfo) for g in row.value]
        games.update(g for g in listed if replaced_at is None or g < replaced_at)
        replaced_at = row.observed_at
    return sorted(games)


def next_review(snapshot: Snapshot, policy: Policy, rules: Iterable[Condition]) -> datetime:
    """When this snapshot next changes by itself: a reading expires, a game crosses a limit in `rules`, or the day ends."""
    now = snapshot.as_of
    rules = list(rules)
    before = {hours for rule in rules for hours in rule.values_for("hours_to_next_game")} | {12, 0}  # 12: the planning horizon
    after = {hours for rule in rules for hours in rule.values_for("hours_since_last_game")}
    minute = timedelta(minutes=1)  # hours are rounded, so step clearly past an inclusive limit
    moments = [datetime.combine(now.date() + timedelta(days=1), time(), now.tzinfo)]
    for name, reading in snapshot.readings.items():
        ttl = policy.metrics[name].ttl_hours if name in policy.metrics else None
        if ttl is not None:
            moments.append(reading.observed_at + timedelta(hours=ttl) + minute)
    for game in map(datetime.fromisoformat, snapshot.readings["games"].value if "games" in snapshot.readings else []):
        moments += [game - timedelta(hours=h) for h in before]
        moments += [game + GAME_LENGTH, *(game + GAME_LENGTH + timedelta(hours=h) + minute for h in after)]
    return min(m for m in moments if m > now)


def _derive(readings: dict[str, Reading], schedule: list[datetime], games: list[datetime], as_of: datetime, policy: Policy) -> None:
    def add(name: str, value: float) -> None:
        spec = policy.derived[name]
        readings[name] = Reading(metric=name, label=spec.label, value=value, unit=spec.unit, kind="system_derived", source="thryve")

    jump = readings.get("vertical_jump_in")
    if jump and jump.baseline:
        add("vertical_jump_change_pct", round((jump.value - jump.baseline) / jump.baseline * 100, 1))
    if games:
        add("hours_to_next_game", round(max(0.0, (games[0] - as_of).total_seconds() / 3600), 2))
    if finished := [g + GAME_LENGTH for g in schedule if g + GAME_LENGTH <= as_of]:
        add("hours_since_last_game", round((as_of - finished[-1]).total_seconds() / 3600, 2))
    if "games" in readings:  # with no schedule at all, the number of games is unknown, not zero
        add("games_next_12h", sum(g - as_of <= timedelta(hours=12) for g in games))
