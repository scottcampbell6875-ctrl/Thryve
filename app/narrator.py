"""Puts an approved plan into words.

Every instruction (time, title, what to do, headline) comes from the validated plan. Claude may only add a
short reason per action, referenced by id. Reasons are checked by fixed rules and then by a second request
that compares meaning. On any doubt the coach file's own reason is used.
"""
from __future__ import annotations

import json
from collections import OrderedDict
from typing import Any, Literal

from pydantic import BaseModel

from .ai import AI, GuardError, Permit, Task, check_meaning, check_wording
from .models import Action, Plan

SYSTEM = """You explain an approved daily plan to a 17-year-old athlete. The plan is final, and the app shows
each instruction itself, right above your words. For every action, write one or two short, plain, warm sentences
on why it is in today's plan. Use only what that action's own entry and the readiness summary say.
Give no instructions: never tell the athlete to do, skip, add, change, repeat or time anything.
Use only numbers that appear in that action's entry. Do not give medical, injury, supplement, calorie or
body-weight advice, and never say or imply that the athlete is cleared or safe to play."""


class Reason(BaseModel):
    action_id: str
    why: str


class Wording(BaseModel):
    """All the model can return."""

    reasons: list[Reason]


class Step(BaseModel):
    action_id: str
    when: str
    title: str
    instruction: str
    why: str


class CoachMessage(BaseModel):
    coach: str
    steps: list[Step]


class Narrative(BaseModel):
    headline: str
    messages: list[CoachMessage]


class NarrativeResult(BaseModel):
    source: Literal["template", "claude"]
    note: str = ""
    narrative: Narrative


TASK = Task("plan_wording", 2, SYSTEM, Wording, seconds=25.0, max_tokens=8000, verify=True)


def _entry(a: Action, private: set[str]) -> dict[str, Any]:
    return {"id": a.id, "coach": a.coach_name, "title": a.title, "detail": a.detail, "when": _when(a),
            "why_this": a.why_this, "why_now": [w for w in a.why_now if w not in private]}


def plan_brief(plan: Plan) -> dict[str, Any]:
    """The minimum the model needs. No name, no athlete id, no private signals."""
    private = {s.evidence for s in plan.assessment.signals if s.private}
    return {"readiness": plan.assessment.band_label, "summary": plan.summary, "actions": [_entry(a, private) for a in plan.actions]}


def _clock(moment) -> str:
    return moment.strftime("%I:%M %p").lstrip("0")


def _when(a: Action) -> str:
    return f"{_clock(a.start)} to {_clock(a.end)}" if a.start else "All day"


def render(plan: Plan, reasons: dict[str, str] | None = None) -> Narrative:
    """Instructions come from the plan, whoever wrote the reasons."""
    reasons = reasons or {}
    messages = []
    for coach in plan.coaches:
        if mine := [a for a in plan.actions if a.coach_name == coach]:
            messages.append(CoachMessage(coach=coach, steps=[
                Step(action_id=a.id, when=_when(a), title=a.title, instruction=a.detail, why=reasons.get(a.id, a.why_this)) for a in mine]))
    audiences = list(dict.fromkeys(r.audience for r in plan.assessment.reviews))
    return Narrative(headline=plan.summary + (f" Talk to: {'; '.join(audiences)}." if audiences else ""), messages=messages)


def check(wording: Wording, plan: Plan) -> None:
    """Fixed rules. Each reason is held against its own action, so words cannot drift from one to another."""
    brief = plan_brief(plan)
    entries = {a["id"]: a for a in brief["actions"]}
    ids = [r.action_id for r in wording.reasons]
    if unknown := set(ids) - entries.keys():
        raise GuardError(f"unknown actions: {sorted(unknown)}")
    if sorted(ids) != sorted(entries):
        raise GuardError("actions left out or repeated")
    for r in wording.reasons:
        source = json.dumps([entries[r.action_id], brief["readiness"], brief["summary"]])
        check_wording(r.why, source)
        check_meaning(r.why, source)


CACHED = 256  # wordings kept, one per plan; the oldest goes first


class Narrator:
    """Uses Claude when it is connected and allowed, and the template otherwise."""

    def __init__(self, ai: AI | None = None):
        self.ai = ai or AI()
        self._cache: OrderedDict[str, NarrativeResult] = OrderedDict()  # newest last, at most CACHED entries

    def forget(self) -> None:
        """Cached wording must not outlive the athlete's data."""
        self._cache.clear()

    def narrate(self, plan: Plan, permit: Permit | None = None) -> NarrativeResult:
        permit = permit or Permit()
        if not self.ai.connected or not permit.wording or not plan.actions:
            return NarrativeResult(source="template", narrative=render(plan))
        if plan.content_hash in self._cache:
            self._cache.move_to_end(plan.content_hash)
            return self._cache[plan.content_hash]
        reply = self.ai.run(TASK, plan_brief(plan), lambda output: check(output, plan), lambda: permit.sent("ai.wording"))
        if reply.output is None:
            note = "Generated wording did not pass the safety check." if reply.outcome == "rejected" else "The language model was unavailable."
            return NarrativeResult(source="template", note=note, narrative=render(plan))
        result = NarrativeResult(source="claude", narrative=render(plan, {r.action_id: r.why for r in reply.output.reasons}))
        self._cache[plan.content_hash] = result
        while len(self._cache) > CACHED:
            self._cache.popitem(last=False)
        return result
