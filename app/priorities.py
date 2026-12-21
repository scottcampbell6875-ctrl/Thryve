"""Goal priority: what today's training time goes to first.

Each goal gets visible points for the athlete's own order, distance to target, the last block's result, and
how close the deadline and next game are. Priority only chooses among options the limits already allow.
It uses only the records passed in, so a past plan can be rebuilt exactly.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Iterable

from .history import ObservationLog
from .models import NOT_APPLICABLE, Athlete, Decision, GoalFactor, GoalPriority, Record, Snapshot, Strict
from .policy import GoalEntry, GoalPolicy, NeedSpec, Policy
from .profile import build_snapshot

ORDER_WORDS = ["first", "second", "third", "fourth", "fifth"]
BLOCK_WORDS = {"improved": "showed a clear improvement", "no_clear_change": "showed no clear change",
               "declined": "showed a clear decline", "inconclusive": "could not be judged"}


# ---- Fair tests ---------------------------------------------------------------------------

class TestResult(Strict):
    __test__ = False  # not a pytest class

    event_id: str
    metric: str
    title: str
    unit: str
    value: float
    observed_at: datetime
    comparable: bool
    reasons: list[str]
    verified_by: str | None


def disputed(records: Iterable[Record]) -> set[tuple[str, str]]:
    state = {(r.body["event_id"], r.body["metric"]): r.body["open"] for r in records if r.kind == "dispute"}
    return {key for key, is_open in state.items() if is_open}


def judge(athlete: Athlete, log: ObservationLog, now: datetime, doubted: set[tuple[str, str]], policy: Policy) -> list[TestResult]:
    """Every result for a known protocol, oldest first, each judged for fair comparison."""
    # One page asks for this several times. A new reading makes a new log, so an old answer is never reused.
    key = (id(policy), now, frozenset(doubted))
    results = log.memo.get(key)
    if results is None:
        results = _judge(athlete, log, now, doubted, policy)
        if len(log.memo) >= 8:
            log.memo = {}
        log.memo[key] = results
    return list(results)


def _judge(athlete: Athlete, log: ObservationLog, now: datetime, doubted: set[tuple[str, str]], policy: Policy) -> list[TestResult]:
    by_metric = {p.metric: p for p in policy.protocols}
    results: list[TestResult] = []
    conditions: dict[datetime, dict[str, Any]] = {}
    for o in log:
        if o.metric not in by_metric or o.observed_at > now:
            continue
        protocol = by_metric[o.metric]
        if o.observed_at not in conditions:
            conditions[o.observed_at] = build_snapshot(athlete, log, o.observed_at, policy).values()
        values = conditions[o.observed_at]
        reasons = [u.reason.format_map(values) for u in policy.not_comparable_when if u.when.holds(values)]
        used = o.device.get("protocol")
        if used != protocol.version:
            reasons.append(f"Test method was {used}, not {protocol.version}" if used else "The test method was not recorded")
        if o.quality == "low":
            reasons.append(o.quality_note)
        if (o.event_id, o.metric) in doubted:
            reasons.append("You said this result looks wrong, and it has not been reviewed")
        results.append(TestResult(
            event_id=o.event_id, metric=o.metric, title=protocol.title, unit=protocol.unit, value=o.value,
            observed_at=o.observed_at, comparable=not reasons, reasons=reasons, verified_by=o.device.get("verified_by")))
    return sorted(results, key=lambda t: t.observed_at)


# ---- The athlete's goals ---------------------------------------------------------------------

class Target(Strict):
    target: float
    by: datetime | None = None


def targets(records: Iterable[Record]) -> dict[str, Target]:
    """The open target for each test."""
    latest = {r.body["id"]: r.body for r in records if r.kind == "goal"}
    return {g["metric"]: Target(target=g["target"], by=g.get("by")) for g in latest.values()
            if g.get("metric") and g.get("target") is not None and g["state"] not in ("retired", "achieved")}


def recognize(text: str, goals: GoalPolicy) -> GoalEntry | None:
    """The catalog entry for a goal in the athlete's words. No guess is made when nothing matches."""
    low = text.lower()
    return next((g for g in goals.catalog if g.label.lower() == low), None) or \
        next((g for g in goals.catalog if any(w in low for w in g.words)), None)


def focus(athlete: Athlete, records: Iterable[Record], goals: GoalPolicy | None) -> list[str]:
    """What the athlete wants to work on, most important first: their latest choice, or else their profile."""
    chosen = [r.body["goals"] for r in records if r.kind == "focus"]
    names = chosen[-1] if chosen else athlete.goals
    if goals is None:
        return list(names)
    return list(dict.fromkeys(entry.label if (entry := recognize(n, goals)) else n for n in names))


# ---- Ranking ------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Scored:
    goal: str
    known: bool
    score: int
    factors: list[GoalFactor]


class Ranking:
    """The order in which development work is offered the day's budget. Empty means the coaches' own order."""

    def __init__(self, goals: list[Scored] = (), maintenance_load: int | None = None):
        self.goals = sorted(goals, key=lambda g: -g.score)  # stable, so the athlete's order breaks a tie
        self.maintenance_load = maintenance_load
        self._active = any(g.known for g in self.goals)

    def leader(self, need: NeedSpec) -> Scored | None:
        """The goal that counts most among those this need trains."""
        served = need.serves()
        return next((g for g in self.goals if g.known and g.goal in served), None)

    def arrange(self, needs: list[NeedSpec]) -> dict[str, int]:
        """Need id to place in the queue. Development needs trade places with each other and with nothing else."""
        places = {n.id: n.priority for n in needs}
        movable = [n for n in needs if n.develops]
        if not self._active:
            return places
        def weight(n: NeedSpec) -> tuple:
            lead = self.leader(n)
            return (self.goals.index(lead) if lead else len(self.goals), n.priority, n.id)
        for need, place in zip(sorted(movable, key=weight), sorted(n.priority for n in movable)):
            places[need.id] = place
        return places

    def load_cap(self, need: NeedSpec) -> int | None:
        """Work that serves none of the athlete's goals may only take a maintenance share."""
        return self.maintenance_load if need.develops and self._active and self.leader(need) is None else None

    def explain(self, needs: list[NeedSpec], decisions: list[Decision], done: set[str]) -> list[GoalPriority]:
        """What the finished plan does for each goal."""
        by_need = {d.need_id: d for d in decisions}
        result = []
        for g in self.goals:
            today, trained = "No active coach trains this yet. It is kept on your list.", False
            for need in (n for n in needs if n.develops and g.goal in n.serves() and n.id in by_need):
                d = by_need[need.id]
                option = next((o for o in need.options if o.id == d.chosen), None)
                covers = option and g.goal in (option.for_goals or need.goals)
                if need.id in done:
                    today, trained = "Already trained today", True
                elif covers and "training" in option.tags:
                    today, trained = option.title, True
                else:
                    why = next((r.reasons[0] for r in d.rejected if r.reasons[0] != NOT_APPLICABLE), "")
                    today = "Not trained today" + (f". {why}" if why else ". The time goes to a goal that counts more")
                if trained:
                    break
            result.append(GoalPriority(goal=g.goal, score=g.score, factors=g.factors, today=today, trained=trained))
        return result


def rank(snapshot: Snapshot, log: ObservationLog, records: list[Record], policy: Policy, history: bool) -> Ranking:
    """`history` is whether the athlete lets test results be kept and compared."""
    if policy.goals is None:
        return Ranking()
    points, now = policy.goals.points, snapshot.as_of
    wanted = focus(snapshot.athlete, records, policy.goals)
    aims = targets(records) if history else {}
    tests = judge(snapshot.athlete, log, now, disputed(records), policy) if aims else []
    last_block = {r.body["metric"]: r.body["response"]["verdict"] for r in records if r.kind == "learning" and r.at <= now} if history else {}
    to_game = snapshot.values().get("hours_to_next_game")
    scored = []
    for i, name in enumerate(wanted):
        entry = recognize(name, policy.goals)
        if entry is None:
            scored.append(Scored(name, False, 0, []))
            continue
        place = ORDER_WORDS[i] if i < len(ORDER_WORDS) else f"number {i + 1}"
        factors = [GoalFactor(points=points.order[min(i, len(points.order) - 1)], reason=f"Your {place} goal")]
        aim = aims.get(entry.metric)
        fair = [t for t in tests if t.metric == entry.metric and t.comparable]
        if aim and fair:
            p = policy.protocol(entry.metric)
            left = p.gain(fair[-1].value, aim.target)
            where = f"{p.title}: {fair[-1].value:g} {p.unit} now, target {aim.target:g} {p.unit}"
            if left <= 0:
                factors.append(GoalFactor(points=points.target_reached, reason=f"Target reached. {where}"))
            else:
                factors.append(GoalFactor(points=min(points.most_for_distance, round(left / p.error * points.per_test_error)), reason=where))
                if aim.by and 0 <= (aim.by.date() - now.date()).days <= points.deadline_days:
                    factors.append(GoalFactor(points=points.deadline, reason="The target date is close"))
        if entry.metric in last_block:
            verdict = last_block[entry.metric]
            factors.append(GoalFactor(points=points.last_block[verdict], reason=f"Your last training block for this {BLOCK_WORDS[verdict]}"))
        if entry.in_play and to_game is not None and to_game <= points.game_close_hours:
            factors.append(GoalFactor(points=points.game_close, reason="You need it in games, and one is close"))
        scored.append(Scored(entry.label, True, sum(f.points for f in factors), factors))
    return Ranking(scored, policy.goals.maintenance_load)
