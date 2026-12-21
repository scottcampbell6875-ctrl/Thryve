"""Journeys: stateful paths across the product, described as data.

A journey stores nothing. Its stage is computed from the athlete's record, so the two cannot disagree.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from .development import Development
from .models import Strict
from .policy import Condition, _read

FACTS = {"has_baseline", "has_target", "block_started", "block_ended", "retested", "decided"}


class StageSpec(Strict):
    id: str
    title: str
    do: str
    done_when: Condition


class JourneySpec(Strict):
    id: str
    title: str
    metric: str
    summary: str
    stages: list[StageSpec]


class Stage(Strict):
    id: str
    title: str
    do: str
    status: Literal["done", "current", "upcoming"]


class Journey(Strict):
    id: str
    title: str
    summary: str
    cycle: int
    stages: list[Stage]
    waiting_on: list[str]


def load_journeys(folder: Path, development: Development) -> list[JourneySpec]:
    metrics = {p.metric for p in development.policy.protocols}
    journeys = [JourneySpec(**_read(p)) for p in sorted(folder.glob("*.yaml"))]
    for j in journeys:
        used = set().union(*(s.done_when.metrics() for s in j.stages))
        if j.metric not in metrics or used - FACTS:
            raise ValueError(f"journey {j.id} uses unknown facts or metrics")
    return journeys


def facts(development: Development, athlete_id: str, metric: str) -> dict[str, Any]:
    """The current cycle of the loop for one test. A decision closes a cycle and the next one begins."""
    now = development.store.clock(athlete_id)
    block = next((b for b in development.blocks(athlete_id) if b.spec.metric == metric and b.status != "closed"), None)
    return {
        "has_baseline": any(t.metric == metric and t.comparable for t in development.tests(athlete_id)),
        "has_target": metric in development.targets(athlete_id),
        "block_started": block is not None,
        "block_ended": bool(block and now >= block.planned_end),
        "retested": bool(block and block.response.final),
        "decided": False,
    }


def progress(spec: JourneySpec, development: Development, athlete_id: str) -> Journey:
    known = facts(development, athlete_id, spec.metric)
    done = 0
    for stage in spec.stages:  # stages are strictly in order
        if not stage.done_when.holds(known):
            break
        done += 1
    waiting = []
    if done < len(spec.stages) and spec.stages[done].id == "plan":
        gap = next((g for g in development.gaps(athlete_id) if g.metric == spec.metric), None)
        waiting = gap.blockers if gap else []
    return Journey(
        id=spec.id, title=spec.title, summary=spec.summary,
        cycle=1 + sum(e.metric == spec.metric for e in development.learning(athlete_id)),
        stages=[Stage(id=s.id, title=s.title, do=s.do, status="done" if i < done else "current" if i == done else "upcoming")
                for i, s in enumerate(spec.stages)],
        waiting_on=waiting)
