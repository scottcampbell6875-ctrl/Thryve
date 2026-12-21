"""The athlete state: a per-domain model of the athlete, derived from the history.

For each domain it keeps the current reading, the trend, an estimate with its uncertainty, the personal
baseline and any shift, unresolved safety signals and conflicts, and a confidence for each conclusion.

Methods:
  - Kalman filter (1-D local level) for tests: a result is ability plus the protocol's measurement error.
  - EWMA for daily self-reports such as sleep and fatigue.
  - Median and MAD (app/baselines.py) for what is usual.
  - Two-sided CUSUM with capped contributions: one bad night is unusual, a run of them is a shift.

The same history always gives the same state. It is information only; the plan comes from the rules.

ILLUSTRATIVE: process noise, smoothing and thresholds need validation on real athletes.
"""
from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timedelta
from statistics import mean, pstdev
from typing import Any, Literal

from pydantic import BaseModel

from .assessment import assess
from .baselines import PersonalRange, joined, personal_ranges
from .features import TREND_WINDOW, ChangePoint, cusum, daily as _daily  # noqa: F401  (re-exported)
from .history import ObservationLog
from .models import Basis, Conflict, Record, Snapshot
from .policy import Policy
from .priorities import TestResult
from .profile import GAME_LENGTH

DOMAINS: dict[str, tuple[str, list[str]]] = {
    "physical": ("Physical", ["vertical_jump_in", "sprint_10yd_s", "shuttle_5_10_5_s", "first_step_accel_change_pct",
                              "loading_asymmetry_pct", "camera_asymmetry_pct", "ground_contact_time"]),
    "recovery": ("Recovery", ["sleep_hours", "fatigue", "legs_feel", "lower_body_load", "pain_report"]),
    "psychological": ("Psychological", ["recruiting_stress"]),
    "nutrition": ("Nutrition", ["breakfast", "hydration"]),
    "skill": ("Skill", ["shooting_under_fatigue"]),
}
EWMA_DAYS = 7          # smoothing span for daily reports
DRIFT_SHARE = 0.5      # Kalman process noise: ability may drift by this share of the test error per week
PRIVATE_WORD = "Private"
# Readings whose one word does not say enough on its own.
CHOICE_WORDS = {
    ("ground_contact_time", "baseline"): "Feet leave the ground as quickly as usual.",
    ("ground_contact_time", "increased"): "Feet stay on the ground longer than usual, which often goes with tired legs.",
}


class Estimate(BaseModel):
    metric: str
    label: str
    unit: str = ""
    observed: Any = None
    observed_at: datetime | None = None
    source: str | None = None
    status: Literal["current", "expired", "missing", "never_measured"]
    trend: float | None = None                 # EWMA of daily values
    direction: Literal["above_usual", "below_usual", "near_usual"] | None = None   # the trend against the usual level
    usual: PersonalRange | None = None
    estimate: float | None = None              # the underlying condition, when a model estimates it
    uncertainty: float | None = None           # one standard deviation
    method: str = "Latest reading"
    summary: str = ""                          # what the numbers above mean, in one plain sentence
    change_point: ChangePoint | None = None
    confidence: Literal["High", "Moderate", "Low"] = "Low"


class Domain(BaseModel):
    id: str
    title: str
    confidence: Literal["High", "Moderate", "Low"]
    estimates: list[Estimate]


class TrainingLoad(BaseModel):
    acute_7d: int                 # load units finished in the last 7 days
    chronic_weekly: float         # weekly average over the last 28 days
    ratio: float | None           # acute / chronic, shown as information only
    sessions_7d: int
    statement: str


class Competition(BaseModel):
    next_game: datetime | None
    hours_to_next_game: float | None
    games_next_7d: int
    last_game: datetime | None
    statement: str


class Risk(BaseModel):
    kind: Literal["signal", "held_from_expired", "needs_person", "conflict"]
    text: str


class FeatureStatus(BaseModel):
    id: str
    kind: str
    status: str
    evidence: str
    acting: bool     # an approved feature that is tightening today's limits


class AthleteState(BaseModel):
    athlete_id: str
    # Identity of the computed state. Time passing can change the state without new data, so the revision
    # is a hash of everything computed below. Writes send it back in If-Match.
    revision: str
    data_revision: int            # observations + records the state rests on; only grows
    event_sequence: int           # the athlete's latest domain event
    policy_version: str
    evaluated_at: datetime
    valid_until: datetime | None  # when this state changes even if no new data arrives: a reading expires or a game starts
    basis: Basis
    as_of: datetime
    band: str
    confidence: Literal["High", "Moderate", "Low"]
    domains: list[Domain]
    training: TrainingLoad
    competition: Competition
    unresolved_risks: list[Risk]
    conflicts: list[Conflict]
    missing: list[str]
    methods: list[str]
    features: list[FeatureStatus] = []   # what each derived feature may decide, from policies/features.yaml


def build_state(snapshot: Snapshot, log: ObservationLog, records: list[Record], policy: Policy, tests: list[TestResult],
                loads: list[tuple[datetime, int]], hidden: set[str] = frozenset(), event_sequence: int = 0) -> AthleteState:
    """`tests`: every test result judged for fairness. `loads`: (when, load units) of each finished session.
    `hidden`: metrics this reader may not see in detail."""
    now = snapshot.as_of
    assessment = assess(snapshot, policy)
    errors = {p.metric: p.error for p in policy.protocols}
    usual = {r.metric: r for r in personal_ranges(log, now, policy, errors, hidden)}
    domains = []
    for domain_id, (title, metrics) in DOMAINS.items():
        estimates = [_estimate(m, snapshot, log, policy, tests, usual.get(m), m in hidden) for m in metrics if m in policy.metrics]
        estimates = [e for e in estimates if e.status != "never_measured" or policy.metrics[e.metric].expected]
        current = sum(e.status == "current" for e in estimates)
        share = current / len(estimates) if estimates else 0
        domains.append(Domain(id=domain_id, title=title, estimates=estimates,
                              confidence="High" if share >= 0.9 else "Moderate" if share >= 0.5 else "Low"))
    conflicts = snapshot.conflicts
    risks = [Risk(kind="signal", text=s.evidence if not s.private or not hidden else PRIVATE_WORD + " signal")
             for s in assessment.signals if s.severity == "high"]
    risks += [Risk(kind="held_from_expired", text=text) for text in assessment.unresolved]
    if assessment.needs_human:
        risks.append(Risk(kind="needs_person", text="A qualified person has been asked to look before high-impact work"))
    risks += [Risk(kind="conflict", text=f"{c.title}: sources disagree, and the cautious reading stands")
              for c in conflicts if c.status == "unresolved"]
    basis = Basis(observations=len(log), records=len(records))
    state = AthleteState(
        athlete_id=snapshot.athlete.id, revision="", data_revision=basis.observations + basis.records,
        event_sequence=event_sequence, policy_version=policy.version, evaluated_at=now, valid_until=valid_until(snapshot, policy),
        basis=basis, as_of=now,
        band=assessment.band, confidence=snapshot.confidence, domains=domains, training=_training(loads, now),
        competition=_competition(snapshot, now), unresolved_risks=risks, conflicts=conflicts,
        missing=[policy.metrics[m].label for m in snapshot.missing], methods=METHODS,
        features=[FeatureStatus(id=f.id, kind=f.kind, status=f.status, evidence=f.evidence,
                                acting=any(x.feature == f.id for x in snapshot.shifts)) for f in policy.features])
    state.revision = revision(state)
    return state


def revision(state: AthleteState) -> str:
    """A hash of the computed state, without the moment it was computed at: the same state computed a minute later
    keeps its revision, a state that changed because time passed gets a new one."""
    body = state.model_dump(mode="json", exclude={"revision", "evaluated_at", "as_of"})
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()[:16]


def valid_until(snapshot: Snapshot, policy: Policy) -> datetime | None:
    """The next moment the state changes on its own: a current reading expires, or a game starts or ends."""
    moments = [r.observed_at + timedelta(hours=policy.metrics[m].ttl_hours) for m, r in snapshot.readings.items()
               if m in policy.metrics and policy.metrics[m].ttl_hours is not None and r.observed_at is not None]
    moments += [g for g in snapshot.games] + [g + GAME_LENGTH for g in snapshot.games]
    later = [t for t in moments if t > snapshot.as_of]
    return min(later) if later else None


METHODS = [
    "Tests: a Kalman filter weighs each fair result against the protocol's measurement error, giving estimated ability ± 1 SD.",
    "Daily reports: an exponentially weighted average, with the last week weighted most, shows the recent level.",
    "Usual range: median and median absolute deviation of the last 6 weeks, robust to odd readings.",
    "Shifts: two-sided CUSUM against the athlete's own earlier level separates one unusual day from a sustained change.",
    "Disagreeing sources: reliability = quality x freshness x provenance x calibration x track record x directness. "
    "A safety warning is never averaged away.",
]


def _estimate(metric: str, snapshot: Snapshot, log: ObservationLog, policy: Policy, tests: list[TestResult],
              usual: PersonalRange | None, hidden: bool) -> Estimate:
    spec = policy.metrics[metric]
    base = dict(metric=metric, label=spec.label, unit=spec.unit or "")
    reading = snapshot.readings.get(metric)
    expired = snapshot.expired.get(metric)
    if hidden:
        status = "current" if reading else "expired" if expired else "missing"
        return Estimate(**base, observed=PRIVATE_WORD if reading or expired else None, status=status, method="Private")
    if reading is None and expired is None and next(log.newest_first(metric, snapshot.as_of), None) is None:
        return Estimate(**base, status="never_measured")
    shown = reading or expired
    protocol = next((p for p in policy.protocols if p.metric == metric), None)
    mine = [t for t in tests if t.metric == metric and t.observed_at <= snapshot.as_of] if protocol else []
    if mine and (shown is None or mine[-1].observed_at >= shown.observed_at):
        # A test is shown as the latest test, fair or not, so the value matches the test history.
        latest = mine[-1]
        fresh = spec.ttl_hours is None or snapshot.as_of - latest.observed_at <= timedelta(hours=spec.ttl_hours)
        return _test_estimate(Estimate(**base, observed=latest.value, observed_at=latest.observed_at, source="performance_test",
                                       status="current" if fresh else "expired", confidence="Moderate" if fresh else "Low"),
                              protocol, mine, snapshot.as_of)
    out = Estimate(**base, observed=shown.value if shown else None, observed_at=shown.observed_at if shown else None,
                   source=shown.source if shown else None, status="current" if reading else "expired" if expired else "missing",
                   usual=usual, confidence="Moderate" if reading else "Low")
    if protocol is not None:
        return _test_estimate(out, protocol, mine, snapshot.as_of)
    out.summary = CHOICE_WORDS.get((metric, out.observed), "")
    numbers = _daily(log, metric, snapshot.as_of)
    if len(numbers) >= 3:
        unit = spec.unit or ""
        out.trend = round(ewma([v for _, v in numbers]), 1)
        out.method = f"Exponentially weighted average of {len(numbers)} daily readings"
        out.summary = f"Recent level {joined(f'{out.trend:g}', unit)}, with the last week weighted most"
        ref = usual.typical if usual and usual.typical is not None else None
        spread = ((usual.high - usual.low) / 4) if usual and usual.high is not None else None
        if ref is not None and spread:
            gap = (out.trend - ref) / spread
            # The usual range is typical +/- 2 spreads, so "above usual" means the same here as on the range itself.
            out.direction = "above_usual" if gap > 2 else "below_usual" if gap < -2 else "near_usual"
            out.summary += {"above_usual": ", above", "below_usual": ", below", "near_usual": ", inside"}[out.direction]
            out.summary += f" your usual range of {_num(usual.low)} to {joined(_num(usual.high), unit)}"
        out.summary += "."
        out.change_point = cusum(numbers, spec.unit or "")
        out.confidence = "High" if reading and len(numbers) >= 14 else "Moderate" if reading else "Low"
    return out


def _test_estimate(out: Estimate, protocol, tests: list[TestResult], now: datetime) -> Estimate:
    """Ability from fair tests only. A test taken tired is shown, and said to be left out."""
    fair = [t for t in tests if t.comparable]
    unit = protocol.unit
    if fair:
        mean, sd = kalman([(t.observed_at, t.value) for t in fair], protocol.error, now)
        age = (now.date() - fair[-1].observed_at.astimezone(now.tzinfo).date()).days
        out.estimate, out.uncertainty = round(mean, 2), round(sd, 2)
        out.method = f"Kalman filter over {len(fair)} fair test{'s' if len(fair) > 1 else ''}, test error {protocol.error:g} {unit}"
        when = "today" if age == 0 else "yesterday" if age == 1 else f"{age} days ago"
        places = max(1, len(f"{protocol.error:g}".partition(".")[2]))   # as precise as the test, no more
        out.summary = (f"Estimated ability {mean:.{places}f} {unit}, give or take {sd:.{places}f} {unit}, from {len(fair)} fair "
                       f"test{'s' if len(fair) > 1 else ''}. The last fair test was {when}.")
        if age >= 14:
            out.summary += " Ability may have changed since, so the range is wider than right after a test."
        out.confidence = "High" if len(fair) >= 3 and sd <= protocol.error else "Moderate" if sd <= 2 * protocol.error else "Low"
    else:
        out.summary = "No fair test yet, so ability is not estimated."
    if tests and not tests[-1].comparable:
        t = tests[-1]
        out.summary += (f" The {t.observed_at:%B} {t.observed_at.day} result of {t.value:g} {unit} is left out, because the "
                        f"conditions were not fair: {'; '.join(t.reasons)}.")
    return out


def _num(x: float) -> str:
    """One decimal place, or two for small values such as sprint times."""
    return f"{x:.2f}".rstrip("0").rstrip(".") if abs(x) < 10 else f"{x:.1f}".rstrip("0").rstrip(".")


def kalman(results: list[tuple[datetime, float]], error: float, as_of: datetime | None = None) -> tuple[float, float]:
    """Local-level model: ability drifts slowly and each result is ability plus measurement error.
    Returns the estimate and its standard deviation at `as_of` (default: the last result). Old evidence gives a
    wider band.
    """
    r = error ** 2
    q_per_day = (DRIFT_SHARE * error) ** 2 / 7
    mean, var = results[0][1], r
    last = results[0][0]
    for when, value in results[1:]:
        var += q_per_day * max(0.0, (when - last).total_seconds() / 86400)   # predict: ability may have drifted
        gain = var / (var + r)                                              # update: trust the new result this much
        mean += gain * (value - mean)
        var *= 1 - gain
        last = when
    if as_of is not None and as_of > last:
        var += q_per_day * (as_of - last).total_seconds() / 86400
    return mean, math.sqrt(var)


def ewma(values: list[float], span: int = EWMA_DAYS) -> float:
    alpha = 2 / (span + 1)
    level = values[0]
    for v in values[1:]:
        level = alpha * v + (1 - alpha) * level
    return level


def _training(loads: list[tuple[datetime, int]], now: datetime) -> TrainingLoad:
    acute = sum(load for t, load in loads if now - timedelta(days=7) < t <= now)
    chronic = sum(load for t, load in loads if now - timedelta(days=28) < t <= now) / 4
    sessions = sum(1 for t, _ in loads if now - timedelta(days=7) < t <= now)
    ratio = round(acute / chronic, 2) if chronic else None
    if not loads:
        statement = "No finished training sessions are recorded yet."
    elif not sessions:
        statement = f"No training finished in the last 7 days. The weekly average over 4 weeks is {chronic:.0f} load units."
    else:
        statement = (f"{sessions} session{'s' if sessions != 1 else ''} and {acute} load units in the last 7 days, against a "
                     f"weekly average of {chronic:.0f} over 4 weeks.")
    if ratio is not None and acute:
        statement += (f" Ratio {ratio:g}. Shown as information only: how this ratio relates to injury is debated, "
                      "and no rule uses it.")
    return TrainingLoad(acute_7d=acute, chronic_weekly=round(chronic, 1), ratio=ratio, sessions_7d=sessions, statement=statement)


def _competition(snapshot: Snapshot, now: datetime) -> Competition:
    games = [datetime.fromisoformat(g) for g in snapshot.readings["games"].value] if "games" in snapshot.readings else []
    upcoming = [g for g in games if g + GAME_LENGTH > now]
    played = [g for g in games if g + GAME_LENGTH <= now]
    nxt = upcoming[0] if upcoming else None
    hours = round(max(0.0, (nxt - now).total_seconds() / 3600), 1) if nxt else None
    week = sum(g - now <= timedelta(days=7) for g in upcoming)
    if "games" not in snapshot.readings:
        statement = "No schedule has arrived, so the number of games is unknown, not zero."
    elif nxt:
        days = (nxt.astimezone(now.tzinfo).date() - now.date()).days
        soon = (f"in {hours:g} hours" if hours < 24 else "tomorrow" if days == 1 else f"in {days} days")
        statement = f"Next game {soon}; {week or 'no'} game{'s' if week != 1 else ''} in the next 7 days."
    else:
        statement = "No upcoming games on the schedule."
    return Competition(next_game=nxt, hours_to_next_game=hours, games_next_7d=week,
                       last_game=played[-1] if played else None, statement=statement)


def finished_loads(records: list[Record], plans, now: datetime, option_loads: dict[str, int] | None = None) -> list[tuple[datetime, int]]:
    """(when, load) for each session marked done, by its latest state. A task takes its load from its plan
    version; one without a plan (imported or logged by hand) uses the usual load from `option_loads`.
    """
    latest: dict[Any, Record] = {}
    for r in records:
        if r.kind == "task" and r.at <= now:
            key = r.body.get("action_id") if r.body.get("plan_version") else (r.at.date(), r.body.get("option_id"))
            latest[key] = r
    out = []
    for r in latest.values():
        if r.body["status"] != "done":
            continue
        if r.body.get("plan_version"):
            plan = plans(r.body["plan_version"])
            action = next((a for a in plan.actions if a.id == r.body.get("action_id")), None) if plan else None
            planned = action.load if action else 0
        else:
            planned = (option_loads or {}).get(r.body.get("option_id"), 0)
        load = r.body.get("actual_load") or planned  # a guided session records the effort it really took
        if planned and load:
            out.append((r.at, load))
    return sorted(out)

