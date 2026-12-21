"""Goals, completed tasks, disputes and the post-game debrief.

Each change is an appended record. Only the athlete changes a goal, and flagging a reading as
wrong never edits it.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Literal

from pydantic import Field

from .access import Access
from .development import Development
from .engine import SYSTEM, IngestResult
from .errors import NotAllowed, NotFound
from .models import SourceEvent, Strict
from .priorities import focus

State = Literal["not_started", "active", "blocked", "on_track", "at_risk", "achieved", "revised", "retired"]


class Goal(Strict):
    id: str = Field(min_length=1, max_length=60)
    level: Literal["north_star", "season", "development"]
    title: str = Field(min_length=1, max_length=120)
    state: State = "active"
    metric: str | None = None
    target: float | None = None
    by: date | None = None


class GoalStatus(Strict):
    goal: Goal
    evidence: str
    suggested_state: State | None  # a suggestion only; the athlete decides


class TaskUpdate(Strict):
    action_id: str
    status: Literal["done", "skipped", "open"]
    plan_version: int | None = None  # the plan the person was looking at. A stale screen is refused, not guessed at


class DoneEarlier(Strict):
    """Finished today, and no longer in the plan because nothing more is needed."""

    action_id: str
    title: str


class Debrief(Strict):
    game: datetime
    effort: int = Field(ge=1, le=10)
    fatigue: int = Field(ge=1, le=10)
    pain: bool
    went_well: Literal["first_step", "finishing", "defense", "decisions", "energy"]
    work_on: Literal["first_step", "finishing", "defense", "decisions", "energy"]


class Goals:
    def __init__(self, development: Development):
        self.development = development
        self.store = development.store
        self.access = Access(self.store)

    # Goals --------------------------------------------------------------------------

    def all(self, athlete_id: str) -> list[GoalStatus]:
        latest = {r.body["id"]: Goal.model_validate(r.body) for r in self.store.records(athlete_id, "goal")}
        return [self._status(athlete_id, g) for g in latest.values() if g.state != "retired"]

    def _status(self, athlete_id: str, goal: Goal) -> GoalStatus:
        if goal.metric is None or goal.target is None:
            return GoalStatus(goal=goal, evidence="Not linked to a test", suggested_state=None)
        if not self.access.consented(athlete_id, "development"):
            return GoalStatus(goal=goal, evidence="Development history is off", suggested_state=None)
        now = self.store.clock(athlete_id)
        p = self.development.policy.protocol(goal.metric)
        fair = [t for t in self.development.tests(athlete_id) if t.metric == goal.metric and t.comparable]
        if not fair:
            return GoalStatus(goal=goal, evidence="No fair test yet", suggested_state=None)
        reached = p.gain(fair[-1].value, goal.target) <= 0
        late = goal.by is not None and goal.by - now.date() <= timedelta(days=14)
        suggested = "achieved" if reached else "at_risk" if late else None
        return GoalStatus(goal=goal, evidence=f"Now {fair[-1].value:g} {p.unit}, target {goal.target:g} {p.unit}",
                          suggested_state=suggested if suggested != goal.state else None)

    def save(self, athlete_id: str, goal: Goal, actor: str, at: datetime | None = None) -> GoalStatus:
        with self.store.transaction():  # so two requests cannot both find that no goal is open
            return self._save(athlete_id, goal, actor, at)

    def _save(self, athlete_id: str, goal: Goal, actor: str, at: datetime | None) -> GoalStatus:
        if (goal.metric is None) != (goal.target is None):
            raise NotAllowed("A measured goal needs both a test and a target.")
        if goal.metric:
            if goal.metric not in {p.metric for p in self.development.policy.protocols}:
                raise NotAllowed("There is no test for that goal yet.")
            spec = self.development.engine.policy.metrics[goal.metric]
            if not spec.min <= goal.target <= spec.max:
                raise NotAllowed(f"The target must be from {spec.min:g} to {spec.max:g} {spec.unit}.")
            same = [s.goal for s in self.all(athlete_id) if s.goal.metric == goal.metric and s.goal.id != goal.id]
            if any(g.state != "achieved" for g in same) and goal.state not in ("retired", "achieved"):
                raise NotAllowed("There is already an open goal for that test. Change that one instead.")
        clock = self.store.clock(athlete_id)
        self.store.add_record(athlete_id, "goal", at or clock, actor, goal.model_dump(mode="json"))
        if at is None:
            self.development.engine.refresh(athlete_id)  # a target decides how far there is to go
        return self._status(athlete_id, goal)

    def focus(self, athlete_id: str) -> list[str]:
        """What the athlete wants to work on, most important first."""
        athlete, _ = self.store.athlete(athlete_id)
        return focus(athlete, self.store.records(athlete_id, "focus"), self.development.engine.policy.goals)

    def set_focus(self, athlete_id: str, goals: list[str], actor: str) -> IngestResult:
        """The order decides what today's training time goes to first. It never changes a limit."""
        catalog = {g.label for g in self.development.engine.policy.goals.catalog} | set(self.focus(athlete_id))
        if unknown := [g for g in goals if g not in catalog]:
            raise NotAllowed(f"Not a goal Thryve knows: {', '.join(unknown)}.")
        if len(set(goals)) != len(goals):
            raise NotAllowed("Choose each goal once.")
        with self.store.transaction():
            clock = self.store.clock(athlete_id)
            self.store.add_record(athlete_id, "focus", clock, actor, {"goals": goals})
            return self.development.engine.reevaluate(athlete_id)

    # Tasks --------------------------------------------------------------------------

    def task_states(self, athlete_id: str) -> dict[str, str]:
        """Status of today's plan actions."""
        now = self.store.clock(athlete_id)
        states: dict[str, str] = {}
        for r in self.store.records(athlete_id, "task"):
            if r.at <= now and r.at.astimezone(now.tzinfo).date() == now.date() and r.body.get("action_id"):
                states[r.body["action_id"]] = r.body["status"]
        return {k: v for k, v in states.items() if v != "open"}

    def done_earlier(self, athlete_id: str) -> list[DoneEarlier]:
        plan = self.store.plan(athlete_id)
        current = {a.id for a in plan.actions} if plan else set()
        now = self.store.clock(athlete_id)
        return [DoneEarlier(action_id=c.action.id, title=c.action.title)
                for c in self.development.engine.completed_today(athlete_id, now) if c.action.id not in current]

    def update_task(self, athlete_id: str, update: TaskUpdate, actor: str) -> dict[str, str]:
        with self.store.transaction():
            plan = self.store.plan(athlete_id)
            clock = self.store.clock(athlete_id)
            action = next((a for a in plan.actions if a.id == update.action_id), None) if plan else None
            undo = None if action else next((c.action for c in self.development.engine.completed_today(athlete_id, clock)
                                             if c.action.id == update.action_id), None)
            if action is None and undo is None:
                raise NotAllowed("That action is not in the current plan.")
            if action and update.plan_version is not None and update.plan_version != plan.version:
                raise NotAllowed(f"The plan changed (now version {plan.version}) since this screen was loaded. Reload it and try again.")
            chosen = action or undo
            # A change to finished work points at the plan that work came from, so it can still be found and undone.
            version = plan.version if action else next(r.body["plan_version"] for r in reversed(self.store.records(athlete_id, "task"))
                                                       if r.body.get("action_id") == chosen.id and r.body.get("plan_version"))
            self.store.add_record(athlete_id, "task", clock, actor, {
                "action_id": chosen.id, "option_id": chosen.option_id, "title": chosen.title,
                "plan_version": version, "status": update.status})
            # Re-plan at once, so the plan never shows finished work as still to do (or hides work that was not done).
            self.development.engine.refresh(athlete_id)
            return self.task_states(athlete_id)

    # Disputes ------------------------------------------------------------------------

    def dispute(self, athlete_id: str, event_id: str, metric: str, is_open: bool, actor: str) -> None:
        with self.store.transaction():  # the flag and the plan made with it are saved together, or not at all
            if not any(o.event_id == event_id and o.metric == metric for o in self.store.observations(athlete_id)):
                raise NotFound("Reading not found")
            clock = self.store.clock(athlete_id)
            self.store.add_record(athlete_id, "dispute", clock, actor, {"event_id": event_id, "metric": metric, "open": is_open})
            self.development.engine.refresh(athlete_id)

    # Game debrief ----------------------------------------------------------------------

    def awaiting_debrief(self, athlete_id: str) -> list[datetime]:
        """Games finished in the last two days without a debrief."""
        dev = self.development
        now = self.store.clock(athlete_id)
        done = {datetime.fromisoformat(r.body["game"]) for r in self.store.records(athlete_id, "debrief")}
        return [g for g in dev.played(athlete_id, now) if now - g <= timedelta(days=2) and g not in done]

    def save_debrief(self, athlete_id: str, debrief: Debrief, actor: str) -> IngestResult:
        """Stored as a record, and fed to the daily engine as an ordinary check-in."""
        with self.store.transaction():
            if debrief.game not in self.awaiting_debrief(athlete_id):
                raise NotAllowed("That game is not waiting for a debrief.")
            clock = self.store.clock(athlete_id)
            self.store.add_record(athlete_id, "debrief", clock, actor, debrief.model_dump(mode="json"))
            return self.development.engine.record(athlete_id, SourceEvent(
                event_id=f"{SYSTEM}debrief:{debrief.game.isoformat()}", source="daily_checkin", observed_at=clock,
                payload={"fatigue_1_to_10": debrief.fatigue, **({"pain": "reported"} if debrief.pain else {})},  # never clears earlier pain
                device={"submitted_by": "athlete"}))
