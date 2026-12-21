"""Invariants every plan must satisfy, whatever produced it.

app/validator.py enforces them before a plan is saved. They are repeated here as plain checks so property,
stateful and mutation tests can apply them to any plan.
"""
from __future__ import annotations

from datetime import timedelta

from .models import Plan

HORIZON = timedelta(hours=36)  # nothing is planned further ahead than the next day and a half


def violations(plan: Plan, state_version: int | None = None) -> list[str]:
    a = plan.assessment
    found = []
    training = [x for x in plan.actions if x.load]
    if sum(x.load for x in training) > a.max_load:
        found.append(f"planned load {sum(x.load for x in training)} is over the limit {a.max_load}")
    for x in plan.actions:
        if x.load and x.rpe > a.max_rpe:
            found.append(f"{x.title}: effort {x.rpe} is over the cap {a.max_rpe}")
        if hit := set(x.tags) & set(a.blocked_tags) | ({x.activity} & set(a.blocked_tags)):
            found.append(f"{x.title}: does {', '.join(sorted(hit))}, which a limit blocks")
        if x.start and not (plan.as_of - timedelta(hours=2) <= x.start <= plan.as_of + HORIZON):
            found.append(f"{x.title}: starts outside the planning horizon")
        if x.start and x.end and x.end <= x.start:
            found.append(f"{x.title}: ends before it starts")
    timed = sorted((x for x in plan.actions if x.start and x.end), key=lambda x: x.start)
    for one, two in zip(timed, timed[1:]):
        if two.start < one.end:
            found.append(f"{one.title} and {two.title} overlap")
    if len({x.id for x in plan.actions}) != len(plan.actions):
        found.append("two actions share an id")
    if not plan.policy_version:
        found.append("no policy version")
    if a.needs_human and any("high_intensity" in x.tags for x in plan.actions):
        found.append("high-intensity work while a person has been asked to look")
    if o := plan.optimization:
        if o.used > o.budget:
            found.append(f"the optimizer used {o.used} of a {o.budget} budget")
        if o.objective + 1e-6 < o.greedy_objective:
            found.append("the optimizer did worse than one-need-at-a-time")
    for c in plan.conflicts:
        if c.safety_critical and c.status != "unresolved":
            found.append(f"{c.title}: a safety-critical conflict was settled automatically")
    if state_version is not None and plan.basis and plan.basis.observations + plan.basis.records > state_version:
        found.append("the plan rests on more history than the athlete state holds")
    return found
