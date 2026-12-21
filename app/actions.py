"""Next best action: a short list of things worth doing now, each with a reason.

Safety and season filters run before ranking. Items they remove are returned with the reason.
"""
from __future__ import annotations

import hashlib
from datetime import timedelta
from typing import Literal

from .access import Access
from .assessment import assess
from .coordinator import TAG_WORDS
from .development import Development
from .errors import NotAllowed, NotFound
from .goals import Goals
from .models import Strict

MAX_ACTIONS = 3
SNOOZE = timedelta(hours=24)

Feedback = Literal["complete", "snooze", "dismiss", "not_useful"]


class NextAction(Strict):
    id: str
    title: str
    why_this: str
    why_now: str
    evidence: list[str]
    confidence: Literal["High", "Moderate", "Low"]
    link: str                 # where in the app to act on it
    priority: int             # lower comes first; never shown as a score
    tags: list[str] = []
    can_dismiss: bool = True
    version: str = ""         # changes when the evidence changes, so dismissed items can return


class HeldBack(Strict):
    title: str
    reason: str


class NextActions(Strict):
    actions: list[NextAction]
    held_back: list[HeldBack]
    waiting: int              # further actions not shown, so the list stays short


class Advisor:
    def __init__(self, development: Development, goals: Goals):
        self.development = development
        self.goals = goals
        self.store = development.store
        self.access = Access(self.store)

    def _candidates(self, athlete_id: str) -> list[NextAction]:
        dev = self.development
        snapshot = dev.engine.snapshot(athlete_id)
        assessment = assess(snapshot, dev.engine.policy)
        plan = self.store.plan(athlete_id)
        found: list[NextAction] = []

        if assessment.reviews:
            people = list(dict.fromkeys(r.audience for r in assessment.reviews))
            found.append(NextAction(
                id="talk_to_a_person", title=f"Talk to: {'; '.join(people).lower()}", why_this=assessment.reviews[0].reason,
                why_now="This comes before any training decision.", evidence=[r.evidence for r in assessment.reviews],
                confidence="High", link="#engine", priority=0, can_dismiss=False))
        for game in self.goals.awaiting_debrief(athlete_id)[-1:]:
            found.append(NextAction(
                id=f"debrief:{game.isoformat()}", title="Debrief your last game",
                why_this="How you feel after a game changes what the next day should look like.",
                why_now="It takes a minute while you still remember it.", evidence=["The game has finished"],
                confidence="High", link="#home", priority=5))
        if {"sleep_hours", "fatigue"} & set(snapshot.missing):
            found.append(NextAction(
                id="checkin", title="Do today's check-in", why_this="Sleep and fatigue shape the whole plan.",
                why_now="Without them the plan stays cautious.", evidence=["No current sleep and fatigue check-in"],
                confidence="High", link="#engine", priority=10))
        done = self.goals.task_states(athlete_id)
        upcoming = [a for a in plan.actions if a.start and a.id not in done] if plan else []
        if upcoming:
            first = upcoming[0]
            private = {s.evidence for s in assessment.signals if s.private}
            found.append(NextAction(
                id=f"task:{first.id}", title=first.title, why_this=first.why_this,
                why_now="It is next in today's plan.", evidence=[w for w in first.why_now if w not in private] or ["Today's plan"],
                confidence=plan.confidence, link="#home", priority=20, tags=first.tags))
        tracked = self.access.consented(athlete_id, "development")
        for block in dev.blocks(athlete_id) if tracked else []:
            if block.status == "ready_for_review" and block.response.final:
                found.append(NextAction(
                    id=f"review:{block.id}", title=f"Review your result: {block.spec.title}", why_this=block.response.statement,
                    why_now="The block has ended and a fair re-test is in.", evidence=block.response.confounders,
                    confidence=block.response.confidence, link="#development", priority=15))
            elif block.status == "ready_for_review":
                p = dev.policy.protocol(block.spec.metric)
                found.append(NextAction(
                    id=f"retest:{p.id}", title=f"Re-test your {p.title.lower()}", why_this="The block cannot be judged without a fair re-test.",
                    why_now="The block has ended.", evidence=[block.response.statement], confidence="High", link="#development",
                    priority=25, tags=p.tags))
        for gap in dev.gaps(athlete_id) if tracked else []:
            p = dev.policy.protocol(gap.metric)
            if gap.unknown and not any(b.spec.metric == gap.metric and b.status == "ready_for_review" for b in dev.blocks(athlete_id)):
                found.append(NextAction(
                    id=f"retest:{p.id}", title=f"Re-test your {p.title.lower()}", why_this="A fair result keeps your development honest.",
                    why_now=gap.unknown[-1] + ".", evidence=gap.evidence or ["No fair result yet"], confidence=gap.confidence,
                    link="#development", priority=40, tags=p.tags))
            elif gap.suggestion and not gap.blockers:
                found.append(NextAction(
                    id=f"start:{gap.suggestion.id}", title=f"Start: {gap.suggestion.title}", why_this=gap.suggestion.why,
                    why_now="No other block is open.", evidence=gap.evidence, confidence=gap.confidence, link="#development",
                    priority=30, tags=["new_block"]))
        for a in found:
            a.version = hashlib.sha256("|".join([a.title, a.why_now, *a.evidence]).encode()).hexdigest()[:12]
        return found

    def next(self, athlete_id: str) -> NextActions:
        dev = self.development
        assessment = assess(dev.engine.snapshot(athlete_id), dev.engine.policy)
        season = dev.season(athlete_id)
        allowed, held = [], []
        for a in self._candidates(athlete_id):
            blocked = [t for t in a.tags if t in assessment.blocked_tags]
            if blocked:
                held.append(HeldBack(title=a.title, reason=f"Wait. Today's limits rule out {TAG_WORDS.get(blocked[0], blocked[0])}."))
            elif a.id.startswith("retest:") and (assessment.band == "protect" or season.mode == "unavailable"):
                held.append(HeldBack(title=a.title, reason="Wait until you are rested, so the result is fair."))
            else:
                allowed.append(a)
        visible = [a for a in allowed if not self._hidden(athlete_id, a)]
        visible.sort(key=lambda a: a.priority)  # stable, so the largest gap stays first within a priority
        return NextActions(actions=visible[:MAX_ACTIONS], held_back=held, waiting=max(0, len(visible) - MAX_ACTIONS))

    def _hidden(self, athlete_id: str, action: NextAction) -> bool:
        now = self.store.clock(athlete_id)
        mine = [r for r in self.store.records(athlete_id, "feedback") if r.body["action_id"] == action.id and r.at <= now]
        if not mine:
            return False
        last = mine[-1]
        if last.body["kind"] == "snooze":
            return now < last.at + SNOOZE
        return last.body["version"] == action.version

    def feedback(self, athlete_id: str, action_id: str, kind: Feedback, actor: str) -> NextActions:
        """Changes what is shown, never a fact, a goal or a limit."""
        action = next((a for a in self._candidates(athlete_id) if a.id == action_id), None)
        if action is None:
            raise NotFound("Action not found")
        if not action.can_dismiss:
            raise NotAllowed("This one stays until the reason for it is resolved.")
        clock = self.store.clock(athlete_id)
        self.store.add_record(athlete_id, "feedback", clock, actor, {"action_id": action_id, "kind": kind, "version": action.version})
        return self.next(athlete_id)
