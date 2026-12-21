"""The development loop: gap, training block, re-test, response, adaptation.

The daily engine decides what happens today. This module tracks whether training is working and what
should change. It reads the same observation log, never overrides a daily limit, and reports change
during a block without claiming the block caused it.
"""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

from .assessment import assess
from .coordinator import NOT_APPLICABLE
from .engine import SYSTEM, Engine
from .errors import NotAllowed
from .history import ObservationLog
from .models import Assessment, Athlete, Exercise, Record, Snapshot, SourceEvent, Strict
from .prescription import Session, StopRule, open_block, stops
from .policy import Policy, Protocol, Unfair, _read
from .priorities import TestResult, disputed, focus, judge, targets
from .profile import GAME_LENGTH, build_snapshot

ADAPTABLE = {"minutes": "Session length (min)", "rpe": "Effort (/10)", "sessions_per_week": "Sessions a week",
             "min_hours_between": "Hours between sessions"}
Choice = Literal["continue", "progress", "modify", "retire"]
Verdict = Literal["improved", "no_clear_change", "declined", "inconclusive"]
# Kept apart on purpose: no evidence, too little training to judge, a change smaller than the test can
# measure, and an apparent response or decline. None of them claims the block caused anything.
ResponseKind = Literal["insufficient_evidence", "poor_adherence", "within_measurement_error", "apparent_response",
                       "apparent_decline"]
CAUTION: list[Choice] = ["retire", "modify", "continue", "progress"]  # most to least cautious




# ---- Policy -----------------------------------------------------------------------

class BlockParams(Strict):
    """The parts of a block that adaptation may change, always inside the block's approved bounds."""
    minutes: int
    rpe: int
    sessions_per_week: int
    min_hours_between: int
    variation: int = 0  # which approved exercise selection: 0 is the block's own list


class Bounds(Strict):
    """Expert-approved ranges. Adaptation never leaves them; reaching one asks for an expert review instead."""
    minutes: tuple[int, int]
    rpe: tuple[int, int]
    sessions_per_week: tuple[int, int]
    min_hours_between: tuple[int, int]


class Adjustment(Strict):
    """How the next round of a block changes after a review, for one kind of result."""
    kind: str  # a ResponseKind, or "modify" for an athlete choosing to modify after a clear response
    minutes: int = 0
    rpe: int = 0
    sessions_per_week: int = 0
    min_hours_between: int = 0
    next_variation: bool = False
    say: str


class InterventionSpec(Strict):
    id: str
    title: str
    metric: str
    what: str
    why: str
    weeks: int
    sessions_per_week: int
    component: str
    session_option: str
    high_load: bool
    minutes: int                   # the block's own session, which the daily engine runs in place of the generic one
    rpe: int
    min_hours_between: int         # spacing between two sessions of this block
    exercises: list[Exercise]
    stop_when: list[StopRule]      # checked by the engine on every plan; any one pauses the block's session
    progress_to: str | None = None
    modify_to: str | None = None
    bounds: Bounds | None = None             # None: the policy's default range around the block's own values
    variations: list[list[Exercise]] = []    # other approved exercise selections for the same block

    @property
    def sessions(self) -> int:
        return self.weeks * self.sessions_per_week

    def params(self) -> BlockParams:
        return BlockParams(minutes=self.minutes, rpe=self.rpe, sessions_per_week=self.sessions_per_week,
                           min_hours_between=self.min_hours_between)

    def with_params(self, p: BlockParams | None) -> "InterventionSpec":
        """The block as adapted: its own values replaced by the adapted ones."""
        if p is None:
            return self
        exercises = self.variations[p.variation - 1] if 0 < p.variation <= len(self.variations) else self.exercises
        return self.model_copy(update={"minutes": p.minutes, "rpe": p.rpe, "sessions_per_week": p.sessions_per_week,
                                       "min_hours_between": p.min_hours_between, "exercises": exercises})


class AdaptationRule(Strict):
    verdict: Verdict
    decision: Choice
    say: str
    target_met: bool | None = None
    cause: str | None = None


class SeasonRule(Strict):
    in_season_ahead_days: int
    in_season_behind_days: int
    preseason_ahead_days: int
    postseason_behind_days: int


class DefaultBounds(Strict):
    """Offsets from a block's own values, used when the block does not state its own bounds."""
    minutes: tuple[int, int]
    rpe: tuple[int, int]
    sessions_per_week: tuple[int, int]
    min_hours_between: tuple[int, int]


class DevelopmentPolicy(Strict):
    protocols: list[Protocol]
    not_comparable_when: list[Unfair]
    interventions: list[InterventionSpec]
    min_adherence: float
    adaptation: list[AdaptationRule]
    season: SeasonRule
    adjustments: list[Adjustment] = []
    default_bounds: DefaultBounds | None = None
    review_grace_days: int = 7   # after a block's planned end, its session runs this long before it must be reviewed

    def bounds(self, spec: InterventionSpec) -> Bounds:
        if spec.bounds:
            return spec.bounds
        d, own = self.default_bounds, spec.params()
        if d is None:
            return Bounds(**{k: (getattr(own, k), getattr(own, k)) for k in Bounds.model_fields})
        return Bounds(**{k: (max(1, getattr(own, k) + getattr(d, k)[0]), getattr(own, k) + getattr(d, k)[1])
                         for k in Bounds.model_fields})

    def protocol(self, metric: str) -> Protocol:
        return next(p for p in self.protocols if p.metric == metric)

    def intervention(self, spec_id: str) -> InterventionSpec:
        for spec in self.interventions:
            if spec.id == spec_id:
                return spec
        raise KeyError(spec_id)


def load_development(root: Path, policy: Policy) -> DevelopmentPolicy:
    dev = DevelopmentPolicy(**_read(root / "protocols.yaml"), **_read(root / "interventions.yaml"))
    metrics = {p.metric for p in dev.protocols}
    ids = {i.id for i in dev.interventions}
    if unknown := metrics - policy.metrics.keys():
        raise ValueError(f"protocols use unknown metrics: {sorted(unknown)}")
    for spec in dev.interventions:
        if spec.metric not in metrics:
            raise ValueError(f"intervention {spec.id} has no protocol for {spec.metric}")
        if unknown := {spec.progress_to, spec.modify_to} - ids - {None}:
            raise ValueError(f"intervention {spec.id} points to unknown blocks: {sorted(unknown)}")
        if unknown := {r.signal for r in spec.stop_when} - {s.id for s in policy.signals} - {None}:
            raise ValueError(f"intervention {spec.id} stops on unknown signals: {sorted(unknown)}")
        if not spec.stop_when or not spec.exercises:
            raise ValueError(f"intervention {spec.id} needs exercises and at least one stop rule")
        own, bounds = spec.params(), dev.bounds(spec)
        for name in Bounds.model_fields:
            low, high = getattr(bounds, name)
            if not low <= getattr(own, name) <= high:
                raise ValueError(f"intervention {spec.id}: {name} is outside its own bounds")
    for verdict in ("improved", "no_clear_change", "declined", "inconclusive"):
        if not any(r.verdict == verdict and r.target_met is None and r.cause is None for r in dev.adaptation):
            raise ValueError(f"adaptation needs a catch-all row for {verdict}")
    return dev


# ---- Results -----------------------------------------------------------------------

class Gap(Strict):
    metric: str
    title: str
    unit: str
    goals: list[str]
    current: float | None
    target: float
    size: float | None            # distance to the target, in test units
    size_in_errors: float | None  # the same distance as a multiple of the test's error, so tests can be ranked together
    evidence: list[str]
    unknown: list[str]
    confidence: Literal["High", "Moderate", "Low"]
    suggestion: InterventionSpec | None
    blockers: list[str]


class Adherence(Strict):
    done: int
    planned: int
    total: int
    held: int      # days the daily engine removed the session for safety
    unrecorded: int
    share: float
    load_planned: int = 0  # illustrative load units the block called for so far
    load_done: int = 0     # what the recorded sessions actually carried, from the plan each one came from


class Response(Strict):
    verdict: Verdict
    final: bool
    before: TestResult | None
    after: TestResult | None
    change: float | None
    cause: str | None
    confidence: Literal["High", "Moderate", "Low"]
    statement: str
    confounders: list[str]
    set_aside: list[TestResult]
    kind: ResponseKind = "insufficient_evidence"
    probability_real: float | None = None  # chance the true change has this sign, given the test's measurement error


class Advice(Strict):
    decision: Choice
    say: str
    options: list[Choice]
    next_block: str | None
    adjustments: list[str] = []                   # how the next round would change if the block is modified
    next_params: BlockParams | None = None
    expert_review: str | None = None              # why a qualified person should look before the next round


class Block(Strict):
    id: str
    spec: InterventionSpec
    status: Literal["active", "ready_for_review", "closed"]
    start: datetime
    planned_end: datetime
    target: float | None
    adherence: Adherence
    response: Response
    advice: Advice | None
    daily_status: str
    adjustments: list[str] = []   # how this round differs from the block's own values, and why


class Learning(Strict):
    """One gap, block, response and decision. The evidence a future model would be judged against."""

    block_id: str
    title: str
    metric: str
    unit: str
    start: datetime
    decided_at: datetime
    target: float | None
    done: int
    planned: int
    response: Response
    decision: Choice
    next_block: str | None
    next_params: BlockParams | None = None  # the adapted values the next round starts with
    adjustments: list[str] = []


class Season(Strict):
    mode: Literal["in_season", "preseason", "postseason", "offseason", "unavailable"]
    reason: str
    set_by: Literal["schedule", "athlete"]


class DevelopmentView(BaseModel):
    as_of: datetime
    season: Season
    protocols: list[Protocol]
    targets: dict[str, float]
    tests: list[TestResult]
    gaps: list[Gap]
    not_measured: list[str]
    blocks: list[Block]
    learning: list[Learning]


# ---- The loop ----------------------------------------------------------------------

class Development:
    def __init__(self, engine: Engine, policy: DevelopmentPolicy):
        self.engine = engine
        self.store = engine.store
        self.policy = policy
        engine.sessions = self.session  # the daily engine runs the open block's own session, inside its limits
        engine.development_rules = lambda: self.policy
        engine.development_from = DevelopmentPolicy.model_validate

    def session(self, snapshot: Snapshot, assessment: Assessment, records: list[Record], log: ObservationLog,
                policy: Policy | None = None, development: DevelopmentPolicy | None = None) -> Session | None:
        """The open block's session for this moment: its prescription, its frequency, and any stop rule that holds.
        Depends only on what is passed in, and on the rules passed in (a replay passes the rules stored with the plan),
        so a replayed plan gets the same answer even after the prescriptions changed."""
        rules, daily = development or self.policy, policy or self.engine.policy
        record = open_block(records, snapshot.as_of)
        if record is None:
            return None
        spec = self._adapted(record, rules)

        def band_before(days: int) -> str:
            earlier = build_snapshot(snapshot.athlete, log, snapshot.as_of - timedelta(days=days), daily)
            return assess(earlier, daily).band

        stopped = stops(spec.stop_when, assessment, band_before)
        end = record.at + timedelta(weeks=spec.weeks)
        if snapshot.as_of > end + timedelta(days=rules.review_grace_days):
            # A block does not run on by default: past its end and the grace period, it waits for a decision.
            stopped.append(f"The block ended on {end:%B} {end.day} and is waiting for its review; review it to continue or change it")
        return Session(block_id=record.body["block_id"], block_title=spec.title, option_id=spec.session_option,
                       minutes=spec.minutes, rpe=spec.rpe, per_week=spec.sessions_per_week,
                       min_hours_between=spec.min_hours_between, exercises=spec.exercises, stopped=stopped)

    def _adapted(self, record: Record, rules: DevelopmentPolicy | None = None) -> InterventionSpec:
        """A block as it runs: its own values, or the adapted ones its record carries."""
        params = record.body.get("params")
        return (rules or self.policy).intervention(record.body["spec_id"]).with_params(BlockParams(**params) if params else None)

    def _context(self, athlete_id: str, as_of: datetime | None = None):
        athlete, clock = self.store.athlete(athlete_id)
        return athlete, self.store.observations(athlete_id), as_of or clock

    def _snapshot(self, athlete_id: str, as_of: datetime | None = None) -> Snapshot:
        athlete, log, now = self._context(athlete_id, as_of)
        return build_snapshot(athlete, log, now, self.engine.policy)

    def _now(self, athlete_id: str, as_of: datetime | None = None) -> datetime:
        return as_of or self.store.athlete(athlete_id)[1]

    def _records(self, athlete_id: str, kind: str, now: datetime):
        return [r for r in self.store.records(athlete_id, kind) if r.at <= now]

    # Measure ------------------------------------------------------------------------

    def tests(self, athlete_id: str, as_of: datetime | None = None) -> list[TestResult]:
        """Every result for a known protocol, oldest first, each judged for fair comparison."""
        athlete, log, now = self._context(athlete_id, as_of)
        return judge(athlete, log, now, disputed(self.store.records(athlete_id, "dispute")), self.engine.policy)

    def disputed(self, athlete_id: str) -> set[tuple[str, str]]:
        return disputed(self.store.records(athlete_id, "dispute"))

    # Identify the gap ------------------------------------------------------------------

    def targets(self, athlete_id: str) -> dict[str, float]:
        return {metric: goal.target for metric, goal in targets(self.store.records(athlete_id, "goal")).items()}

    def gaps(self, athlete_id: str) -> list[Gap]:
        now = self._now(athlete_id)
        tests = self.tests(athlete_id, now)
        learned = self.learning(athlete_id, now)
        gaps = []
        for metric, target in self.targets(athlete_id).items():
            p = self.policy.protocol(metric)
            fair = [t for t in tests if t.metric == metric and t.comparable]
            unfair = [t for t in tests if t.metric == metric and not t.comparable]
            evidence, unknown = [], []
            size = errors = suggestion = None
            confidence = "Low"
            if fair:
                last = fair[-1]
                size = max(0.0, p.gain(last.value, target))
                if size == 0:
                    continue
                errors = round(size / p.error, 1)
                suggestion = self._suggest(metric, learned)
                age = (now - last.observed_at).days
                evidence.append(f"{last.value:g} {p.unit} on {_day(last.observed_at)}, target {target:g} {p.unit}")
                evidence.append(f"{len(fair)} fair result{'s' if len(fair) > 1 else ''} with the same method")
                if size <= p.error:
                    evidence.append(f"The gap is no bigger than the {p.error:g} {p.unit} the test can vary by, so the "
                                    "target is close enough that one fair test could show it either way")
                if age > p.retest_days:
                    unknown.append(f"The last fair test is {age} days old")
                else:
                    confidence = "High" if len(fair) > 1 else "Moderate"
            else:
                unknown.append("No fair baseline yet")
            if unfair and (not fair or unfair[-1].observed_at > fair[-1].observed_at):
                t = unfair[-1]
                unknown.append(f"The {_day(t.observed_at)} result of {t.value:g} {p.unit} is not used: {_join(t.reasons)}")
            gaps.append(Gap(
                metric=metric, title=p.title, unit=p.unit, goals=p.goals, current=fair[-1].value if fair else None,
                target=target, size=size, size_in_errors=errors, evidence=evidence, unknown=unknown, confidence=confidence,
                suggestion=suggestion, blockers=self.blockers(athlete_id, suggestion.id) if suggestion else []))
        return sorted(gaps, key=lambda g: -(g.size_in_errors or 0))

    def _suggest(self, metric: str, learned: list[Learning]) -> InterventionSpec | None:
        """What the last decision pointed to, or the first block for this test."""
        last = next((e for e in reversed(learned) if e.metric == metric), None)
        if last and last.next_block:
            return self.policy.intervention(last.next_block)
        return next((i for i in self.policy.interventions if i.metric == metric), None)

    def not_measured(self, athlete_id: str) -> list[str]:
        athlete, _ = self.store.athlete(athlete_id)
        covered = {g for p in self.policy.protocols for g in p.goals}
        return [g for g in focus(athlete, self.store.records(athlete_id, "focus"), self.engine.policy.goals) if g not in covered]

    # Intervene ------------------------------------------------------------------------

    def blockers(self, athlete_id: str, spec_id: str, as_of: datetime | None = None) -> list[str]:
        """Why this block cannot start now. Empty means it can."""
        spec = self.policy.intervention(spec_id)
        now = self._now(athlete_id, as_of)
        reasons = []
        closed = {e.block_id for e in self.learning(athlete_id, now)}
        is_open = [r for r in self._records(athlete_id, "block", now) if r.body["block_id"] not in closed]
        if is_open:
            other = self.policy.intervention(is_open[0].body["spec_id"])
            if is_open[0].at + timedelta(weeks=other.weeks) <= now:
                reasons.append(f"{other.title} has ended: decide what comes after it first")
            else:
                reasons.append(f"{other.title} is still running, and one block at a time keeps the result readable")
        season = self.season(athlete_id, now)
        if spec.high_load and season.mode in ("in_season", "unavailable"):
            reasons.append(f"{season.reason}, so no new high-load block starts now")
        if spec.high_load and assess(self._snapshot(athlete_id, now), self.engine.policy).band == "protect":
            reasons.append("Today's readiness is Protect")
        return reasons

    def start(self, athlete_id: str, spec_id: str, actor: str, at: datetime | None = None) -> Block:
        """`at` back-dates simulated history. The same rules apply as of that time."""
        spec = self.policy.intervention(spec_id)
        with self.store.transaction():
            now = self._now(athlete_id, at)
            if reasons := self.blockers(athlete_id, spec_id, now):
                raise NotAllowed(". ".join(reasons) + ".")
            block_id = f"{spec.id}:{now:%Y-%m-%d}"
            if any(r.body["block_id"] == block_id for r in self.store.records(athlete_id, "block")):
                raise NotAllowed("This block was already started today.")
            body = {"block_id": block_id, "spec_id": spec.id, "target": self.targets(athlete_id).get(spec.metric)}
            last = next((e for e in reversed(self.learning(athlete_id, now)) if e.metric == spec.metric), None)
            if last and last.next_block == spec.id and last.next_params:  # the review adapted this round
                body |= {"params": last.next_params.model_dump(), "adjustments": last.adjustments}
            self.store.add_record(athlete_id, "block", now, actor, body)
            if at is None:  # the daily engine picks the sessions up as the athlete's training plan
                self._set_training_plan(athlete_id, f"{SYSTEM}plan:{block_id}", now, [spec.component, "skills"])
        return self.block(athlete_id, block_id, now)

    def _set_training_plan(self, athlete_id: str, event_id: str, now: datetime, components: list[str]) -> None:
        self.engine.record(athlete_id, SourceEvent(event_id=event_id, source="training_plan", observed_at=now,
                                                   payload={"components": components}))

    # Train ------------------------------------------------------------------------------

    def _adherence(self, athlete_id: str, spec: InterventionSpec, start: datetime, until: datetime) -> Adherence:
        end = start + timedelta(weeks=spec.weeks)
        state: dict[date, tuple[bool, int]] = {}
        for r in self._records(athlete_id, "task", min(until, end)):
            if r.at >= start and r.body["option_id"] == spec.session_option:
                state[r.at.date()] = (r.body["status"] == "done", self._load_of(athlete_id, r, spec))
        days = {d for d, (finished, _) in state.items() if finished}
        weeks = (until - start) / timedelta(days=7)
        planned = min(spec.sessions, int(weeks * spec.sessions_per_week))
        held = len(self._held_days(athlete_id, spec, start, min(until, end)) - days)
        return Adherence(done=len(days), planned=planned, total=spec.sessions, held=held,
                         unrecorded=max(0, planned - len(days) - held),
                         share=min(1.0, round(len(days) / planned, 2)) if planned else 0.0,
                         load_planned=planned * spec.minutes * spec.rpe,
                         load_done=sum(load for finished, load in state.values() if finished))

    def _load_of(self, athlete_id: str, task: Record, spec: InterventionSpec) -> int:
        """The load the finished session carried in the plan it came from; the block's own figure if none is known."""
        if version := task.body.get("plan_version"):
            plan = self.store.plan(athlete_id, version)
            if action := next((a for a in plan.actions if a.id == task.body.get("action_id")), None) if plan else None:
                return action.load
        return spec.minutes * spec.rpe

    def _held_days(self, athlete_id: str, spec: InterventionSpec, start: datetime, until: datetime) -> set[date]:
        last: dict[date, bool] = {}
        for plan in self.store.plans(athlete_id):
            if start <= plan.as_of <= until:
                last[plan.as_of.date()] = bool(self._held_reasons(plan, spec))
        return {d for d, held in last.items() if held}

    @staticmethod
    def _held_reasons(plan, spec: InterventionSpec) -> list[str]:
        return next((r.reasons for d in plan.decisions for r in d.rejected
                     if r.option_id == spec.session_option and r.reasons != [NOT_APPLICABLE]), [])

    # Re-measure and evaluate ---------------------------------------------------------------

    def _response(self, athlete_id: str, spec: InterventionSpec, start: datetime, now: datetime,
                  adherence: Adherence, tests: list[TestResult]) -> Response:
        p = self.policy.protocol(spec.metric)
        mine = [t for t in tests if t.metric == spec.metric]
        before = next((t for t in reversed(mine) if t.comparable and t.observed_at <= start), None)
        during = [t for t in mine if t.observed_at > start]
        after = next((t for t in reversed(during)
                      if t.comparable and t.observed_at >= start + timedelta(days=p.min_days)), None)
        end = start + timedelta(weeks=spec.weeks)
        if now >= end and after and after.observed_at < end:
            after = None  # a mid-block result cannot stand in for the final re-test
        change = round(after.value - before.value, 3) if before and after else None

        known = []
        games = sum(start <= g and g + GAME_LENGTH <= (after.observed_at if after else now)
                    for g in self._schedule(athlete_id, now))
        if games:
            known.append(f"{games} game{'s' if games > 1 else ''} in the same period")
        if adherence.held:
            known.append(f"{adherence.held} day{'s' if adherence.held > 1 else ''} held back by the daily plan")
        if adherence.unrecorded:
            known.append(f"{adherence.unrecorded} planned session{'s' if adherence.unrecorded > 1 else ''} not recorded")

        cause = None
        period = "during this block" if now >= end else "so far in this block"
        if change is None:
            verdict, cause = "inconclusive", "no_fair_test"
            statement = (f"There is no fair {'re-test' if before else 'baseline'} for {p.title.lower()} yet, "
                         "so no conclusion is drawn.")
        elif adherence.share < self.policy.min_adherence:
            verdict, cause = "inconclusive", "low_adherence"
            statement = (f"{p.title} changed by {change:+g} {p.unit}, but only {adherence.done} of {adherence.planned} planned "
                         "sessions were recorded. That is too few to judge the block.")
        else:
            gain = p.gain(before.value, after.value)
            if abs(gain) <= p.error:
                verdict = "no_clear_change"
                moved = f"changed by {change:+g} {p.unit}" if change else "has not changed"
                statement = (f"{p.title} {moved} {period}. The test itself can vary by {p.error:g} {p.unit}, "
                             "so this is not a clear change.")
            else:
                verdict = "improved" if gain > 0 else "declined"
                statement = (f"{p.title} changed by {change:+g} {p.unit} {period}, more than the {p.error:g} {p.unit} "
                             "the test can vary by. This does not prove that the block caused it.")
        confidence = "Low" if verdict == "inconclusive" else "High" if not known and abs(change) >= 2 * p.error else "Moderate"
        kind = {"no_fair_test": "insufficient_evidence", "low_adherence": "poor_adherence"}.get(cause) or {
            "no_clear_change": "within_measurement_error", "improved": "apparent_response", "declined": "apparent_decline"}[verdict]
        probability = None
        if change and verdict != "inconclusive":  # two tests, each with error p.error: the difference has error p.error x sqrt(2)
            gain = p.gain(before.value, after.value)
            probability = round(0.5 * (1 + math.erf(abs(gain) / (p.error * math.sqrt(2)) / math.sqrt(2))), 2)
        return Response(verdict=verdict, final=bool(after) and now >= end, before=before, after=after, change=change, cause=cause,
                        confidence=confidence, statement=statement, kind=kind, probability_real=probability,
                        confounders=[*known, "Growth, practice and other training are not separated out"],
                        set_aside=[t for t in during if not t.comparable])

    def _schedule(self, athlete_id: str, now: datetime) -> list[datetime]:
        games = self._snapshot(athlete_id, now).readings.get("games")
        return sorted(datetime.fromisoformat(g) for g in games.value) if games else []

    def played(self, athlete_id: str, now: datetime) -> list[datetime]:
        return [g for g in self._schedule(athlete_id, now) if g + GAME_LENGTH <= now]

    # Adapt --------------------------------------------------------------------------------

    def _advice(self, spec: InterventionSpec, current: BlockParams, response: Response, target: float | None,
                learned: list[Learning]) -> Advice:
        p = self.policy.protocol(spec.metric)
        met = bool(target is not None and response.after and p.gain(response.after.value, target) <= 0)
        rule = next(r for r in self.policy.adaptation if r.verdict == response.verdict
                    and r.target_met in (None, met) and r.cause in (None, response.cause))
        # The athlete may always choose something more cautious, never less.
        options = CAUTION[:CAUTION.index(rule.decision) + 1][::-1]
        adjustments, params, expert = [], None, None
        if "modify" in options and spec.modify_to == spec.id:  # the same block again, adapted
            params, adjustments, stuck = self._adapt(spec, current, response.kind)
            if stuck:
                expert = "This block cannot be adapted further inside its approved range. A qualified coach should review it."
        elif "modify" in options and spec.modify_to:
            other = self.policy.intervention(spec.modify_to)
            params, adjustments = other.params(), [f"Progression stage: {spec.title} becomes {other.title}"]
        earlier = [e for e in learned if e.metric == spec.metric]
        if response.kind == "apparent_decline" and earlier and earlier[-1].response.verdict == "declined":
            expert = ("Two blocks in a row for this test ended lower. A qualified coach should review training and recovery "
                      "before another round.")
        return Advice(decision=rule.decision, say=rule.say, options=options, next_block=self._next(spec, rule.decision),
                      adjustments=adjustments, next_params=params, expert_review=expert)

    def _adapt(self, spec: InterventionSpec, current: BlockParams, kind: str) -> tuple[BlockParams, list[str], bool]:
        """The next round's values for this kind of result, inside the block's approved bounds. The last value says
        whether every requested change was blocked by a bound, so adaptation has nowhere left to go."""
        row = next((a for a in self.policy.adjustments if a.kind == kind), None) or \
            next((a for a in self.policy.adjustments if a.kind == "modify"), None)
        if row is None:
            return current, [], True
        bounds, new, notes = self.policy.bounds(spec), current.model_copy(), [row.say]
        asked = moved = False
        for name, label in ADAPTABLE.items():
            delta = getattr(row, name)
            if not delta:
                continue
            asked = True
            low, high = getattr(bounds, name)
            old = getattr(current, name)
            value = min(high, max(low, old + delta))
            if value != old:
                moved = True
                setattr(new, name, value)
                notes.append(f"{label}: {old} to {value}")
            else:
                notes.append(f"{label} stays at {old}: already at the approved {'minimum' if delta < 0 else 'maximum'}")
        if row.next_variation:
            asked = True
            if spec.variations:
                moved = True
                new.variation = (current.variation + 1) % (len(spec.variations) + 1)
                notes.append("Exercise selection: the next approved set")
            else:
                notes.append("No other approved exercise selection exists for this block")
        return new, notes, asked and not moved

    @staticmethod
    def _next(spec: InterventionSpec, decision: Choice) -> str | None:
        return {"continue": spec.id, "progress": spec.progress_to or spec.id, "modify": spec.modify_to, "retire": None}[decision]

    def decide(self, athlete_id: str, block_id: str, decision: Choice, actor: str, at: datetime | None = None) -> Learning:
        """Close a block and append what was learned."""
        with self.store.transaction():
            now = self._now(athlete_id, at)
            block = self.block(athlete_id, block_id, now)
            if block.status == "closed":
                raise NotAllowed("This block is already closed.")
            # Stopping early is always allowed. Everything else waits for the review.
            if decision != "retire" and block.status != "ready_for_review":
                raise NotAllowed("This block can be reviewed once it has ended.")
            if block.advice and decision not in block.advice.options:
                raise NotAllowed(f"The evidence does not support choosing to {decision}.")
            params, adjustments = None, []
            if decision == "modify" and block.advice:
                params, adjustments = block.advice.next_params, block.advice.adjustments
            elif decision == "continue":  # the same round again keeps whatever it was adapted to
                params = block.spec.params()
            entry = Learning(
                block_id=block.id, title=block.spec.title, metric=block.spec.metric,
                unit=self.policy.protocol(block.spec.metric).unit, start=block.start, decided_at=now, target=block.target,
                done=block.adherence.done, planned=block.adherence.planned, response=block.response, decision=decision,
                next_block=self._next(block.spec, decision), next_params=params, adjustments=adjustments)
            self.store.add_record(athlete_id, "learning", now, actor, entry.model_dump(mode="json"))
            if at is None:
                self._set_training_plan(athlete_id, f"{SYSTEM}end:{block.id}", now, ["skills"])
        return entry

    def learning(self, athlete_id: str, as_of: datetime | None = None) -> list[Learning]:
        return [Learning.model_validate(r.body) for r in
                self._records(athlete_id, "learning", self._now(athlete_id, as_of))]

    # Views ---------------------------------------------------------------------------------

    def block(self, athlete_id: str, block_id: str, as_of: datetime | None = None) -> Block:
        for b in self.blocks(athlete_id, as_of):
            if b.id == block_id:
                return b
        raise KeyError(block_id)

    def blocks(self, athlete_id: str, as_of: datetime | None = None) -> list[Block]:
        """Newest first. A closed block reports the response recorded when it was closed."""
        now = self._now(athlete_id, as_of)
        closed = {entry.block_id: entry for entry in self.learning(athlete_id, now)}
        started = self._records(athlete_id, "block", now)
        tests = self.tests(athlete_id, now) if started else []
        blocks = []
        learned = list(closed.values())
        for record in started:
            own = self.policy.intervention(record.body["spec_id"])
            spec = self._adapted(record)
            done = closed.get(record.body["block_id"])
            until = done.decided_at if done else now
            end = record.at + timedelta(weeks=spec.weeks)
            adherence = self._adherence(athlete_id, spec, record.at, until)
            response = done.response if done else self._response(athlete_id, spec, record.at, until, adherence, tests)
            status = "closed" if done else "ready_for_review" if now >= end else "active"
            blocks.append(Block(
                id=record.body["block_id"], spec=spec, status=status, start=record.at, planned_end=end,
                target=record.body["target"], adherence=adherence, response=response,
                advice=self._advice(own, _params(spec, record), response, record.body["target"],
                                    [e for e in learned if e.decided_at <= record.at]) if status == "ready_for_review" else None,
                daily_status=self._daily_status(athlete_id, spec) if status == "active" else "",
                adjustments=record.body.get("adjustments", [])))
        return blocks[::-1]

    def _daily_status(self, athlete_id: str, spec: InterventionSpec) -> str:
        plan = self.store.plan(athlete_id)
        if plan and any(a.option_id == spec.session_option for a in plan.actions):
            return "Today's plan includes a session for this block."
        if any(c.action.option_id == spec.session_option for c in self.engine.completed_today(athlete_id, self._now(athlete_id))):
            return "Today's session for this block is done."
        if plan and (reasons := self._held_reasons(plan, spec)):
            return f"Held back today by the daily plan. {_join(reasons)}."
        return "No session for this block today."

    def season(self, athlete_id: str, as_of: datetime | None = None) -> Season:
        now = self._now(athlete_id, as_of)
        chosen = self._records(athlete_id, "season", now)
        if chosen and chosen[-1].body["mode"] != "auto":
            mode = chosen[-1].body["mode"]
            return Season(mode=mode, reason=f"You chose {SEASON_NAMES.get(mode, mode)}; the schedule no longer decides", set_by="athlete")
        rule = self.policy.season
        games = self._schedule(athlete_id, now)
        ahead = [(g.astimezone(now.tzinfo).date() - now.date()).days for g in games if g + GAME_LENGTH > now]  # the athlete's days
        behind = [(now.date() - g.astimezone(now.tzinfo).date()).days for g in games if g + GAME_LENGTH <= now]
        if ahead and ahead[0] <= rule.in_season_ahead_days:
            when = {0: "today", 1: "tomorrow"}.get(ahead[0], f"in {ahead[0]} days")
            return Season(mode="in_season", reason=f"The next game is {when}", set_by="schedule")
        if behind and behind[-1] <= rule.in_season_behind_days:
            return Season(mode="in_season", reason="A game was played in the last few days", set_by="schedule")
        if ahead and ahead[0] <= rule.preseason_ahead_days:
            return Season(mode="preseason", reason=f"The next game is in {ahead[0]} days", set_by="schedule")
        if behind and behind[-1] <= rule.postseason_behind_days:
            return Season(mode="postseason", reason=f"The last game was {behind[-1]} days ago", set_by="schedule")
        return Season(mode="offseason", reason="No games are close", set_by="schedule")

    def set_season(self, athlete_id: str, mode: str, actor: str) -> Season:
        """The athlete's own choice of season, or "auto" to follow the schedule again."""
        with self.store.transaction():
            self.store.add_record(athlete_id, "season", self.store.clock(athlete_id), actor, {"mode": mode})
        return self.season(athlete_id)

    def view(self, athlete_id: str) -> DevelopmentView:
        return DevelopmentView(
            as_of=self._now(athlete_id), season=self.season(athlete_id), protocols=self.policy.protocols,
            targets=self.targets(athlete_id), tests=self.tests(athlete_id), gaps=self.gaps(athlete_id),
            not_measured=self.not_measured(athlete_id), blocks=self.blocks(athlete_id),
            learning=self.learning(athlete_id)[::-1])


SEASON_NAMES = {"in_season": "in season", "preseason": "preseason", "postseason": "postseason", "offseason": "offseason",
                "unavailable": "unavailable or modified"}


def _params(spec: InterventionSpec, record: Record) -> BlockParams:
    """The values this round ran with, including which exercise selection."""
    return BlockParams(**record.body["params"]) if record.body.get("params") else spec.params()


def _day(moment: datetime) -> str:
    return f"{moment:%B} {moment.day}"


def _join(reasons: list[str]) -> str:
    return "; ".join(reasons)
