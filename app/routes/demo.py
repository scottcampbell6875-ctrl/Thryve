"""Demo controls. Added to the app only in demo mode, because they open the app without a password.

Sign-in here is a list of invented people. A real deployment sets THRYVE_DEMO_MODE=off, which leaves every
route in this file out of the app, and connects an identity provider instead.
"""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field

from ..access import SESSION_SECONDS
from ..engine import IngestResult
from ..models import EventResult, Person, Plan
from ..onboarding import Created, NewProfile, create
from ..services import Services
from .deps import COOKIE, services, signed_in

router = APIRouter(prefix="/api")


class SignIn(BaseModel):
    person_id: str


class ScenarioResult(BaseModel):
    events: list[EventResult]
    plan_changed: bool
    plan: Plan | None


class TimePasses(BaseModel):
    hours: int = Field(ge=1, le=72)


class Play(BaseModel):
    on: bool


class PlayStatus(BaseModel):
    playing: bool
    clock: datetime | None


# ---- Sign-in (demo identities only) ----------------------------------------------------------

@router.get("/people", tags=["account"])
def people(s: Services = Depends(services)) -> list[dict[str, str | bool]]:
    """Everyone who can sign in. `demo` marks the invented people the scenarios are written for."""
    invented = {p["id"] for p in s.demo.people["people"]}
    return [{"id": p.id, "name": p.name, "role": p.role, "demo": p.id in invented} for p in s.store.people()]


@router.post("/profiles", tags=["account"], status_code=201)
def create_profile(body: NewProfile, response: Response, s: Services = Depends(services)) -> Created:
    """Sets up a new athlete by hand and signs them in. Under 18, a guardian account is created too, and daily
    coaching waits for the guardian's consent. Simulated time starts where the demo clock is."""
    seed = s.demo.seed["athlete"]["id"]
    clock = s.store.athlete(seed)[1] if seed in s.store.athletes() else datetime.fromisoformat(s.demo.seed["clock"])
    with s.store.transaction():  # the profile and its first plan together, or neither
        created = create(s.store, body, clock)
        s.engine.refresh(created.athlete.athletes[0])  # the first plan, once every consent it needs is in
    response.set_cookie(COOKIE, s.sessions.issue(created.athlete.id), max_age=SESSION_SECONDS, httponly=True, samesite="strict")
    return created


@router.post("/session", tags=["account"])
def sign_in(body: SignIn, response: Response, s: Services = Depends(services)) -> Person:
    person = s.store.person(body.person_id)
    if person is None:
        raise HTTPException(404, "Person not found")
    response.set_cookie(COOKIE, s.sessions.issue(person.id), max_age=SESSION_SECONDS, httponly=True, samesite="strict")
    return person


@router.get("/demo/scenarios", tags=["demo"])
def scenarios(s: Services = Depends(services)) -> list[dict[str, str]]:
    return [{k: row[k] for k in ("id", "title", "description")} for row in s.demo.scenarios.values()]


@router.post("/demo/scenarios/{scenario_id}", tags=["demo"])
def run_scenario(scenario_id: str, person: Person = Depends(signed_in), s: Services = Depends(services)) -> ScenarioResult:
    """Plays simulated data in. Only the athlete's own session gets the plan back."""
    if scenario_id not in s.demo.scenarios:
        raise HTTPException(404, "Scenario not found")
    _may_simulate(s, person)
    return _simulated(s.demo.apply(scenario_id), person)


@router.post("/demo/clock", tags=["demo"])
def advance_clock(body: TimePasses, person: Person = Depends(signed_in), s: Services = Depends(services)) -> ScenarioResult:
    """Moves simulated time on. Readings expire, games come closer and the day can end."""
    _may_simulate(s, person)
    return _simulated(s.demo.advance(body.hours), person)


def _may_simulate(s: Services, person: Person) -> None:
    """Scenarios and simulated time change the demo athlete's record, so only that athlete and their guardian
    may use them, and only while daily coaching is on.
    """
    seed = s.demo.seed["athlete"]["id"]
    if seed not in person.athletes:
        raise HTTPException(403, "Scenarios and simulated time are written for the demo athlete. Sign in as a demo person to use them.")
    if not s.access.consented(seed, "coaching"):
        raise HTTPException(403, "Daily coaching is off. Turn it on in Family and privacy, or reset the demo.")


def _simulated(result: IngestResult, person: Person) -> ScenarioResult:
    return ScenarioResult(events=result.events, plan_changed=result.plan_changed, plan=result.plan if person.role == "athlete" else None)


@router.post("/demo/reset", tags=["demo"], status_code=204)
def reset(s: Services = Depends(services)) -> None:
    s.scheduler.play(False)
    s.demo.reset()
    s.forget_text()


# ---- Play: the scheduler moves simulated time ------------------------------------------------

@router.post("/demo/play", tags=["demo"])
def play(body: Play, person: Person = Depends(signed_in), s: Services = Depends(services)) -> PlayStatus:
    """While it plays, the background scheduler moves time on an hour every two seconds, and re-plans by itself."""
    if body.on:
        _may_simulate(s, person)
    s.scheduler.play(body.on)
    return _status(s, person)


@router.get("/demo/play", tags=["demo"])
def play_status(person: Person = Depends(signed_in), s: Services = Depends(services)) -> PlayStatus:
    return _status(s, person)


def _status(s: Services, person: Person) -> PlayStatus:
    clock = s.store.athlete(person.athletes[0])[1] if person.athletes else None
    return PlayStatus(playing=s.scheduler.playing, clock=clock)
