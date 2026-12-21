"""Sessions, family and privacy, internal review and the campus map."""
from __future__ import annotations

import hashlib
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from ..access import ConsentStatus, Purpose, plan_for_guardian
from ..ai import VERIFY, AICall
from ..brief import TASK as WEEKLY
from ..copilot import REWORD, Article
from ..development import Season
from ..devices import Device, DeviceTaken, devices, link, release
from ..engine import SCHEDULER
from ..models import AuditEntry, Person, Review
from ..narrator import TASK as PLAN_WORDING
from ..passport import Achievement
from ..policy import _read
from ..privacy import cancel_erasure, erasure_status, export, request_erasure
from ..services import ROOT, Services
from .deps import COOKIE, Allowed, current_person, services, session_token, signed_in

log = logging.getLogger("thryve.review")

router = APIRouter(prefix="/api")


class ConsentRequest(BaseModel):
    purpose: Purpose
    granted: bool


class Family(BaseModel):
    name: str
    minor: bool
    games: list[datetime]
    season: Season
    reviews: list[Review]
    consents: list[ConsentStatus]
    achievements: list[Achievement]
    erasure_waiting_on: str | None
    access_log: list[AuditEntry]
    people: dict[str, str]


class Erasure(BaseModel):
    erased: bool
    receipt: str | None
    message: str


class ReviewAudit(BaseModel):
    subject: str
    entry: AuditEntry


# ---- Session -----------------------------------------------------------------------------

@router.get("/session", tags=["account"])
def session(request: Request) -> Person | None:
    """The signed-in person, or null. Asking is not an error."""
    return current_person(request)


@router.delete("/session", tags=["account"], status_code=204)
def sign_out(request: Request, response: Response, s: Services = Depends(services)) -> None:
    s.sessions.end(session_token(request))
    response.delete_cookie(COOKIE)


# ---- Family and privacy ---------------------------------------------------------------------

class DeviceLink(BaseModel):
    source: str
    device_id: str = Field(min_length=1, max_length=120, pattern=r"^[A-Za-z0-9._:-]+$")


@router.get("/athletes/{athlete_id}/devices", tags=["family"])
def list_devices(athlete_id: str, _: Person = Depends(Allowed("devices.read")), s: Services = Depends(services)) -> list[Device]:
    """Devices and services registered to write readings for this athlete, and released ones."""
    return devices(s.store.records(athlete_id, "device"))


@router.post("/athletes/{athlete_id}/devices", tags=["family"])
def register_device(athlete_id: str, body: DeviceLink, person: Person = Depends(Allowed("devices.write")),
                    s: Services = Depends(services)) -> Device:
    """Registers a device so its signed readings are accepted for this athlete. One athlete per device at a time."""
    if body.source not in s.integrations.sources():
        raise HTTPException(422, f"Devices can be registered for {', '.join(s.integrations.sources())}.")
    clock = s.store.clock(athlete_id)
    try:
        return link(s.store, athlete_id, body.source, body.device_id, clock, person.id)
    except DeviceTaken as exc:
        raise HTTPException(409, str(exc)) from None


@router.delete("/athletes/{athlete_id}/devices/{source}/{device_id}", tags=["family"])
def release_device(athlete_id: str, source: str, device_id: str, person: Person = Depends(Allowed("devices.write")),
                   s: Services = Depends(services)) -> dict[str, bool]:
    """Revokes a registration: the device's readings for this athlete are refused from now on. Earlier ones stay."""
    clock = s.store.clock(athlete_id)
    if not release(s.store, athlete_id, source, device_id, clock, person.id):
        raise HTTPException(404, "No such registered device")
    return {"released": True}


@router.get("/athletes/{athlete_id}/family", tags=["family"])
def family(athlete_id: str, person: Person = Depends(Allowed("family.read")), s: Services = Depends(services)) -> Family:
    """Always open to a linked guardian: schedule, safety items, consent and who looked at what."""
    athlete, _ = s.store.athlete(athlete_id)
    plan = s.store.plan(athlete_id) if s.access.consented(athlete_id, "coaching") else None
    if plan and person.role == "guardian":  # the same filter as the guardian's daily plan: private reviews stay private
        plan = plan_for_guardian(plan, s.engine.policy, {c.spec.id: c.spec.name for c in s.engine.coaches.all()})
    waiting = erasure_status(s.store, athlete_id)
    log = [entry for _, entry in s.store.audit(athlete_id, 60)
           if person.role != "guardian" or entry.action != "coaches.write"]  # it could reveal the private coach
    return Family(
        name=athlete.display_name, minor=athlete.age < 18, games=s.engine.snapshot(athlete_id).games,
        season=s.development.season(athlete_id), reviews=plan.assessment.reviews if plan else [],
        consents=s.access.consents(athlete_id),
        achievements=[a for a in s.passport.achievements(athlete_id) if a.visibility == "family" and a.status == "valid"]
        if s.access.consented(athlete_id, "development") else [],
        erasure_waiting_on={"athlete": "guardian", "guardian": "athlete"}.get(waiting),
        access_log=log,
        people=_names(s, athlete_id, log))


def _names(s: Services, athlete_id: str, log: list) -> dict[str, str]:
    """Names for this athlete's people only: linked people and anyone in its own access log. Never the whole
    directory, so one family cannot see who else is signed up.
    """
    shown = {e.actor for e in log}
    return {p.id: p.name for p in s.store.people() if athlete_id in p.athletes or p.id == athlete_id or p.id in shown} \
        | {SCHEDULER: "Thryve"}


@router.put("/athletes/{athlete_id}/consents", tags=["family"])
def consent(athlete_id: str, body: ConsentRequest, person: Person = Depends(Allowed("consent.write")),
            s: Services = Depends(services)) -> list[ConsentStatus]:
    with s.store.transaction():
        paused = not s.access.consented(athlete_id, "coaching")
        s.access.set_consent(athlete_id, person, body.purpose, body.granted)
        if paused or body.purpose == "development":  # plans are not kept up to date while coaching is off, and tests rank goals
            s.engine.refresh(athlete_id)
    return s.access.consents(athlete_id)


@router.get("/athletes/{athlete_id}/export", tags=["family"])
def export_data(athlete_id: str, response: Response, _: Person = Depends(Allowed("data.export")),
                s: Services = Depends(services)) -> dict[str, Any]:
    response.headers["Content-Disposition"] = 'attachment; filename="thryve-export.json"'
    return export(s.store, athlete_id)


@router.post("/athletes/{athlete_id}/erasure", tags=["family"])
def erase(athlete_id: str, person: Person = Depends(Allowed("data.erase")), s: Services = Depends(services)) -> Erasure:
    receipt = request_erasure(s.store, athlete_id, person)
    if receipt:
        s.forget_text()
        return Erasure(erased=True, receipt=receipt, message="Everything about this athlete has been deleted.")
    other = {"athlete": "guardian", "guardian": "athlete"}[person.role]
    return Erasure(erased=False, receipt=None, message=f"Waiting for the {other} to confirm.")


@router.delete("/athletes/{athlete_id}/erasure", tags=["family"])
def cancel(athlete_id: str, person: Person = Depends(Allowed("data.erase")), s: Services = Depends(services)) -> Erasure:
    cancel_erasure(s.store, athlete_id, person)
    return Erasure(erased=False, receipt=None, message="The deletion request was cancelled.")


# ---- Internal review ---------------------------------------------------------------------------

def reviewer(person: Person = Depends(signed_in)) -> Person:
    if person.role != "reviewer":
        raise HTTPException(403, "Only an internal reviewer can see this.")
    return person


@router.get("/review/knowledge", tags=["review"])
def knowledge(_: Person = Depends(reviewer), s: Services = Depends(services)) -> list[Article]:
    return s.knowledge


@router.get("/review/audit", tags=["review"])
def audit(_: Person = Depends(reviewer), s: Services = Depends(services)) -> list[ReviewAudit]:
    """Who did what, without saying whose data it was or naming the person."""
    def alias(value: str) -> str:
        return hashlib.sha256(f"{s.sessions.salt}:{value}".encode()).hexdigest()[:8]
    return [ReviewAudit(subject=alias(athlete), entry=e.model_copy(update={"actor": alias(e.actor)})) for athlete, e in s.store.audit(None, 100)]


@router.get("/review/audit/verify", tags=["review"])
def verify_audit(_: Person = Depends(reviewer), s: Services = Depends(services)) -> dict[str, Any]:
    """Recomputes every athlete's audit hash chain. Broken chains are named by alias only."""
    checked, broken = s.store.verify_audit()
    alias = lambda value: hashlib.sha256(f"{s.sessions.salt}:{value}".encode()).hexdigest()[:8]  # noqa: E731
    return {"entries": checked, "intact": not broken, "broken": [alias(a) for a in broken]}


class AIActivity(BaseModel):
    connected: bool
    tasks: dict[str, int]        # prompt name -> version in use
    calls: list[AICall]


@router.get("/review/ai", tags=["review"])
def ai_activity(_: Person = Depends(reviewer), s: Services = Depends(services)) -> AIActivity:
    """Which prompts ran and how they ended. The content is never stored."""
    tasks = (PLAN_WORDING, REWORD, WEEKLY, VERIFY, s.copilot.understand, s.checkin.task)
    return AIActivity(connected=s.ai.connected, tasks={t.id: t.version for t in tasks}, calls=s.store.ai_calls(100))


class EventsHealth(BaseModel):
    pending: int
    delivered: int
    dead: int
    skipped: int
    handlers: list[str]
    running: bool
    dead_letters: list[dict]


@router.get("/review/events", tags=["review"])
def events_health(_: Person = Depends(reviewer), s: Services = Depends(services)) -> EventsHealth:
    """How far domain events have been delivered, and which failed for good. No payloads and no athletes."""
    dead = [{"seq": seq, "attempts": n, "error": error, "type": kind} for seq, n, error, kind in s.store.dead_letters()]
    return EventsHealth(**s.events.health(), dead_letters=dead)


@router.post("/review/events/retry", tags=["review"])
def retry_events(_: Person = Depends(reviewer), s: Services = Depends(services)) -> dict[str, int]:
    """Puts dead-lettered events back in the queue, after their cause has been fixed."""
    revived = s.store.revive()
    report = s.events.dispatch()
    return {"revived": revived, "delivered": report.delivered}


@router.post("/review/events/{seq}/skip", tags=["review"])
def skip_event(seq: int, person: Person = Depends(reviewer), s: Services = Depends(services)) -> dict[str, int]:
    """Marks a dead letter as never to be delivered. Until then (or a retry), that athlete's later events wait
    behind it. The event stays in the history.
    """
    if not s.store.skip(seq):
        raise HTTPException(404, "No dead letter with that number")
    log.info("dead letter %s skipped by a reviewer", seq)
    return {"skipped": seq, "delivered": s.events.dispatch().delivered}


@router.post("/review/events/rebuild", tags=["review"])
def rebuild_notifications(_: Person = Depends(reviewer), s: Services = Depends(services)) -> dict[str, int]:
    """Replay: drops the notifications projection and rebuilds it from the full event history."""
    return {"replayed": s.events.rebuild("notifications").delivered}


class TaskReport(BaseModel):
    task: str
    version: int
    prompt: str
    calls: int
    outcomes: dict[str, int]
    used_share: float
    p50_ms: int
    p95_ms: int
    tokens_in: int
    tokens_out: int
    cost_usd: float


class AIReport(BaseModel):
    connected: bool
    model: str
    limits: dict[str, float]
    spent_24h_usd: float
    calls_24h: int
    tasks: list[TaskReport]
    guard_cases: int
    guard_failures: list[str]   # adversarial rewrites the fixed rules let through, or honest ones they refused


@router.get("/review/ai/report", tags=["review"])
def ai_report(_: Person = Depends(reviewer), s: Services = Depends(services)) -> AIReport:
    """How each prompt behaves in use (from the trace, which holds no content), and the offline adversarial
    evaluation of the output guards.
    """
    from statistics import quantiles
    from ..ai import ATHLETE_LIMIT, DAILY_COST, DAILY_LIMIT, MODEL
    from ..evals import guard_problems
    tasks = {t.id: t for t in (PLAN_WORDING, REWORD, WEEKLY, VERIFY, s.copilot.understand, s.checkin.task)}
    calls = s.store.ai_calls(2000)
    rows = []
    for task_id in sorted({c.task for c in calls} | set(tasks)):
        mine = [c for c in calls if c.task == task_id]
        times = sorted(c.ms for c in mine) or [0]
        cut = quantiles(times, n=20, method="inclusive") if len(times) > 1 else [times[0]] * 19
        outcomes = {o: sum(c.outcome == o for c in mine) for o in ("used", "rejected", "failed", "not_sent")}
        task = tasks.get(task_id)
        rows.append(TaskReport(task=task_id, version=task.version if task else 0, prompt=task.fingerprint if task else "",
                               calls=len(mine), outcomes=outcomes, used_share=round(outcomes["used"] / len(mine), 2) if mine else 0.0,
                               p50_ms=round(cut[9]), p95_ms=round(cut[18]), tokens_in=sum(c.tokens_in for c in mine),
                               tokens_out=sum(c.tokens_out for c in mine), cost_usd=round(sum(c.cost_usd for c in mine), 4)))
    day = datetime.now(timezone.utc) - timedelta(days=1)
    cases, failures = guard_problems()
    return AIReport(connected=s.ai.connected, model=MODEL,
                    limits={"calls_per_day": DAILY_LIMIT, "calls_per_athlete_per_day": ATHLETE_LIMIT, "usd_per_day": DAILY_COST},
                    spent_24h_usd=round(s.store.ai_cost_since(day), 4), calls_24h=s.store.ai_calls_since(day),
                    tasks=rows, guard_cases=cases, guard_failures=failures)


# ---- Campus -----------------------------------------------------------------------------

@router.get("/campus", tags=["campus"])
def campus() -> list[dict[str, str]]:
    return _read(ROOT / "policies" / "campus.yaml")["buildings"]
