"""The daily engine: profile, readings, plans and coaches."""
from __future__ import annotations

from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, Response
from pydantic import AwareDatetime, BaseModel, Field, field_validator

from ..access import plan_for_guardian, private_coaches, snapshot_for_guardian
from ..baselines import PersonalRange, personal_ranges
from ..brief import Brief, Summary
from ..checkin import Draft
from ..engine import SYSTEM, IngestResult
from ..events import AthleteEvent
from ..optimizer import WhatIf, what_if
from ..state import AthleteState
from ..models import Person, Plan, Snapshot, SourceEvent
from ..narrator import NarrativeResult
from ..services import Services
from ..trust import person_may_send
from .deps import Allowed, found, services

router = APIRouter(prefix="/api")
Version = Annotated[int, Path(ge=1, le=10**9)]
LONGEST_STEP = timedelta(days=31)


class IngestRequest(BaseModel):
    events: list[SourceEvent] = Field(min_length=1, max_length=100)
    as_of: AwareDatetime | None = Field(default=None, description="Simulated current time. Defaults to the athlete's clock.")

    @field_validator("events")
    @classmethod
    def own_ids(cls, events: list[SourceEvent]) -> list[SourceEvent]:
        if any(e.event_id.startswith(SYSTEM) for e in events):  # it could block an event the app needs to make
            raise ValueError(f"event ids starting with {SYSTEM} are reserved")
        return events


class CoachUpdate(BaseModel):
    enabled: bool


class CoachInfo(BaseModel):
    id: str
    name: str
    enabled: bool
    color: int
    reads: list[str]


def _plan(s: Services, person: Person, athlete_id: str, version: int | None = None) -> Plan:
    plan = s.store.plan(athlete_id, version)
    if plan is None:
        raise HTTPException(404, "Plan not found")
    if person.role != "guardian":
        return plan
    return plan_for_guardian(plan, s.engine.policy, {c.spec.id: c.spec.name for c in s.engine.coaches.all()})


@router.get("/athletes/{athlete_id}/profile", tags=["daily"])
def profile(athlete_id: str, person: Person = Depends(Allowed("plan.read")), s: Services = Depends(services)) -> Snapshot:
    snapshot = s.engine.snapshot(athlete_id)
    return snapshot_for_guardian(snapshot, s.engine.policy) if person.role == "guardian" else snapshot


@router.get("/athletes/{athlete_id}/baselines", tags=["daily"])
def baselines(athlete_id: str, person: Person = Depends(Allowed("baselines.read")), s: Services = Depends(services)) -> list[PersonalRange]:
    """What is usual for this athlete, per current numeric reading. Information only; never changes the plan.
    Only the athlete sees it, since it is an inference about them.
    """
    clock = s.store.clock(athlete_id)
    errors = {p.metric: p.error for p in s.development.policy.protocols}
    return personal_ranges(s.store.observations(athlete_id), clock, s.engine.policy, errors)


@router.post("/athletes/{athlete_id}/observations", tags=["daily"])
def ingest(athlete_id: str, request: IngestRequest, person: Person = Depends(Allowed("plan.write")),
           s: Services = Depends(services), if_match: str | None = Header(None)) -> IngestResult:
    """Record source events and re-evaluate. Resending an event_id is safe. With `If-Match: "<state revision>"` (the
    ETag of GET /state) the request is refused (412) if the athlete's state changed since then."""
    clock = s.store.clock(athlete_id)
    if request.as_of and not s.demo_mode:  # simulated time is a demo tool; a real service uses its own clock
        raise HTTPException(422, "as_of is only accepted in demo mode.")
    if request.as_of and not clock <= request.as_of <= clock + LONGEST_STEP:
        raise HTTPException(422, f"as_of must be between the athlete's clock and {LONGEST_STEP.days} days after it.")
    if refused := sorted({e.source for e in request.events if not person_may_send(e.source)}):
        raise HTTPException(403, f"Readings from {', '.join(refused)} come only from the connected device or service, "
                                 "not from a person. Nothing was recorded.")
    # A person cannot vouch for their own data: claims such as "verified_by" are dropped here.
    events = [e.model_copy(update={"device": {"submitted_by": person.role}}) for e in request.events]
    with s.store.transaction():
        s.check_revision(athlete_id, if_match)
        return s.engine.ingest(athlete_id, events, request.as_of)


@router.get("/athletes/{athlete_id}/state", tags=["daily"])
def athlete_state(athlete_id: str, response: Response, _: Person = Depends(Allowed("state.read")),
                  s: Services = Depends(services)) -> AthleteState:
    """The athlete-state model: estimates, uncertainty, trends, shifts, risks and conflicts per domain.
    Information only. The ETag is the state revision, for If-Match on writes.
    """
    state = s.athlete_state(athlete_id)
    response.headers["ETag"] = f'"{state.revision}"'
    return state


@router.get("/athletes/{athlete_id}/optimizer", tags=["daily"])
def optimizer_what_if(athlete_id: str, budget: Annotated[int | None, Query(ge=0, le=2000)] = None,
                      _: Person = Depends(Allowed("optimizer.read")),
                      s: Services = Depends(services)) -> WhatIf:
    """Today's candidate options under a different shared budget: what the optimizer and one-need-at-a-time choose."""
    plan = s.store.plan(athlete_id)
    if plan is None or plan.optimization is None:
        raise HTTPException(404, "No optimized plan yet")
    return what_if(plan.optimization, plan.optimization.budget if budget is None else budget)


@router.get("/athletes/{athlete_id}/events", tags=["daily"])
def athlete_events(athlete_id: str, after: Annotated[int, Query(ge=0)] = 0, _: Person = Depends(Allowed("events.read")),
                   s: Services = Depends(services)) -> list[AthleteEvent]:
    """The athlete's domain events, oldest first, in their canonical envelope."""
    return [AthleteEvent.model_validate(body) for _, body in s.store.domain_events(athlete_id, after=after, limit=200)]


@router.get("/athletes/{athlete_id}/notifications", tags=["daily"])
def notifications(athlete_id: str, person: Person = Depends(Allowed("notifications.read")),
                  s: Services = Depends(services)) -> list[dict]:
    """Built from domain events by the notifications projection. A guardian sees schedule, safety and consent only."""
    return s.store.notifications(athlete_id, "guardian" if person.role == "guardian" else "athlete")


@router.get("/athletes/{athlete_id}/plans/latest", tags=["daily"])
def latest_plan(athlete_id: str, person: Person = Depends(Allowed("plan.read")), s: Services = Depends(services)) -> Plan:
    return _plan(s, person, athlete_id)


@router.get("/athletes/{athlete_id}/plans/{version}", tags=["daily"])
def plan_version(athlete_id: str, version: Version, person: Person = Depends(Allowed("plan.read")),
                 s: Services = Depends(services)) -> Plan:
    return _plan(s, person, athlete_id, version)


@router.get("/athletes/{athlete_id}/plans/{version}/narrative", tags=["daily"])
def narrative(athlete_id: str, version: Version, person: Person = Depends(Allowed("plan.read")),
              s: Services = Depends(services)) -> NarrativeResult:
    plan = _plan(s, person, athlete_id, version)
    return s.narrator.narrate(plan, s.permit(person, athlete_id))


class Replay(BaseModel):
    version: int
    same: bool               # the plan made again is identical to the one that was shown
    rules: str               # fingerprint of the rules it was made with
    rules_still_in_use: bool
    readings_used: int
    readings_since: int      # arrived later, so left out
    plan: Plan


@router.get("/athletes/{athlete_id}/plans/{version}/replay", tags=["daily"])
def replay(athlete_id: str, version: Version, person: Person = Depends(Allowed("plan.replay")), s: Services = Depends(services)) -> Replay:
    """Makes an old plan again from what was known then and the rules used then, and compares the two."""
    old = _plan(s, person, athlete_id, version)
    try:
        again = s.engine.replay(athlete_id, version)
    except LookupError as exc:
        raise HTTPException(409, f"{exc}.") from None
    return Replay(version=version, same=again.content_hash == old.content_hash, rules=old.rules,
                  rules_still_in_use=old.rules == s.engine.rules()[0], readings_used=old.basis.observations,
                  readings_since=len(s.store.observations(athlete_id)) - old.basis.observations, plan=again)


# ---- Check-in in the athlete's own words, and the weekly brief -----------------------------

class Words(BaseModel):
    text: str = Field(min_length=1, max_length=600)


@router.post("/athletes/{athlete_id}/checkin/draft", tags=["daily"])
def draft_checkin(athlete_id: str, body: Words, person: Person = Depends(Allowed("plan.write")), s: Services = Depends(services)) -> Draft:
    """Finds readings in plain words. Saves nothing: the athlete confirms, then sends them as observations."""
    return s.checkin.read(athlete_id, body.text, s.permit(person, athlete_id))


@router.get("/athletes/{athlete_id}/brief", tags=["daily"])
def weekly_brief(athlete_id: str, _: Person = Depends(Allowed("brief.read")), s: Services = Depends(services)) -> Brief:
    return s.briefs.facts(athlete_id)


@router.get("/athletes/{athlete_id}/brief/summary", tags=["daily"])
def weekly_summary(athlete_id: str, person: Person = Depends(Allowed("brief.read")), s: Services = Depends(services)) -> Summary:
    """The same facts as a paragraph. Separate, so the facts never wait for a model."""
    return s.briefs.summary(athlete_id, s.permit(person, athlete_id))


@router.get("/athletes/{athlete_id}/coaches", tags=["daily"])
def coaches(athlete_id: str, person: Person = Depends(Allowed("plan.read")), s: Services = Depends(services)) -> list[CoachInfo]:
    switches = s.engine.coach_switches(athlete_id)
    hidden = private_coaches(s.engine.policy) if person.role == "guardian" else set()
    return [CoachInfo(enabled=switches[c.spec.id], **c.spec.model_dump(include={"id", "name", "color", "reads"}))
            for c in s.engine.coaches.all() if c.spec.id not in hidden]


@router.patch("/athletes/{athlete_id}/coaches/{coach_id}", tags=["daily"])
def update_coach(athlete_id: str, coach_id: str, update: CoachUpdate, person: Person = Depends(Allowed("coaches.write")),
                 s: Services = Depends(services)) -> IngestResult:
    with found("Coach"):
        s.engine.coaches.get(coach_id)
    return s.engine.set_coach(athlete_id, coach_id, update.enabled, person.id)
