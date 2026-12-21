"""Running a planned session: steps, approved changes, discomfort and feedback.

A step can be done as written, swapped for its approved easier version, or skipped. Steps are saved as they
are marked, and an unmarked step counts as skipped. Finishing records the actual effort and the share done,
then re-plans. Discomfort is saved as a pain report, so training comes off the plan at once.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Literal

import yaml
from pydantic import Field

from .engine import SYSTEM, Engine
from .errors import NotAllowed, NotFound
from .models import Action, Exercise, SourceEvent, Strict

Choice = Literal["done", "easier", "skipped"]
Feeling = Literal["easy", "right", "hard"]
# The approved reasons for not doing a step as written. "too_hard" is a difficulty report.
Reason = Literal["too_hard", "too_tired", "no_time", "no_equipment"]
EASIER_SHARE = 0.6  # an easier version counts as part of the planned work


class LibraryEntry(Strict):
    how: str
    easier: Exercise


class Step(Strict):
    name: str
    dose: str
    how: str
    easier: Exercise | None


class StepRecord(Strict):
    choice: Choice
    reason: Reason | None = None


class SessionView(Strict):
    action_id: str
    plan_version: int
    title: str
    coach_name: str
    minutes: int
    planned_rpe: int
    steps: list[Step]
    status: Literal["not_started", "in_progress", "done", "stopped"]
    started_at: datetime | None
    progress: dict[str, StepRecord] = {}


class SessionStart(Strict):
    action_id: str
    plan_version: int


class SessionFinish(Strict):
    action_id: str
    plan_version: int
    steps: dict[str, Choice] = Field(default_factory=dict, max_length=30)
    rpe: int = Field(ge=1, le=10)
    feeling: Feeling
    note: str = Field("", max_length=300)


class StepResult(Strict):
    action_id: str
    plan_version: int
    step: str = Field(min_length=1, max_length=200)
    choice: Choice
    reason: Reason | None = None


class Reassessment(Strict):
    """What making the plan again changed, shown to the athlete straight after a session."""
    before_version: int
    after_version: int
    readiness_before: str
    readiness_after: str
    summary: str
    changes: list[str]
    completed: int
    eased: int
    skipped: int
    load: int


class Discomfort(Strict):
    action_id: str
    plan_version: int
    note: str = Field("", max_length=300)


def load_library(path: Path) -> dict[str, LibraryEntry]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))["exercises"]
    return {name: LibraryEntry(**entry) for name, entry in raw.items()}


def minutes(action: Action) -> int:
    if action.start and action.end:
        return max(1, round((action.end - action.start).total_seconds() / 60))
    return round(action.load / action.rpe) if action.rpe else 0


class Workouts:
    def __init__(self, engine: Engine, library: dict[str, LibraryEntry]):
        self.engine, self.library = engine, library

    @property
    def store(self):
        return self.engine.store

    def _action(self, athlete_id: str, action_id: str, plan_version: int | None = None) -> tuple[Action, int]:
        plan = self.store.plan(athlete_id)
        action = next((a for a in plan.actions if a.id == action_id), None) if plan else None
        if action is None:
            raise NotFound("That session is not in the current plan.")
        if plan_version is not None and plan_version != plan.version:
            raise NotAllowed(f"The plan changed (now version {plan.version}) since this screen was loaded. Reload it and try again.")
        if action.activity != "physical":
            raise NotAllowed("Only training sessions can be started.")
        return action, plan.version

    def steps(self, action: Action) -> list[Step]:
        if not action.prescription:  # a coach session without a set list is one step
            return [Step(name=action.title, dose=f"{minutes(action)} min, effort up to {action.rpe}/10", how=action.detail, easier=None)]
        out = []
        for x in action.prescription:
            entry = self.library.get(x.name)
            out.append(Step(name=x.name, dose=x.dose, how=entry.how if entry else "Follow your coach's instructions.",
                            easier=entry.easier if entry else None))
        return out

    def view(self, athlete_id: str, action_id: str) -> SessionView:
        action, version = self._action(athlete_id, action_id)
        status, started, progress = "not_started", None, {}
        for r in self.store.records(athlete_id):
            if r.body.get("action_id") != action_id or r.body.get("plan_version") is None:
                continue
            if r.kind == "session" and r.body["event"] == "step":
                progress[r.body["step"]] = StepRecord(choice=r.body["choice"], reason=r.body.get("reason"))
            elif r.kind == "session":
                status, started = ("in_progress", r.at) if r.body["event"] == "started" else ("stopped", started)
                if r.body["event"] == "started":
                    progress = {}
            elif r.kind == "task":  # finished: done, or every step skipped, which closes it without counting as training
                status = {"done": "done", "skipped": "stopped"}.get(r.body["status"], status)
        return SessionView(action_id=action.id, plan_version=version, title=action.title, coach_name=action.coach_name,
                           minutes=minutes(action), planned_rpe=action.rpe, steps=self.steps(action), status=status, started_at=started,
                           progress=progress)

    def _check(self, action: Action, choices: dict[str, Choice]) -> None:
        steps = {s.name: s for s in self.steps(action)}
        if unknown := sorted(set(choices) - set(steps)):
            raise NotAllowed(f"Not part of this session: {', '.join(unknown)}.")
        if any(c == "easier" and not steps[n].easier for n, c in choices.items()):
            raise NotAllowed("That exercise has no approved easier version.")

    def record_step(self, athlete_id: str, body: StepResult, actor: str) -> SessionView:
        with self.store.transaction():
            action, version = self._action(athlete_id, body.action_id, body.plan_version)
            if self.view(athlete_id, body.action_id).status != "in_progress":
                raise NotAllowed("Start the session before marking its steps.")
            self._check(action, {body.step: body.choice})
            if body.choice == "done" and body.reason:
                raise NotAllowed("A step done as written needs no reason.")
            clock = self.store.clock(athlete_id)
            self.store.add_record(athlete_id, "session", clock, actor, {"action_id": action.id, "plan_version": version, "event": "step",
                                                                        "step": body.step, "choice": body.choice, "reason": body.reason})
        return self.view(athlete_id, body.action_id)

    def _reassess(self, athlete_id: str, before, finished: Action) -> tuple[int, str, str, str, list[str]]:
        after = self.store.plan(athlete_id)
        own = lambda c: c.kind == "removed" and c.before == finished.title  # noqa: E731 - the session just finished, not a change
        changes = [{"added": f"Added: {c.after}", "removed": f"Removed: {c.before}", "replaced": f"Changed: {c.before} → {c.after}",
                    "moved": f"Moved: {c.after or c.before}"}[c.kind] for c in after.changes if not own(c)] if after.version != before.version else []
        return after.version, before.assessment.band_label, after.assessment.band_label, after.summary, changes

    def start(self, athlete_id: str, body: SessionStart, actor: str) -> SessionView:
        with self.store.transaction():
            action, version = self._action(athlete_id, body.action_id, body.plan_version)
            clock = self.store.clock(athlete_id)
            self.store.add_record(athlete_id, "session", clock, actor, {"action_id": action.id, "plan_version": version, "event": "started"})
        return self.view(athlete_id, body.action_id)

    def finish(self, athlete_id: str, body: SessionFinish, actor: str) -> Reassessment:
        with self.store.transaction():
            action, version = self._action(athlete_id, body.action_id, body.plan_version)
            if self.view(athlete_id, body.action_id).status != "in_progress":  # a session never started was not done
                raise NotAllowed("Start the session before finishing it.")
            before = self.store.plan(athlete_id)
            self._check(action, body.steps)
            saved = self.view(athlete_id, body.action_id).progress
            names = [s.name for s in self.steps(action)]
            # what was marked during the session, then anything sent now; a step never marked was not done
            choices = {n: body.steps.get(n) or (saved[n].choice if n in saved else "skipped") for n in names}
            reasons = {n: saved[n].reason for n in names if n in saved and saved[n].reason}
            counts = {c: sum(1 for x in choices.values() if x == c) for c in ("done", "easier", "skipped")}
            share = (counts["done"] + EASIER_SHARE * counts["easier"]) / len(names)
            load = round(minutes(action) * body.rpe * share)
            clock = self.store.clock(athlete_id)
            self.store.add_record(athlete_id, "task", clock, actor, {
                "action_id": action.id, "option_id": action.option_id, "title": action.title, "plan_version": version,
                "status": "done" if counts["skipped"] < len(names) else "skipped",  # all skipped is not training done
                "actual_rpe": body.rpe, "actual_load": load, "feeling": body.feeling,
                "steps": choices, "reasons": reasons, "note": body.note})
            if body.feeling == "hard" or "too_hard" in reasons.values():  # heavier than planned is a reading the next plan should see
                self._report(athlete_id, clock, {"legs_feel": "heavy"}, "after-session", action.id)
            else:
                self.engine.refresh(athlete_id)
            after, was, now, summary, changes = self._reassess(athlete_id, before, action)
        return Reassessment(before_version=version, after_version=after, readiness_before=was, readiness_after=now, summary=summary,
                            changes=changes, completed=counts["done"], eased=counts["easier"], skipped=counts["skipped"], load=load)

    def discomfort(self, athlete_id: str, body: Discomfort, actor: str) -> Reassessment:
        with self.store.transaction():
            action, version = self._action(athlete_id, body.action_id, body.plan_version)
            before = self.store.plan(athlete_id)
            clock = self.store.clock(athlete_id)
            self.store.add_record(athlete_id, "session", clock, actor, {"action_id": action.id, "plan_version": version,
                                                                        "event": "stopped", "note": body.note})
            self._report(athlete_id, clock, {"pain": "reported"}, "discomfort", action.id)
            after, was, now, summary, changes = self._reassess(athlete_id, before, action)
        return Reassessment(before_version=version, after_version=after, readiness_before=was, readiness_after=now, summary=summary,
                            changes=changes, completed=0, eased=0, skipped=0, load=0)

    def _report(self, athlete_id: str, clock: datetime, payload: dict, tag: str, action_id: str) -> None:
        """A safety-relevant reading the app makes itself. Its id uses the reserved prefix so no client can take it
        first, and `record` aborts if it is rejected, so a pain report is never dropped silently.
        """
        seq = len(self.store.records(athlete_id, "session")) + len(self.store.records(athlete_id, "task"))
        event = SourceEvent(event_id=f"{SYSTEM}{tag}:{action_id}:{seq}", source="daily_checkin", observed_at=clock,
                            payload=payload, device={"submitted_by": "athlete"})
        self.engine.record(athlete_id, event)
