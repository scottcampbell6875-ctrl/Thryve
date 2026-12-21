"""Profile and onboarding, the data sources view, and guided training sessions."""
from __future__ import annotations

from fastapi import APIRouter, Depends

from .. import onboarding, sources
from ..access import private_metrics
from ..devices import devices
from ..models import Person
from ..onboarding import Onboarding, ProfileDetails, ProfileUpdate
from ..services import Services
from ..sessions import Discomfort, Reassessment, SessionFinish, SessionStart, SessionView, StepResult
from ..sources import SourceStatus
from .deps import Allowed, found, services

router = APIRouter(prefix="/api/athletes/{athlete_id}")


@router.get("/onboarding", tags=["profile"])
def onboarding_status(athlete_id: str, _: Person = Depends(Allowed("profile.read")), s: Services = Depends(services)) -> Onboarding:
    return onboarding.status(s.store, athlete_id)


@router.put("/profile", tags=["profile"])
def update_profile(athlete_id: str, body: ProfileUpdate, person: Person = Depends(Allowed("profile.write")),
                   s: Services = Depends(services)) -> ProfileDetails:
    """Position, level, experience, height and weight. Age comes from the record and is not edited here."""
    with s.store.transaction():
        return onboarding.update(s.store, athlete_id, body, person.id)


@router.post("/onboarding/complete", tags=["profile"])
def finish_onboarding(athlete_id: str, person: Person = Depends(Allowed("profile.write")), s: Services = Depends(services)) -> Onboarding:
    """Marks onboarding done and makes a fresh plan from everything set up so far."""
    with s.store.transaction():
        onboarding.complete(s.store, athlete_id, person.id)
        s.engine.refresh(athlete_id)
    return onboarding.status(s.store, athlete_id)


@router.get("/sources", tags=["profile"])
def data_sources(athlete_id: str, person: Person = Depends(Allowed("sources.read")), s: Services = Depends(services)) -> list[SourceStatus]:
    """Each source with its latest readings, warnings, provenance and confidence. All demo data is simulated."""
    plan = s.store.plan(athlete_id)
    hidden = set() if person.role == "athlete" else private_metrics(s.engine.policy)
    return sources.build(s.engine.snapshot(athlete_id), plan.assessment if plan else None, list(s.store.observations(athlete_id)),
                         devices(s.store.records(athlete_id, "device")), s.engine.policy, s.demo_mode, hidden)


@router.get("/sessions/{action_id}", tags=["daily"])
def session(athlete_id: str, action_id: str, _: Person = Depends(Allowed("session.write")),
            s: Services = Depends(services)) -> SessionView:
    """The steps of a planned session with instructions and approved easier versions."""
    return s.workouts.view(athlete_id, action_id)


@router.post("/sessions/start", tags=["daily"])
def start_session(athlete_id: str, body: SessionStart, person: Person = Depends(Allowed("session.write")),
                  s: Services = Depends(services)) -> SessionView:
    return s.workouts.start(athlete_id, body, person.id)


@router.post("/sessions/step", tags=["daily"])
def record_step(athlete_id: str, body: StepResult, person: Person = Depends(Allowed("session.write")),
                s: Services = Depends(services)) -> SessionView:
    """Marks one step as done, done as its approved easier version, or skipped, with an approved reason."""
    return s.workouts.record_step(athlete_id, body, person.id)


@router.post("/sessions/finish", tags=["daily"])
def finish_session(athlete_id: str, body: SessionFinish, person: Person = Depends(Allowed("session.write")),
                   s: Services = Depends(services)) -> Reassessment:
    """Records what was done and how hard it felt, then re-plans and says what changed. A hard session is logged as heavy legs."""
    return s.workouts.finish(athlete_id, body, person.id)


@router.post("/sessions/discomfort", tags=["daily"])
def report_discomfort(athlete_id: str, body: Discomfort, person: Person = Depends(Allowed("session.write")),
                      s: Services = Depends(services)) -> Reassessment:
    """Stops the session and records a pain report, so training comes off the plan until it is cleared."""
    return s.workouts.discomfort(athlete_id, body, person.id)
