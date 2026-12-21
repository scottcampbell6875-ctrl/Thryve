"""Home, development loop, goals, Passport and Copilot."""
from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, Field

from ..actions import Feedback, NextActions
from ..copilot import Answer
from ..development import Block, Choice, DevelopmentView, Learning, Season
from ..engine import IngestResult
from ..goals import Debrief, DoneEarlier, Goal, GoalStatus, TaskUpdate
from ..journeys import Journey, progress
from ..models import Person
from ..passport import Achievement, Passport
from ..services import Services
from .deps import Allowed, found, services

router = APIRouter(prefix="/api/athletes/{athlete_id}")


class Home(BaseModel):
    as_of: datetime
    season: Season
    next: NextActions
    tasks: dict[str, str]
    done_earlier: list[DoneEarlier]
    goals: list[GoalStatus]
    journeys: list[Journey]
    block: Block | None
    awaiting_debrief: list[datetime]
    achievements: list[Achievement]


class FeedbackRequest(BaseModel):
    action_id: str
    kind: Feedback


class DisputeRequest(BaseModel):
    event_id: str
    metric: str
    open: bool = True


class StartRequest(BaseModel):
    spec_id: str


class DecisionRequest(BaseModel):
    block_id: str
    decision: Choice


class SeasonRequest(BaseModel):
    mode: Literal["auto", "in_season", "preseason", "postseason", "offseason", "unavailable"]


class AchievementRequest(BaseModel):
    id: str
    visibility: Literal["private", "family"] | None = None
    withdrawn: bool | None = None


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=500)


# ---- Home -------------------------------------------------------------------------------

@router.get("/home", tags=["home"])
def home(athlete_id: str, _: Person = Depends(Allowed("home.read")), s: Services = Depends(services)) -> Home:
    """Development items are left out while development history is switched off."""
    tracked = s.access.consented(athlete_id, "development")
    blocks = s.development.blocks(athlete_id) if tracked else []
    return Home(
        as_of=s.store.athlete(athlete_id)[1], season=s.development.season(athlete_id), next=s.advisor.next(athlete_id),
        tasks=s.goals.task_states(athlete_id), done_earlier=s.goals.done_earlier(athlete_id), goals=s.goals.all(athlete_id),
        journeys=[progress(j, s.development, athlete_id) for j in s.journeys] if tracked else [],
        block=next((b for b in blocks if b.status != "closed"), None),
        awaiting_debrief=s.goals.awaiting_debrief(athlete_id),
        achievements=[a for a in s.passport.achievements(athlete_id) if a.status == "valid"][:3] if tracked else [])


@router.post("/feedback", tags=["home"])
def feedback(athlete_id: str, body: FeedbackRequest, person: Person = Depends(Allowed("home.read")),
             s: Services = Depends(services)) -> NextActions:
    return s.advisor.feedback(athlete_id, body.action_id, body.kind, person.id)


@router.post("/tasks", tags=["home"])
def task(athlete_id: str, body: TaskUpdate, person: Person = Depends(Allowed("plan.write")),
         s: Services = Depends(services), if_match: str | None = Header(None)) -> dict[str, str]:
    """With `If-Match: "<state revision>"`, refused (412) if the athlete's state changed since that revision."""
    with s.store.transaction():
        s.check_revision(athlete_id, if_match)
        return s.goals.update_task(athlete_id, body, person.id)


@router.put("/goals", tags=["home"])
def save_goal(athlete_id: str, goal: Goal, person: Person = Depends(Allowed("goals.write")),
              s: Services = Depends(services)) -> GoalStatus:
    return s.goals.save(athlete_id, goal, person.id)


class Focus(BaseModel):
    chosen: list[str]     # most important first
    available: list[str]
    areas: dict[str, str] = {}  # goal -> speed, vertical_jump, agility or skills


class FocusRequest(BaseModel):
    goals: list[Annotated[str, Field(min_length=1, max_length=120)]] = Field(min_length=1, max_length=5)


@router.get("/focus", tags=["home"])
def focus(athlete_id: str, _: Person = Depends(Allowed("home.read")), s: Services = Depends(services)) -> Focus:
    chosen = s.goals.focus(athlete_id)
    catalog = s.engine.policy.goals.catalog
    return Focus(chosen=chosen, available=[g.label for g in catalog if g.label not in chosen], areas={g.label: g.area for g in catalog})


@router.put("/focus", tags=["home"])
def set_focus(athlete_id: str, body: FocusRequest, person: Person = Depends(Allowed("goals.write")),
              s: Services = Depends(services)) -> IngestResult:
    """What to work on, most important first. It decides where training time goes and never changes a limit."""
    return s.goals.set_focus(athlete_id, body.goals, person.id)


@router.post("/debrief", tags=["home"])
def debrief(athlete_id: str, body: Debrief, person: Person = Depends(Allowed("plan.write")),
            s: Services = Depends(services)) -> IngestResult:
    return s.goals.save_debrief(athlete_id, body, person.id)


@router.put("/season", tags=["home"])
def season(athlete_id: str, body: SeasonRequest, person: Person = Depends(Allowed("plan.write")),
           s: Services = Depends(services)) -> Season:
    return s.development.set_season(athlete_id, body.mode, person.id)


# ---- Development ---------------------------------------------------------------------------

@router.get("/development", tags=["development"])
def development(athlete_id: str, _: Person = Depends(Allowed("development.read")), s: Services = Depends(services)) -> DevelopmentView:
    return s.development.view(athlete_id)


@router.post("/blocks", tags=["development"])
def start_block(athlete_id: str, body: StartRequest, person: Person = Depends(Allowed("development.write")),
                s: Services = Depends(services)) -> Block:
    with found("Training block"):
        s.development.policy.intervention(body.spec_id)
    return s.development.start(athlete_id, body.spec_id, person.id)


@router.post("/blocks/decision", tags=["development"])
def decide(athlete_id: str, body: DecisionRequest, person: Person = Depends(Allowed("development.write")),
           s: Services = Depends(services)) -> Learning:
    with found("Training block"):
        s.development.block(athlete_id, body.block_id)
    return s.development.decide(athlete_id, body.block_id, body.decision, person.id)


@router.post("/disputes", tags=["development"])
def dispute(athlete_id: str, body: DisputeRequest, person: Person = Depends(Allowed("development.write")),
            s: Services = Depends(services)) -> dict[str, bool]:
    """Flags a reading as wrong. The reading stays, and the daily safety limits still use it."""
    s.goals.dispute(athlete_id, body.event_id, body.metric, body.open, person.id)
    return {"disputed": body.open}


# ---- Passport and Stadium ---------------------------------------------------------------------

@router.get("/passport", tags=["passport"])
def passport(athlete_id: str, person: Person = Depends(Allowed("passport.read")), s: Services = Depends(services)) -> Passport:
    view = s.passport.view(athlete_id)
    if person.role == "guardian":
        view.facts = [f for f in view.facts if not f.private]
        view.achievements = [a for a in view.achievements if a.visibility == "family" and a.status == "valid"]
    return view


@router.post("/achievements", tags=["passport"])
def achievement(athlete_id: str, body: AchievementRequest, person: Person = Depends(Allowed("passport.write")),
                s: Services = Depends(services)) -> list[Achievement]:
    return s.passport.choose(athlete_id, body.id, person.id, **body.model_dump(exclude={"id"}, exclude_none=True))


# ---- Copilot -------------------------------------------------------------------------------------

@router.post("/copilot", tags=["copilot"])
def copilot(athlete_id: str, body: Question, person: Person = Depends(Allowed("copilot.use")), s: Services = Depends(services)) -> Answer:
    """The question is not stored, and neither it nor its topic appears in the audit log a guardian can read."""
    return s.copilot.ask(athlete_id, body.question, s.permit(person, athlete_id))


class AIHelp(BaseModel):
    connected: bool
    understanding: bool
    wording: bool


@router.get("/ai", tags=["copilot"])
def ai_help(athlete_id: str, person: Person = Depends(Allowed("copilot.use")), s: Services = Depends(services)) -> AIHelp:
    permit = s.permit(person, athlete_id)
    return AIHelp(connected=s.ai.connected, understanding=permit.understanding, wording=permit.wording)
