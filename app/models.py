"""Domain types shared by every layer.

Observations (what was reported), signals (what the rules inferred) and actions
(what is recommended) are separate types so they can never be confused.
"""
from __future__ import annotations

from datetime import date, datetime, timezone, tzinfo
from typing import Any, Literal
from zoneinfo import ZoneInfo

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator


NOT_APPLICABLE = "Does not apply to current conditions"


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---- Time and age --------------------------------------------------------------

def age_on(born: date, day: date) -> int:
    """Whole years on that day. One rule for every age check: consent, profiles and the record."""
    return day.year - born.year - ((day.month, day.day) < (born.month, born.day))


def on_own_clock(moment: datetime, zone: str | None, fallback: tzinfo | None) -> datetime:
    """The same moment on the athlete's own clock.

    The result has a fixed offset taken at that moment. Adding hours to a time with a daylight-saving rule gives
    the wrong answer on the night the clocks change.
    """
    if zone is None:
        return moment.astimezone(fallback)
    local = moment.astimezone(ZoneInfo(zone))
    return local.replace(tzinfo=timezone(local.utcoffset()))


# ---- Input -----------------------------------------------------------------

class Athlete(Strict):
    id: str
    display_name: str
    age: int
    birth_date: date | None = None  # when known, `age` is worked out from it
    timezone: str | None = None     # IANA name; decides when the athlete's day starts and ends
    sport: str
    position: str
    height_in: int
    weight_lb: int
    goals: list[str]

    @field_validator("timezone")
    @classmethod
    def known_zone(cls, name: str | None) -> str | None:
        if name is not None:
            ZoneInfo(name)  # raises for a name that does not exist
        return name

    def on(self, day: date) -> "Athlete":
        """The athlete as of a day, so a birthday changes what age-based rules decide."""
        born = self.birth_date
        if born is None:
            return self
        return self.model_copy(update={"age": age_on(born, day)})


class SourceEvent(Strict):
    """A raw message from a device, app or person, before normalization."""

    event_id: str = Field(min_length=1, max_length=120)
    source: str = Field(max_length=60)
    observed_at: AwareDatetime
    payload: dict[str, Any]
    device: dict[str, Any] = {}


class Observation(Strict):
    """One normalized, immutable fact with provenance."""

    metric: str
    value: Any
    source: str
    event_id: str
    observed_at: datetime
    quality: Literal["good", "low"] = "good"
    quality_note: str = ""
    baseline: bool = False
    device: dict[str, Any] = {}
    recorded_at: datetime | None = None  # when it arrived, which can be long after observed_at
    signal_quality: float | None = None  # the device's own 0-1 quality score, when it sends one
    calibrated: bool | None = None       # what the device says about its calibration, when it says anything


class EventResult(Strict):
    event_id: str
    status: Literal["accepted", "duplicate", "rejected"]
    reason: str = ""


# ---- Shared athlete profile --------------------------------------------------

class Reading(Strict):
    metric: str
    label: str
    value: Any
    unit: str = ""
    kind: str
    source: str
    observed_at: datetime | None = None
    baseline: Any = None


class Excluded(Strict):
    metric: str
    label: str
    reason: str


class Shift(Strict):
    """A sustained change in a reading (CUSUM), for a feature approved to add caution."""
    feature: str
    metric: str
    direction: Literal["up", "down"]
    since: datetime
    readings: int
    statement: str


class Snapshot(Strict):
    """The one profile every coach works from, as it was known at `as_of`."""

    athlete: Athlete
    as_of: datetime
    readings: dict[str, Reading]
    expired: dict[str, Reading] = {}  # too old to use as fact, but a risk they showed may still count
    games: list[datetime]
    missing: list[str]
    excluded: list[Excluded]
    coverage: str
    confidence: Literal["High", "Moderate", "Low"]
    # Source conflicts, computed before any rule runs so a warning from any source reaches the safety rules.
    conflicts: list[Conflict] = []
    shifts: list[Shift] = []   # sustained changes that an approved feature may turn into extra caution

    def values(self) -> dict[str, Any]:
        return {name: r.value for name, r in self.readings.items()}


# ---- Inference ----------------------------------------------------------------

class Signal(Strict):
    id: str
    severity: Literal["high", "moderate", "low", "context"]
    evidence: str
    owner: str | None = None
    private: bool = False


class Limit(Strict):
    """A shared constraint every coach's proposal must satisfy."""

    source: str
    evidence: str
    private: bool = False
    block_tags: list[str] = []
    max_load: int | None = None
    max_rpe: int | None = None

    def public_evidence(self) -> str:
        return "Private wellbeing signal" if self.private else self.evidence


class Review(Strict):
    audience: str
    reason: str
    evidence: str


class EvidenceStatus(Strict):
    """Whether enough is known about one part of the athlete's day."""

    id: str
    label: str
    importance: Literal["critical", "important"]
    current: int
    enough: int
    ask: str

    @property
    def missing(self) -> bool:
        return self.current < self.enough


class Assessment(Strict):
    band: str
    band_label: str
    evidence: list[EvidenceStatus] = []
    data_confidence: Literal["High", "Moderate", "Low"] = "Low"
    critical_missing: list[str] = []  # what has to be added before the athlete can be called ready
    unresolved: list[str] = []        # risks last seen in a reading that has since expired
    needs_human: bool = False         # a qualified person has to look before this goes further
    signals: list[Signal]
    limits: list[Limit]
    reviews: list[Review]
    follow_ups: list[str]
    max_load: int
    max_rpe: int
    blocked_tags: list[str]


# ---- Output -------------------------------------------------------------------

class Exercise(Strict):
    """One line of a training block's prescription."""
    name: str
    dose: str  # sets, reps and rest, as a coach would write them


class Action(Strict):
    id: str
    need_id: str
    option_id: str
    coach_id: str
    coach_name: str
    title: str
    detail: str
    why_this: str
    why_now: list[str]
    goals: list[str]
    start: datetime | None  # None = applies all day
    end: datetime | None
    load: int
    rpe: int
    tags: list[str]
    activity: Literal["physical", "rest", "fueling", "seated"] = "physical"  # an action that does not say is treated as movement
    block_id: str | None = None      # the open training block this session belongs to
    prescription: list[Exercise] = []  # what that block prescribes for the session


class Rejection(Strict):
    option_id: str
    title: str
    reasons: list[str]


class Decision(Strict):
    """Trace entry: what was chosen for a need and why the rest was not."""

    need_id: str
    title: str
    coach_id: str
    coach_name: str
    chosen: str | None
    chosen_title: str | None
    rejected: list[Rejection]
    notes: list[str] = []


class Change(Strict):
    kind: Literal["added", "removed", "replaced", "moved"]
    need_id: str
    coach_name: str
    before: str | None
    after: str | None
    because: list[str]


class GoalFactor(Strict):
    points: int
    reason: str


class GoalPriority(Strict):
    """One of the athlete's goals, how much it counts today and why."""

    goal: str                  # the catalog name, or the athlete's own words when no coach trains it
    score: int
    factors: list[GoalFactor]
    today: str                 # what the plan does for it, or why nothing
    trained: bool


class Check(Strict):
    id: str
    title: str
    problems: list[str] = []


class Validation(Strict):
    """The separate last look at a finished plan. A plan with a problem is never shown as it was."""

    checks: list[Check]
    fallback: bool = False     # true: the plan was withdrawn and replaced with rest


class Basis(Strict):
    """How much of the append-only history existed when a plan was made. Enough to make it again."""

    observations: int
    records: int


class OptionValue(Strict):
    """One option the optimizer could choose, and how its value was worked out."""
    need_id: str
    need_title: str
    option_id: str
    title: str
    load: int
    benefit: float
    goal: float
    load_cost: float
    uncertainty: float
    total: float
    chosen: bool
    greedy: bool  # what settling one need at a time, in priority order, would have chosen
    requires: list[str] = []
    provides: list[str] = []


class Optimization(Strict):
    method: str
    proven_optimal: bool
    scope: str = ""           # exactly what the optimality proof covers
    objective: float          # total value of the chosen options
    greedy_objective: float   # total value one-need-at-a-time would have reached with the same options
    budget: int
    used: int
    nodes: int                # partial combinations the search looked at
    rounds: int               # solves needed until every chosen option also fitted the day's timeline
    options: list[OptionValue]  # grouped by need, needs in priority order
    provided: list[str] = []    # capabilities finished work had already provided


class SourceReading(Strict):
    metric: str
    label: str
    value: Any
    unit: str = ""
    source: str
    observed_at: datetime
    concern: bool
    reliability: float
    factors: dict[str, float]  # Q, T, P, C, H and M (how directly it measures)


class Conflict(Strict):
    """Sources that disagree about the same thing about the body, and what was done about it."""
    phenomenon: str
    title: str
    safety_critical: bool
    status: Literal["unresolved", "resolved"]
    outcome: str
    readings: list[SourceReading]


class Plan(Strict):
    athlete_id: str
    version: int
    as_of: datetime
    policy_version: str
    coaches: list[str]
    summary: str
    assessment: Assessment
    confidence: str
    coverage: str
    load_used: int
    games: list[datetime]
    actions: list[Action]
    decisions: list[Decision]
    unassigned: list[str]
    changes: list[Change]
    content_hash: str
    disclaimer: str
    priorities: list[GoalPriority] = []
    validation: Validation | None = None
    rules: str = ""             # fingerprint of every rule and coach file used
    basis: Basis | None = None  # None for plans made before this was stored
    optimization: Optimization | None = None
    conflicts: list[Conflict] = []  # sources that disagree; a safety warning among them is never averaged away


# ---- People and history ---------------------------------------------------------

class Person(Strict):
    """Someone who can sign in, and the athletes they are linked to."""

    id: str
    name: str
    role: Literal["athlete", "guardian", "reviewer"]
    athletes: list[str] = []


class Record(Strict):
    """An append-only fact about a goal, task, block, consent or achievement. Current state is derived."""

    kind: str
    at: AwareDatetime
    actor: str
    body: dict[str, Any]


class AuditEntry(Strict):
    at: AwareDatetime
    actor: str
    role: str
    action: str
    allowed: bool
    detail: str = ""
    prev: str = ""   # the hash of this athlete's previous entry: a chain, so a changed or removed entry shows
    hash: str = ""


Snapshot.model_rebuild()
