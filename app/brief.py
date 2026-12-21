"""The weekly brief: the last seven days and what is ahead.

The facts are counted from the record and stand on their own. Claude may write a short paragraph from them.
The paragraph is checked against the facts and may not claim that one thing caused another.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from datetime import datetime, timedelta
from typing import Literal

from pydantic import BaseModel

from .access import Access
from .ai import AI, GuardError, Permit, Task, check_meaning, check_wording
from .development import Development
from .models import Strict

WEEK = timedelta(days=7)
CACHED = 256
CAUSE = re.compile(r"\b(because of|thanks to|due to|caused|causes|led to|as a result|paid off|paying off)\b", re.I)
# The right number with the wrong meaning: "July 11" in the facts must not become "11 hours"
AMOUNT = re.compile(r"(\d+(?:\.\d+)?)[ -]?(hour|h|inche|in|second|sec|s|minute|min|day|week|time|game|session|training session|check-in)s?\b", re.I)
SHORT = {"h": "hour", "in": "inche", "s": "second", "sec": "second", "min": "minute", "training session": "session"}


def _amounts(text: str) -> set[tuple[str, str]]:
    return {(n, SHORT.get(u.lower(), u.lower())) for n, u in AMOUNT.findall(text)}


class Part(Strict):
    title: str
    items: list[str]


class Brief(Strict):
    since: datetime
    until: datetime
    headline: str
    parts: list[Part]


class Summary(Strict):
    text: str
    source: Literal["template", "claude"]


class Paragraph(BaseModel):
    paragraph: str


TASK = Task("weekly_brief", 2, """You write a weekly summary for a 17-year-old athlete from a finished list of facts.
Write one paragraph of three to five short, plain, warm sentences. Start with what matters most and end with what is ahead.
Use only facts and numbers in the list, and keep any doubt they express. If a test was not a fair comparison, say so.
Never say that one thing caused another. Do not praise training while tired, and do not add advice.
Do not give medical, injury, supplement, calorie or body-weight advice, and never imply the athlete is safe to play.""", Paragraph, verify=True)


class Briefs:
    def __init__(self, development: Development, ai: AI):
        self.development = development
        self.store = development.store
        self.access = Access(self.store)
        self.ai = ai
        self._cache: dict[str, str] = {}

    def forget(self) -> None:
        """Written text must not outlive the athlete's data."""
        self._cache.clear()

    def facts(self, athlete_id: str) -> Brief:
        """Holds no private signal, so a guardian can read it when the athlete shares the plan."""
        dev, policy = self.development, self.development.engine.policy
        now = self.store.clock(athlete_id)
        since = now - WEEK
        log = self.store.observations(athlete_id)

        def day(moment: datetime) -> str:
            local = moment.astimezone(now.tzinfo)
            return f"{local:%A}, {local:%B} {local.day}"

        done: dict[tuple, str] = {}
        for r in self.store.records(athlete_id, "task"):
            if since < r.at <= now:
                key = (r.at.date(), r.body["option_id"])
                if r.body["status"] == "done":
                    done[key] = r.body["title"]
                else:
                    done.pop(key, None)
        training = self._training_options()
        sessions = Counter(title for (_, option), title in done.items() if option in training)
        bands: dict = {}
        for plan in self.store.plans(athlete_id):
            if since < plan.as_of <= now:
                bands[plan.as_of.date()] = plan.assessment.band_label
        sleep = {o.observed_at.astimezone(now.tzinfo).date(): o.value for o in reversed(list(log.newest_first("sleep_hours", now)))
                 if o.observed_at > since and o.quality == "good"}
        played = [g for g in dev.played(athlete_id, now) if g > since]
        happened = [f"{title}: {_times(n)}" for title, n in sessions.items()]
        happened += [f"Played on {day(g)}" for g in played]
        if sleep:
            happened.append(f"Sleep: {round(sum(sleep.values()) / len(sleep), 1):g} hours on average, from {_count(len(sleep), 'check-in')}")
        happened += [f"Readiness was {label} on {_count(n, 'day')}" for label, n in Counter(bands.values()).items() if label != "Ready"]

        learned: list[str] = []
        games = Counter(day(g) for g in dev.engine.snapshot(athlete_id).games if now < g <= now + WEEK)
        ahead = [f"{'Game' if n == 1 else f'{n} games'} on {when}" for when, n in games.items()]
        if self.access.consented(athlete_id, "development"):
            for t in dev.tests(athlete_id, now):
                if t.observed_at > since:
                    learned.append(f"{t.title}: {t.value:g} {t.unit} on {day(t.observed_at)}. " + (
                        "A fair result" if t.comparable else f"Not a fair comparison: {'; '.join(t.reasons)}"))
            block = next(iter(dev.blocks(athlete_id)), None)
            if block and (block.status != "closed" or block.planned_end > since):
                learned.append(f"{block.spec.title}: {block.response.statement}")
                if block.status == "ready_for_review":
                    ahead.append(f"Decide what comes after {block.spec.title}")
                elif block.status == "active" and block.planned_end <= now + WEEK:
                    ahead.append(f"{block.spec.title} ends on {day(block.planned_end)}")
        plan = self.store.plan(athlete_id)
        ahead += [f"Talk to: {a.lower()}" for a in dict.fromkeys(r.audience for r in plan.assessment.reviews)] if plan else []

        total = sum(sessions.values())
        headline = f"In the last 7 days: {_count(total, 'training session')} and {_count(len(played), 'game')}."
        return Brief(since=since, until=now, headline=headline, parts=[
            Part(title="What happened", items=happened or ["Nothing was recorded this week"]),
            Part(title="What we learned", items=learned or ["No new test results this week"]),
            Part(title="What is ahead", items=ahead or ["No games in the next seven days"])])

    def _training_options(self) -> set[str]:
        return {o.id for c in self.development.engine.coaches.all() for n in c.spec.needs for o in n.options if o.load}

    def summary(self, athlete_id: str, permit: Permit | None = None) -> Summary:
        brief, permit = self.facts(athlete_id), permit or Permit()
        template = Summary(source="template", text=" ".join(
            [brief.headline, *(f"{i}." for p in brief.parts for i in p.items[:2])]).replace("..", "."))
        if not permit.wording:
            return template
        content = brief.model_dump(mode="json", include={"headline", "parts"})
        source = json.dumps(content)
        key = hashlib.sha256(f"{athlete_id}{source}".encode()).hexdigest()
        if key not in self._cache:
            def check(output: Paragraph) -> None:
                check_wording(output.paragraph, source)
                check_meaning(output.paragraph, source)
                if extra := _amounts(output.paragraph) - _amounts(source):
                    raise GuardError(f"amounts not in the source: {sorted(extra)}")
                if CAUSE.search(output.paragraph):
                    raise GuardError("claims a cause")
            reply = self.ai.run(TASK, content, check, lambda: permit.sent("ai.wording"))
            if reply.output is None:
                return template
            if len(self._cache) >= CACHED:
                self._cache.clear()
            self._cache[key] = reply.output.paragraph
            return Summary(source="claude", text=reply.output.paragraph)
        return Summary(source="claude", text=self._cache[key])


def _count(n: int, word: str) -> str:
    return f"{n or 'no'} {word}{'' if n == 1 else 's'}"


def _times(n: int) -> str:
    return "once" if n == 1 else f"{n} times"
