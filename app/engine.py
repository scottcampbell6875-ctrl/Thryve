"""The pipeline: ingest, rebuild the profile, reassess, coordinate, version, explain the change.

Runs the same way for every input and knows nothing about demo scenarios.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from pydantic import BaseModel

from .access import Access, consent_status
from .adapters import InvalidPayload, normalize
from .assessment import assess
from .coaches import Coach, CoachRegistry, PolicyCoach
from .coordinator import DONE, NOT_APPLICABLE, Completed, Coordinator
from .history import ObservationLog
from .models import Assessment, Athlete, Basis, Change, EventResult, Plan, Record, Snapshot, SourceEvent, on_own_clock
from .policy import CoachSpec, Policy
from .prescription import Session
from .priorities import rank
from .profile import build_snapshot, next_review
from .store import Store
from .trust import CHANNELS
from .validator import rest_instead, validate

DISCLAIMER = ("Simulated data and illustrative rules. Not medical advice, a diagnosis or clearance to play. "
              "Decisions about pain, injury or participation belong to qualified people.")
SCHEDULER = "thryve"               # who the audit log names when no person asked
SYSTEM = "thryve:"                 # prefix of event ids the app makes itself; clients cannot use it
CLOCK_SKEW = timedelta(minutes=5)  # a device slightly ahead is not from the future
OLDEST = timedelta(days=5 * 365)
# Stored with every plan's rules, so a replay can tell whether the code that made it was the same.
ENGINE_VERSION = "2027.08-5"     # coordination, optimizer and validation code
FEATURES_VERSION = "2027.08-2"   # snapshot, fusion and athlete-state computations
SOLVERS = {"exact": "exact", "cpsat": "cp-sat", "ortools": "cp-sat"}


def solver_from_environment() -> str:
    """THRYVE_SOLVER=exact (default) or cpsat / cp-sat / ortools. An unknown value raises."""
    raw = os.getenv("THRYVE_SOLVER", "exact").strip().lower().replace("-", "").replace("_", "")
    if raw not in SOLVERS:
        raise ValueError(f"THRYVE_SOLVER must be exact or cpsat, not {os.getenv('THRYVE_SOLVER')!r}")
    return SOLVERS[raw]


SOLVER = solver_from_environment()

logger = logging.getLogger("thryve")


class IngestResult(BaseModel):
    events: list[EventResult]
    plan_changed: bool
    plan: Plan | None  # None only when no plan was ever made, for example while daily coaching is off


class Engine:
    def __init__(self, store: Store, policy: Policy, coaches: CoachRegistry):
        self.store = store
        self.policy = policy
        self.coaches = coaches
        self.access = Access(store)
        self._rules: tuple[tuple, str, str] | None = None
        # Set by the development loop: the open training block's session for a moment, or None. It is called with the
        # rules in force for the plan (today's, or those stored with a replayed plan).
        self.sessions: Callable[..., Session | None] | None = None
        # Set by the development loop: its rules, stored with every plan so a replay uses the prescriptions of then.
        self.development_rules: Callable[[], BaseModel] | None = None
        self.development_from: Callable[[dict], BaseModel] | None = None

    def register(self, athlete: Athlete, clock: datetime) -> None:
        with self.store.transaction():
            self.store.add_athlete(athlete, clock)

    def ingest(self, athlete_id: str, events: list[SourceEvent], as_of: datetime | None = None) -> IngestResult:
        """Record events, then re-evaluate once for the whole batch."""
        with self.store.transaction():
            athlete, clock = self.store.athlete(athlete_id)
            now = _local(as_of or clock, athlete, clock)
            results = [self._record(athlete_id, event, now) for event in events]
            self.store.set_clock(athlete_id, now)
            changed, plan = self._evaluate(athlete_id)
        return IngestResult(events=results, plan_changed=changed, plan=plan)

    def load_history(self, athlete_id: str, events: list[SourceEvent]) -> list[EventResult]:
        """Past events, without making a plan for each. The caller re-evaluates once everything is in."""
        clock = self.store.clock(athlete_id)
        return [self._record(athlete_id, event, clock) for event in events]

    def refresh(self, athlete_id: str) -> None:
        """After a change to goals, consent or tests. Does nothing while daily coaching is off."""
        if self.access.consented(athlete_id, "coaching"):
            self.reevaluate(athlete_id)

    def reevaluate(self, athlete_id: str) -> IngestResult:
        return self.ingest(athlete_id, [])

    def record(self, athlete_id: str, event: SourceEvent) -> IngestResult:
        """An event the app makes itself. A refusal is a bug, so it undoes the whole action instead of passing unseen."""
        with self.store.transaction():
            result = self.ingest(athlete_id, [event])
            if result.events[0].status == "rejected":
                raise RuntimeError(f"own event refused: {result.events[0].reason}")
        return result

    def tick(self, now: datetime) -> list[str]:
        """For a scheduler. Re-plans only athletes whose plan went out of date because time passed.

        Nobody is asking, so it checks consent itself and writes its own audit entries.
        """
        changed = []
        for athlete_id in self.store.due(now):
            try:
                with self.store.transaction():  # consent cannot be withdrawn between the check and the work
                    allowed = self.access.consented(athlete_id, "coaching")
                    self.store.add_audit(athlete_id, SCHEDULER, "system", "plan.refresh", allowed, "" if allowed else "Daily coaching is off.")
                    if not allowed:
                        self.store.set_review(athlete_id, None)  # not due again until consent returns
                    elif self.ingest(athlete_id, [], as_of=now).plan_changed:
                        changed.append(athlete_id)
            except Exception as exc:  # one broken record must not stop everyone else's plan
                logger.error("re-plan failed: %s", type(exc).__name__)
        return changed

    # Coaches -------------------------------------------------------------------------

    def coach_switches(self, athlete_id: str) -> dict[str, bool]:
        """Which coaches this athlete uses: the defaults, then the athlete's own choices."""
        return _switches(self.coaches, self.store.records(athlete_id))

    def set_coach(self, athlete_id: str, coach_id: str, enabled: bool, actor: str) -> IngestResult:
        self.coaches.get(coach_id)  # raises for an unknown coach
        with self.store.transaction():
            clock = self.store.clock(athlete_id)
            self.store.add_record(athlete_id, "coach", clock, actor, {"coach_id": coach_id, "enabled": enabled})
            return self.reevaluate(athlete_id)

    # Evaluation ----------------------------------------------------------------------

    def snapshot(self, athlete_id: str) -> Snapshot:
        athlete, clock = self.store.athlete(athlete_id)
        return build_snapshot(athlete, self.store.observations(athlete_id), clock, self.policy)

    def _record(self, athlete_id: str, event: SourceEvent, now: datetime) -> EventResult:
        previous = self.store.event(athlete_id, event.event_id)
        if previous:
            if previous == event:
                return EventResult(event_id=event.event_id, status="duplicate", reason="Already recorded")
            return self._reject(athlete_id, event, "event_id was already used for different content", now)
        if event.observed_at > now + CLOCK_SKEW:
            return self._reject(athlete_id, event, "observed_at is in the future", now)
        if event.observed_at < now - OLDEST:
            return self._reject(athlete_id, event, "observed_at is more than five years ago", now)
        try:  # the stored event keeps the device's own time
            observations = normalize(event.model_copy(update={"observed_at": min(event.observed_at, now)}), self.policy)
        except InvalidPayload as exc:
            return self._reject(athlete_id, event, str(exc), now)
        self.store.add_event(athlete_id, event, [o.model_copy(update={"recorded_at": now}) for o in observations])
        self.store.emit(athlete_id, "ObservationReceived", now, {
            "source_event": event.event_id, "metrics": sorted({o.metric for o in observations}),
            "low_quality": sorted({o.metric for o in observations if o.quality == "low"})},
            f"observation:{event.event_id}", source_id=event.source, source_type=CHANNELS.get(event.source, "unknown"),
            observed_at=event.observed_at)
        note = next((("Stored but not used: " if o.quality == "low" else "Stored: ") + o.quality_note
                     for o in observations if o.quality_note), "")
        return EventResult(event_id=event.event_id, status="accepted", reason=note)

    def _reject(self, athlete_id: str, event: SourceEvent, reason: str, now: datetime) -> EventResult:
        """Stamped with the time of the batch it arrived in, like accepted events, so the log stays in order."""
        self.store.add_rejected(athlete_id, event, reason)
        self.store.emit(athlete_id, "ObservationRejected", now, {"source_event": event.event_id, "reason": reason},
                        f"rejected:{event.event_id}:{hashlib.sha256(reason.encode()).hexdigest()[:12]}",
                        source_id=event.source, source_type=CHANNELS.get(event.source, "unknown"))
        return EventResult(event_id=event.event_id, status="rejected", reason=reason)

    def _evaluate(self, athlete_id: str) -> tuple[bool, Plan | None]:
        # Checked here, inside the caller's transaction, not only at the API: every path that makes a plan
        # (development, goals, tasks, the scheduler) passes through here.
        if not self.access.consented(athlete_id, "coaching"):
            self.store.set_review(athlete_id, None)  # not due again until consent returns
            return False, self.store.plan(athlete_id)
        snapshot = self.snapshot(athlete_id)
        records = self.store.records(athlete_id)
        plan = self._make(snapshot, self.policy, self.coaches, records, self.store.observations(athlete_id))
        switches = _switches(self.coaches, records)
        self.store.set_review(athlete_id, next_review(snapshot, self.policy, self._conditions(
            [c for c in self.coaches.all() if switches[c.spec.id]])))
        previous = self.store.plan(athlete_id)
        rules, body = self.rules()
        # Same plan under the same rules: nothing to save. Under new rules it is a new version, so the plan
        # always names the rules that made it.
        if previous and previous.content_hash == plan.content_hash and previous.rules == rules:
            return False, previous
        plan.version = previous.version + 1 if previous else 1
        plan.rules = rules
        plan.basis = Basis(observations=len(self.store.observations(athlete_id)), records=len(records))
        plan.changes = explain_changes(previous, plan) if previous else []
        self.store.save_rules(plan.rules, body)
        self.store.add_plan(plan)
        self._announce(previous, plan)
        return True, plan

    def _announce(self, previous: Plan | None, plan: Plan) -> None:
        """Domain events for what this plan changed, written in the same transaction as the plan (outbox)."""
        emit, a, v = self.store.emit, plan.assessment, plan.version
        at, who = plan.as_of, plan.athlete_id
        state = plan.basis.observations + plan.basis.records if plan.basis else None
        if previous:
            emit(who, "RecommendationInvalidated", at, {"version": previous.version, "replaced_by": v}, f"plan:{v}:invalidates")
        emit(who, "RecommendationGenerated", at, {"version": v, "band": a.band, "state_version": state, "rules": plan.rules,
                                                 "actions": len(plan.actions), "load_used": plan.load_used}, f"plan:{v}")
        emit(who, "AthleteStateUpdated", at, {"state_version": state, "band": a.band, "confidence": a.data_confidence},
             f"plan:{v}:state")
        before = previous.assessment if previous else None
        if before is None or before.band != a.band:
            emit(who, "ReadinessChanged", at, {"from": before.band if before else None, "to": a.band, "label": a.band_label},
                 f"plan:{v}:readiness")
        old = {s.id for s in before.signals} if before else set()
        for s in a.signals:
            if s.severity == "high" and s.id not in old:
                emit(who, "RiskDetected", at, {"signal": "private" if s.private else s.id,
                                               "evidence": None if s.private else s.evidence, "private": s.private},
                     f"plan:{v}:risk:{s.id}")
        if a.needs_human and not (before and before.needs_human):
            emit(who, "HumanReviewRequired", at, {"reviews": [r.audience for r in a.reviews]}, f"plan:{v}:review")
        if previous is None or [g.isoformat() for g in previous.games] != [g.isoformat() for g in plan.games]:
            emit(who, "ScheduleChanged", at, {"games": [g.isoformat() for g in plan.games]}, f"plan:{v}:schedule")
        known = {c.phenomenon for c in previous.conflicts} if previous else set()
        for c in plan.conflicts:
            if c.status == "unresolved" and c.phenomenon not in known:
                emit(who, "DataConflictDetected", at, {"phenomenon": c.phenomenon, "title": c.title,
                                                      "safety_critical": c.safety_critical}, f"plan:{v}:conflict:{c.phenomenon}")

    def _make(self, snapshot: Snapshot, policy: Policy, coaches: CoachRegistry, records: list[Record], log: ObservationLog,
              development: BaseModel | None = None) -> Plan:
        """The plan for one moment. Depends only on its inputs, so the same input gives the same plan.

        Order: the snapshot holds fused readings and conflicts, the assessment turns them into limits, coaches
        propose, the optimizer chooses, and the validator checks the result last.
        """
        switches = _switches(coaches, records)
        assessment = assess(snapshot, policy)
        # Development consent covers the training block: without it the daily plan does not run the block's session.
        history = next(c.active for c in consent_status(snapshot.athlete, records) if c.purpose == "development")
        session = self.sessions(snapshot, assessment, records, log, policy=policy, development=development) \
            if self.sessions and history else None
        active = [_with_session(c, session) for c in coaches.all() if switches[c.spec.id]]
        ranking = rank(snapshot, log, records, policy, history)
        completed = self._completed(snapshot.athlete.id, snapshot.as_of, records)
        recent = finished_sessions(records, snapshot.as_of)
        coordinator = Coordinator(snapshot, assessment, completed, ranking, recent, policy.optimizer, SOLVER)
        coordinator.resolve(active)
        plan = Plan(
            athlete_id=snapshot.athlete.id, version=1, as_of=snapshot.as_of,
            policy_version=policy.version, coaches=[c.spec.name for c in active],
            summary=_summary(assessment, policy), assessment=assessment,
            confidence=assessment.data_confidence, coverage=snapshot.coverage, load_used=coordinator.load_used,
            games=coordinator.timeline.games, actions=coordinator.actions, decisions=coordinator.decisions,
            unassigned=_unassigned(assessment, coaches, switches), changes=[], content_hash="", disclaimer=DISCLAIMER,
            priorities=coordinator.priorities, optimization=coordinator.optimization,
        )
        if session:
            for action in plan.actions:
                if action.option_id == session.option_id:
                    action.block_id, action.prescription = session.block_id, session.exercises
        plan.conflicts = snapshot.conflicts  # worked out before the assessment, so they already shaped the limits
        plan.validation = validate(plan, snapshot, policy, [c.spec for c in active], completed, recent)
        if problems := [p for c in plan.validation.checks for p in c.problems]:
            logger.error("plan withdrawn by the final check: %s", ", ".join(c.id for c in plan.validation.checks if c.problems))
            plan = rest_instead(plan, problems)
        plan.content_hash = _fingerprint(plan)
        return plan

    def rules(self) -> tuple[str, str]:
        """A fingerprint of every rule and coach in use, and their full text."""
        every = self.coaches.all()
        development = self.development_rules() if self.development_rules else None
        key = (id(self.policy), self.policy.version, id(development), *map(id, every))
        if self._rules is None or self._rules[0] != key:
            body = json.dumps({"policy": self.policy.model_dump(mode="json", by_alias=True),
                               "coaches": [c.spec.model_dump(mode="json", by_alias=True) for c in every],
                               "development": development.model_dump(mode="json", by_alias=True) if development else None,
                               "engine": ENGINE_VERSION, "features": FEATURES_VERSION}, sort_keys=True)
            self._rules = (key, hashlib.sha256(body.encode()).hexdigest()[:16], body)
        return self._rules[1:]

    def replay(self, athlete_id: str, version: int) -> Plan:
        """Rebuilds a past plan from what was known then and the rules used then. Later data is left out, even
        when it describes an earlier moment.
        """
        with self.store.transaction():
            old = self.store.plan(athlete_id, version)
            body = self.store.rules(old.rules) if old else None
            if old is None or old.basis is None or body is None:
                raise LookupError("This plan was made before replay data was stored")
            rules = json.loads(body)
            policy = Policy.model_validate(rules["policy"])
            coaches = CoachRegistry()
            for spec in rules["coaches"]:
                coaches.add(PolicyCoach(CoachSpec.model_validate(spec)))
            athlete, _ = self.store.athlete(athlete_id)
            log = ObservationLog(self.store.observations(athlete_id).rows[:old.basis.observations])
            snapshot = build_snapshot(athlete.on(old.as_of.date()), log, old.as_of, policy)
            development = rules.get("development")  # prescriptions as they were, not as they are now
            development = self.development_from(development) if development and self.development_from else None
            if rules.get("engine", ENGINE_VERSION) != ENGINE_VERSION:
                logger.warning("replaying a plan made by engine %s with engine %s", rules.get("engine"), ENGINE_VERSION)
            plan = self._make(snapshot, policy, coaches, self.store.records(athlete_id)[:old.basis.records], log, development)
        return plan.model_copy(update={"version": version, "rules": old.rules, "basis": old.basis})

    def _conditions(self, coaches: list[Coach]):
        yield from (rule.when for rule in self.policy.signals)
        for need in (n for c in coaches for n in c.spec.needs):
            yield from (c for c in [need.when, *(o.when for o in need.options)] if c)

    def completed_today(self, athlete_id: str, now: datetime) -> list[Completed]:
        return self._completed(athlete_id, now, self.store.records(athlete_id))

    def _completed(self, athlete_id: str, now: datetime, records: list[Record]) -> list[Completed]:
        """Planned actions the athlete has ticked off today, from whichever version of the plan they were in."""
        latest = {}
        for r in records:
            if r.kind == "task" and r.body.get("plan_version") and r.at <= now and r.at.astimezone(now.tzinfo).date() == now.date():
                latest[r.body["action_id"]] = r
        done = []
        for action_id, r in latest.items():
            plan = self.store.plan(athlete_id, r.body["plan_version"]) if r.body["status"] == "done" else None
            if action := next((a for a in plan.actions if a.id == action_id), None) if plan else None:
                done.append(Completed(action=action, at=r.at))
        return done


def finished_sessions(records: list[Record], now: datetime, days: int = 7) -> list[tuple[str, datetime]]:
    """(option id, when) for each planned action marked done in the last `days`, counting only its latest state."""
    latest: dict[object, Record] = {}
    for r in records:
        if r.kind == "task" and r.body.get("option_id") and now - timedelta(days=days) < r.at <= now:
            key = r.body.get("action_id") or (r.body["option_id"], r.at.date())
            latest[key] = r
    return sorted((r.body["option_id"], r.at) for r in latest.values() if r.body["status"] == "done")


def _with_session(coach: Coach, session: Session | None) -> Coach:
    """The coach while a training block is open: the block's session replaces the generic one, with the
    block's effort, length, weekly limit and spacing, paused while one of its stop rules holds.
    """
    if session is None or not isinstance(coach, PolicyCoach):
        return coach
    paused = f"Paused by the training block's stop rule: {'; '.join(session.stopped)}" if session.stopped else None
    needs = []
    for need in coach.spec.needs:
        options = [o.model_copy(update={"minutes": session.minutes, "rpe": session.rpe, "per_week": session.per_week,
                                        "min_hours_between": session.min_hours_between, "paused": paused, "in_block": True})
                   if o.id == session.option_id else o for o in need.options]
        needs.append(need.model_copy(update={"options": options}))
    if all(n.options == m.options for n, m in zip(needs, coach.spec.needs)):
        return coach
    return PolicyCoach(coach.spec.model_copy(update={"needs": needs}))


def _switches(coaches: CoachRegistry, records: list[Record]) -> dict[str, bool]:
    switches = {c.spec.id: c.spec.enabled for c in coaches.all()}
    for r in records:
        if r.kind == "coach" and r.body["coach_id"] in switches:
            switches[r.body["coach_id"]] = r.body["enabled"]
    return switches


def _summary(assessment: Assessment, policy: Policy) -> str:
    bands = [*policy.bands, *([policy.evidence.unconfirmed] if policy.evidence else [])]
    text = next(b.summary for b in bands if b.id == assessment.band)
    stop = next((x for x in assessment.limits if "physical" in x.block_tags), None)
    if stop:  # the band says "reduced", but this limit takes every movement off the plan
        return f"{text} {stop.public_evidence()}, so every physical activity is off today until a qualified person has looked."
    if assessment.max_load == 0:
        text = (text if assessment.band != "ready" else "No readiness flags are active.") + \
               " Training is off the schedule because a game is close."
    return text


def _unassigned(assessment: Assessment, coaches: CoachRegistry, switches: dict[str, bool]) -> list[str]:
    """Signals whose owning coach is not active. Shown openly instead of being dropped."""
    names = {c.spec.id: c.spec.name for c in coaches.all()}
    return [f"{s.evidence}. {names.get(s.owner, s.owner)} is not active."
            for s in assessment.signals if s.owner and not switches.get(s.owner)]


def _local(moment: datetime, athlete: Athlete, clock: datetime) -> datetime:
    return on_own_clock(moment, athlete.timezone, clock.tzinfo)


def _fingerprint(plan: Plan) -> str:
    body = plan.model_dump(mode="json", exclude={"version", "as_of", "changes", "content_hash", "rules", "basis"})
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def explain_changes(old: Plan, new: Plan) -> list[Change]:
    """What changed per need, with reasons taken from the decision traces."""
    def by_need(plan: Plan):
        grouped: dict[str, list] = {}
        for action in plan.actions:
            grouped.setdefault(action.need_id, []).append(action)
        return grouped

    def rejection(plan: Plan, need_id: str, option_id: str) -> list[str]:
        for d in plan.decisions:
            if d.need_id == need_id:
                return next((r.reasons for r in d.rejected if r.option_id == option_id and r.reasons != [NOT_APPLICABLE]), [])
        return []

    def done(need_id: str) -> list[str]:
        return [DONE] if any(d.need_id == need_id and DONE in d.notes for d in new.decisions) else []

    def titled(actions) -> str:
        return actions[0].title + (f" ×{len(actions)}" if len(actions) > 1 else "")

    before, after = by_need(old), by_need(new)
    changes = []
    for need_id in [*after, *(n for n in before if n not in after)]:
        a, b = before.get(need_id), after.get(need_id)
        coach = (b or a)[0].coach_name
        if a and b and a[0].option_id == b[0].option_id:
            timed = [(x, y) for x, y in zip(a, b) if x.start and y.start and x.start != y.start]
            # An earlier start that has simply passed is not a schedule change.
            if len(a) != len(b) or any(x.start >= new.as_of for x, _ in timed):
                changes.append(Change(kind="moved", need_id=need_id, coach_name=coach, before=titled(a), after=titled(b),
                                      because=[_moved(a, b)]))
        elif a and b:
            why = rejection(new, need_id, a[0].option_id)
            if not why:
                why = [f"No longer limiting: {r}" for r in rejection(old, need_id, b[0].option_id)]
            changes.append(Change(kind="replaced", need_id=need_id, coach_name=coach, before=titled(a), after=titled(b),
                                  because=why or b[0].why_now))
        elif b:
            changes.append(Change(kind="added", need_id=need_id, coach_name=coach, before=None, after=titled(b), because=b[0].why_now))
        else:
            changes.append(Change(kind="removed", need_id=need_id, coach_name=coach, before=titled(a), after=None,
                                  because=done(need_id) or rejection(new, need_id, a[0].option_id) or ["Not needed under current conditions"]))
    return changes


def _clock(moment: datetime) -> str:
    return f"{moment.hour % 12 or 12}:{moment:%M} {'am' if moment.hour < 12 else 'pm'}"


def _moved(before: list, after: list) -> str:
    """What changed about an action that kept its option: how often, or when."""
    if len(before) != len(after):
        return f"Now {len(after)} time{'s' if len(after) != 1 else ''} today instead of {len(before)}, to fit the day's schedule"
    pairs = [(x.start, y.start) for x, y in zip(before, after) if x.start and y.start and x.start != y.start]
    if len(pairs) == 1:
        return f"Moved from {_clock(pairs[0][0])} to {_clock(pairs[0][1])} to fit around the rest of the day"
    return "New times, to fit around the rest of the day"
