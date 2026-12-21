"""Loads and validates policy YAML, and evaluates its conditions.

Conditions use a small closed vocabulary, so a policy file cannot run code and a typo fails at startup.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import Field, model_validator

from .models import Review, Strict

Op = Literal["eq", "lt", "lte", "gt", "gte", "contains", "missing"]


class Condition(Strict):
    metric: str | None = None
    op: Op | None = None
    value: Any = None
    all: list["Condition"] | None = None
    any: list["Condition"] | None = None
    not_: "Condition | None" = Field(default=None, alias="not")

    @model_validator(mode="after")
    def one_form(self) -> "Condition":
        forms = [self.metric is not None, self.all is not None, self.any is not None, self.not_ is not None]
        if sum(forms) != 1 or (self.metric is not None) != (self.op is not None):
            raise ValueError("a condition is exactly one of: metric+op, all, any, not")
        return self

    def metrics(self) -> set[str]:
        if self.metric:
            return {self.metric}
        children = (self.all or []) + (self.any or []) + ([self.not_] if self.not_ else [])
        return set().union(*(c.metrics() for c in children))

    def values_for(self, metric: str) -> list[Any]:
        """The numbers this condition compares a metric with."""
        if self.metric:
            return [self.value] if self.metric == metric and self.value is not None else []
        children = (self.all or []) + (self.any or []) + ([self.not_] if self.not_ else [])
        return [value for c in children for value in c.values_for(metric)]

    def holds(self, values: dict[str, Any]) -> bool:
        if self.all is not None:
            return all(c.holds(values) for c in self.all)
        if self.any is not None:
            return any(c.holds(values) for c in self.any)
        if self.not_ is not None:
            return not self.not_.holds(values)
        actual = values.get(self.metric)
        if self.op == "missing":
            return actual is None
        if actual is None:
            return False  # unknown never counts as evidence
        match self.op:
            case "eq": return actual == self.value
            case "lt": return actual < self.value
            case "lte": return actual <= self.value
            case "gt": return actual > self.value
            case "gte": return actual >= self.value
            case "contains": return self.value in actual
        raise AssertionError(self.op)


def _uses_missing(c: Condition) -> bool:
    return c.op == "missing" or any(map(_uses_missing, [*(c.all or []), *(c.any or []), *([c.not_] if c.not_ else [])]))


class MetricSpec(Strict):
    label: str
    unit: str = ""
    ttl_hours: float | None
    kind: Literal["measured", "vendor_derived", "self_reported", "scheduled"]
    expected: bool
    min: float | None = None
    max: float | None = None
    choices: list[str] | None = None


class DerivedSpec(Strict):
    label: str
    unit: str = ""


class ReviewSpec(Strict):
    audience: str
    reason: str

    def with_evidence(self, evidence: str) -> Review:
        return Review(audience=self.audience, reason=self.reason, evidence=evidence)


class SignalRule(Strict):
    id: str
    when: Condition
    severity: Literal["high", "moderate", "low", "context"]
    evidence: str
    owner: str | None = None
    private: bool = False
    hold: bool = False  # stays active after its reading expires, until a newer one arrives
    block_tags: list[str] = []
    max_load: int | None = None
    max_rpe: int | None = None
    review: ReviewSpec | None = None
    follow_up: str | None = None


class BandRule(Strict):
    id: str
    label: str
    summary: str
    any_of: list[dict[Literal["high", "moderate"], int]]
    max_load: int
    max_rpe: int

    def matches(self, counts: dict[str, int]) -> bool:
        return any(all(counts[k] >= n for k, n in row.items()) for row in self.any_of)


# ---- What a decision rests on -----------------------------------------------------------

class EvidenceGroup(Strict):
    id: str
    label: str
    importance: Literal["critical", "important"]
    metrics: list[str]
    enough: int
    ask: str


class EvidencePolicy(Strict):
    groups: list[EvidenceGroup]
    unconfirmed: BandRule


# ---- Tests and goals ---------------------------------------------------------------------

class Protocol(Strict):
    id: str
    title: str
    metric: str
    version: str
    unit: str
    better: Literal["higher", "lower"]
    error: float
    min_days: int
    retest_days: int
    tags: list[str]
    goals: list[str]
    how: str

    def gain(self, before: float, after: float) -> float:
        """Positive means better, whichever direction the test runs."""
        return round(after - before if self.better == "higher" else before - after, 3)


class Unfair(Strict):
    when: Condition
    reason: str


class GoalEntry(Strict):
    id: str
    label: str
    words: list[str]
    metric: str | None = None
    in_play: bool = False
    area: Literal["speed", "vertical_jump", "agility", "skills"] = "skills"


class GoalPoints(Strict):
    order: list[int]
    per_test_error: float
    most_for_distance: int
    target_reached: int
    last_block: dict[Literal["improved", "no_clear_change", "declined", "inconclusive"], int]
    deadline: int
    deadline_days: int
    game_close: int
    game_close_hours: int


class GoalPolicy(Strict):
    catalog: list[GoalEntry]
    points: GoalPoints
    maintenance_load: int


# ---- Coaches -------------------------------------------------------------------------------

Activity = Literal["physical", "rest", "fueling", "seated"]


class Anchor(Strict):
    """Where an action belongs in the day."""

    at: Literal["session", "game", "after_game", "clock", "all_day"]
    offset_min: int = 0
    time: str | None = None


class OptionSpec(Strict):
    id: str
    title: str
    detail: str
    rationale: str
    when: Condition | None = None
    for_goals: list[str] = []       # offered only while one of these leads this need
    minutes: int = 0
    rpe: int = 0
    tags: list[str]
    activity: Activity              # what it is for the body. Required, so no option can leave it out
    per_week: int | None = None     # at most this many in any 7 days, counting finished ones
    min_hours_between: int | None = None  # at least this long after the last finished one
    requires: list[str] = []        # hard: must already be provided by a chosen action
    start_after: list[str] = []     # soft: ordering only
    provides: list[str] = []
    gap_after_required_min: int = 0
    competition_load: bool = False  # part of playing a game, so outside the training budget
    anchor: Anchor
    paused: str | None = None       # set by the engine, never in a file: why a training block's session cannot run now
    benefit: float | None = None    # expected development benefit for the optimizer; None: worked out from the option's rank
    in_block: bool = False          # set by the engine, never in a file: this is the open training block's own session

    @property
    def load(self) -> int:
        """Illustrative load units: minutes x perceived effort."""
        return 0 if self.competition_load else self.minutes * self.rpe

    @property
    def marks(self) -> set[str]:
        """What a limit can block: the tags and the activity class. A limit on "physical" removes every movement."""
        return {*self.tags, self.activity}


class NeedSpec(Strict):
    id: str
    title: str
    priority: int
    develops: bool = False          # training the athlete's goals may move forward or back; everything else keeps its place
    goals: list[str]
    when: Condition | None = None
    responds_to: list[str] = []
    options: list[OptionSpec]

    def serves(self) -> set[str]:
        return set(self.goals).union(*(o.for_goals for o in self.options))


class CoachSpec(Strict):
    id: str
    name: str
    enabled: bool
    color: int
    reads: list[str]
    needs: list[NeedSpec]


class OptimizerPolicy(Strict):
    """How the coordinator values a combination of options. ILLUSTRATIVE weights, a starting point for experts
    to tune.

        value of an option = benefit + goal alignment - load cost - uncertainty penalty
          benefit      = benefit_first x benefit_decay ^ (its place among the coach's options that apply today), unless the
                         option sets its own; x block_session for the open training block's own session
          goal         = goal x the priority score of the athlete's goal it trains (training options only)
          load cost    = load x its load units
          uncertainty  = uncertainty x its load units x (1 - confidence in today's data)
    """
    method: Literal["exact", "greedy"] = "exact"
    benefit_first: float = Field(10.0, gt=0)
    benefit_decay: float = Field(0.8, gt=0, le=1)
    block_session: float = Field(1.5, ge=1)  # the open training block's session: the plan the athlete committed to
    goal: float = Field(0.1, ge=0)
    load: float = Field(0.005, ge=0)
    uncertainty: float = Field(0.01, ge=0)
    confidence: dict[str, float] = {"High": 1.0, "Moderate": 0.6, "Low": 0.3}


class FusionMember(Strict):
    metric: str
    concern: Condition                # when this reading says "something is wrong"
    measures: Literal["direct", "related", "subjective"] = "direct"


class WhileUnresolved(Strict):
    """What an unresolved safety conflict does to today's plan. Applied like a signal, whichever source raised
    the warning. It can only add limits.
    """
    severity: Literal["high", "moderate", "context"] = "context"   # context: limits without moving the band
    evidence: str
    block_tags: list[str] = []
    max_load: int | None = None
    max_rpe: int | None = None
    review: ReviewSpec | None = None


class Phenomenon(Strict):
    """Readings from different sources that describe the same thing about the body."""
    id: str
    title: str
    safety_critical: bool             # a warning is never resolved away automatically
    members: list[FusionMember] = Field(min_length=2)
    while_unresolved: WhileUnresolved | None = None

    @model_validator(mode="after")
    def _safety_needs_limits(self):
        if self.safety_critical and self.while_unresolved is None:
            raise ValueError(f"safety-critical phenomenon {self.id} needs while_unresolved limits")
        return self


class FeatureUse(Strict):
    """One derived feature and what it is approved for. ILLUSTRATIVE approvals."""
    id: str
    kind: Literal["shift", "estimate", "trend", "baseline"]
    metric: str | None = None
    direction: Literal["up", "down"] | None = None       # for a shift: which way counts
    min_change: float = 0.0   # a shift acts only when it is at least this large: statistically clear is not enough
    status: Literal["information_only", "approved_for_development", "approved_for_caution"]
    approved_by: str = ""
    evidence: str = ""
    # The only effects a feature can have on today's plan: tightening, bounded here and by the loader.
    max_rpe_reduction: int = Field(0, ge=0, le=2)
    max_load_reduction_pct: int = Field(0, ge=0, le=25)

    @model_validator(mode="after")
    def _bounded(self):
        acts = self.max_rpe_reduction or self.max_load_reduction_pct
        if acts and (self.status != "approved_for_caution" or self.kind != "shift" or not self.metric or not self.direction):
            raise ValueError(f"feature {self.id}: only an approved shift on a named metric and direction may change a plan")
        if self.status == "approved_for_caution" and not (acts and self.approved_by and self.evidence and self.min_change > 0):
            raise ValueError(f"feature {self.id}: an approval for caution names its effect, minimum change, approver and evidence")
        return self


class FusionPolicy(Strict):
    """ILLUSTRATIVE reliability factors. They must be calibrated against real data before anyone relies on them."""
    provenance: dict[str, float]      # trust level word -> P
    quality: dict[str, float]         # good / low -> Q
    calibration_unknown: float        # C when a device says nothing about calibration
    measures: dict[str, float]        # direct / related / subjective -> how far it can contradict a direct measure
    min_reliability: float            # below this a reading cannot raise or settle a conflict
    history_days: int
    phenomena: list[Phenomenon]


class Policy(Strict):
    version: str
    bands: list[BandRule]
    signals: list[SignalRule]
    metrics: dict[str, MetricSpec]
    derived: dict[str, DerivedSpec]
    # Optional, so that rules saved by an earlier version can still be read to replay an old plan.
    evidence: EvidencePolicy | None = None
    goals: GoalPolicy | None = None
    protocols: list[Protocol] = []
    not_comparable_when: list[Unfair] = []
    optimizer: OptimizerPolicy | None = None  # None (rules saved before it existed): needs are settled one at a time
    fusion: FusionPolicy | None = None
    features: list[FeatureUse] = []           # which derived athlete-state features may reach decisions, and how far

    def protocol(self, metric: str) -> Protocol:
        return next(p for p in self.protocols if p.metric == metric)


def _read(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def load_policy(root: Path) -> Policy:
    policy = Policy(**_read(root / "signals.yaml"), **_read(root / "metrics.yaml"), **_read(root / "evidence.yaml"),
                    **_read(root / "goals.yaml"), **_read(root / "protocols.yaml"), **_read(root / "optimizer.yaml"),
                    **_read(root / "fusion.yaml"), **(_read(root / "features.yaml") if (root / "features.yaml").exists() else {}))
    known = policy.metrics.keys() | policy.derived.keys()
    for rule in policy.signals:
        if unknown := rule.when.metrics() - known:
            raise ValueError(f"signal {rule.id} uses unknown metrics: {sorted(unknown)}")
        if rule.hold and _uses_missing(rule.when):
            raise ValueError(f"signal {rule.id} cannot hold a missing reading")
    if policy.bands[-1].any_of != [{}]:
        raise ValueError("the last band must match everything")
    for group in policy.evidence.groups:
        if unknown := set(group.metrics) - policy.metrics.keys():
            raise ValueError(f"evidence group {group.id} uses unknown metrics: {sorted(unknown)}")
        if not 1 <= group.enough <= len(group.metrics):
            raise ValueError(f"evidence group {group.id} can never be complete")
    tested = {p.metric for p in policy.protocols}
    if unknown := tested - policy.metrics.keys():
        raise ValueError(f"protocols use unknown metrics: {sorted(unknown)}")
    if unknown := {g.metric for g in policy.goals.catalog if g.metric} - tested:
        raise ValueError(f"goals use tests without a protocol: {sorted(unknown)}")
    for f in policy.features:
        if f.metric and f.metric not in known:
            raise ValueError(f"feature {f.id} uses unknown metric {f.metric}")
    for p in policy.fusion.phenomena if policy.fusion else []:
        if unknown := {m.metric for m in p.members} - known:
            raise ValueError(f"fusion group {p.id} uses unknown metrics: {sorted(unknown)}")
    return policy


def load_coach(path: Path, policy: Policy) -> CoachSpec:
    return check_coach(CoachSpec(**_read(path)), policy)


def check_coach(spec: CoachSpec, policy: Policy) -> CoachSpec:
    """A coach may only use data it declares, and may only cite real signals."""
    known = policy.metrics.keys() | policy.derived.keys()
    if unknown := set(spec.reads) - known:
        raise ValueError(f"coach {spec.id} reads unknown metrics: {sorted(unknown)}")
    rules = {s.id: s for s in policy.signals}
    for need in spec.needs:
        used = set().union(*(c.metrics() for c in [need.when, *(o.when for o in need.options)] if c))
        if outside := used - set(spec.reads):
            raise ValueError(f"coach {spec.id}, need {need.id}: undeclared metrics {sorted(outside)}")
        if unknown := need.develops and policy.goals and need.serves() - {g.label for g in policy.goals.catalog}:
            raise ValueError(f"coach {spec.id}, need {need.id}: unknown goals {sorted(unknown)}")
        for sid in need.responds_to:
            if sid not in rules:
                raise ValueError(f"coach {spec.id}, need {need.id}: unknown signal {sid}")
    return spec
