"""Coaches turn the shared profile into proposals.

A coach sees only the readings it declares and ranks options for each need. It knows nothing about the
other coaches; the coordinator resolves conflicts.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel

from .policy import CoachSpec, NeedSpec, OptionSpec, Policy, load_coach


class Proposal(BaseModel):
    need: NeedSpec
    options: list[OptionSpec]       # applicable now, most preferred first
    not_applicable: list[OptionSpec]


class Coach(Protocol):
    """Anything with this shape can join, including a future model-backed coach."""

    spec: CoachSpec

    def propose(self, view: dict[str, Any]) -> list[Proposal]: ...


class PolicyCoach:
    def __init__(self, spec: CoachSpec):
        self.spec = spec

    def propose(self, view: dict[str, Any]) -> list[Proposal]:
        proposals = []
        for need in self.spec.needs:
            if need.when and not need.when.holds(view):
                continue
            usable = [o for o in need.options if o.when is None or o.when.holds(view)]
            proposals.append(Proposal(need=need, options=usable, not_applicable=[o for o in need.options if o not in usable]))
        return proposals


class CoachRegistry:
    """Every coach the server knows. Which ones an athlete uses is part of that athlete's record."""

    def __init__(self) -> None:
        self._coaches: dict[str, Coach] = {}

    @classmethod
    def from_folder(cls, folder: Path, policy: Policy) -> "CoachRegistry":
        registry = cls()
        for path in sorted(folder.glob("*.yaml")):
            registry.add(PolicyCoach(load_coach(path, policy)))
        return registry

    def add(self, coach: Coach) -> None:
        if coach.spec.id in self._coaches:
            raise ValueError(f"duplicate coach id: {coach.spec.id}")
        taken = {n.id for c in self._coaches.values() for n in c.spec.needs}
        if clash := taken & {n.id for n in coach.spec.needs}:
            raise ValueError(f"need ids already in use: {sorted(clash)}")
        self._coaches[coach.spec.id] = coach

    def get(self, coach_id: str) -> Coach:
        return self._coaches[coach_id]

    def all(self) -> list[Coach]:
        return sorted(self._coaches.values(), key=lambda c: c.spec.color)
