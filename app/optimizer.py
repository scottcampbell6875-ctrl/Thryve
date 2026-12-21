"""Chooses the day's options from every coach together, as one constrained optimization.

    maximize   sum_i x_i * (B_i + G_i - L_i - U_i)
    subject to at most one option per need
               no option breaks a safety limit, effort cap, weekly limit or pause
               sum_i x_i * load_i <= the shared training budget
               an option that needs a capability comes after a chosen option that provides it
               the chosen options fit the day's timeline (a combination that does not fit gets a
               no-good cut and the problem is solved again)

B benefit, G goal alignment, L load cost, U uncertainty penalty. Weights are in policies/optimizer.yaml
(illustrative). The built-in solver is an exact branch and bound; ties go to the coaches' own preference
order. OR-Tools CP-SAT solves the same model when installed, and tests check that the two agree.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable

from pydantic import BaseModel

EPS = 1e-9


@dataclass(frozen=True)
class Candidate:
    need: int                 # place in priority order
    option_id: str
    rank: int                 # place in the coach's list
    load: int
    value: float
    requires: frozenset[str] = frozenset()
    provides: frozenset[str] = frozenset()


@dataclass
class Solution:
    picks: list[Candidate | None]   # one per need, None when the need gets nothing
    objective: float
    nodes: int = 0
    proven_optimal: bool = True
    method: str = "exact branch and bound"

    def chosen(self) -> dict[int, str]:
        return {c.need: c.option_id for c in self.picks if c}

    @property
    def used(self) -> int:
        return sum(c.load for c in self.picks if c)


@dataclass
class Problem:
    needs: list[list[Candidate]]        # per need, in the coach's order
    budget: int
    provided: frozenset[str] = frozenset()   # capabilities already provided by finished work
    banned: set[tuple[int, str]] = field(default_factory=set)
    # No-good cuts: exact combinations the timeline could not hold, and which of their options it could not place.
    # Only that combination is excluded; each option stays available alongside other choices.
    forbidden: dict[frozenset[tuple[int, str]], frozenset[tuple[int, str]]] = field(default_factory=dict)

    def allowed(self, need: int) -> list[Candidate]:
        return [c for c in self.needs[need] if (c.need, c.option_id) not in self.banned]


def combination(picks: Iterable[Candidate | None]) -> frozenset[tuple[int, str]]:
    return frozenset((c.need, c.option_id) for c in picks if c)


def solve(problem: Problem) -> Solution:
    """The best combination. Ties keep the earliest needs' most preferred options."""
    n = len(problem.needs)
    options = [problem.allowed(i) for i in range(n)]
    # The most the remaining needs could still add: an optimistic bound used to cut the search.
    bound = [0.0] * (n + 1)
    for i in range(n - 1, -1, -1):
        bound[i] = bound[i + 1] + max([0.0, *(c.value for c in options[i])])
    best = Solution([None] * n, float("-inf"))
    nodes = 0
    picks: list[Candidate | None] = []

    def search(i: int, value: float, used: int, have: frozenset[str]) -> None:
        nonlocal best, nodes
        nodes += 1
        if value + bound[i] <= best.objective + EPS:
            return
        if i == n:
            if combination(picks) not in problem.forbidden:
                best = Solution(list(picks), value)
            return
        for c in options[i]:
            if used + c.load <= problem.budget and c.requires <= have:
                picks.append(c)
                search(i + 1, value + c.value, used + c.load, have | c.provides)
                picks.pop()
        picks.append(None)
        search(i + 1, value, used, have)
        picks.pop()

    search(0, 0.0, 0, problem.provided)
    best.nodes = nodes
    best.objective = round(best.objective, 6)
    return best


def greedy(problem: Problem) -> Solution:
    """One need at a time in priority order, each taking its first option that still fits. When the result does
    not fit the timeline, options that could not be placed are dropped and it runs again.
    """
    banned = set(problem.banned)
    for _ in range(50):
        picks: list[Candidate | None] = []
        used, have = 0, problem.provided
        for i in range(len(problem.needs)):
            pick = next((c for c in problem.needs[i] if (c.need, c.option_id) not in banned
                         and used + c.load <= problem.budget and c.requires <= have), None)
            picks.append(pick)
            if pick:
                used += pick.load
                have = have | pick.provides
        misfits = problem.forbidden.get(combination(picks))
        if not misfits:
            break
        banned |= misfits
    return Solution(picks, round(sum(c.value for c in picks if c), 6), nodes=len(picks), proven_optimal=False, method="greedy")


def solve_cpsat(problem: Problem, seconds: float = 5.0) -> Solution:
    """The same model in OR-Tools CP-SAT, with the same tie-break. Raises ImportError without OR-Tools."""
    from ortools.sat.python import cp_model

    n = len(problem.needs)
    options = [problem.allowed(i) for i in range(n)]
    scale = 1_000_000

    def build() -> tuple:
        model = cp_model.CpModel()
        x = {(i, k): model.NewBoolVar(f"x_{i}_{k}") for i in range(n) for k in range(len(options[i]))}
        for i in range(n):
            model.Add(sum(x[i, k] for k in range(len(options[i]))) <= 1)
        model.Add(sum(c.load * x[i, k] for i in range(n) for k, c in enumerate(options[i])) <= problem.budget)
        for i in range(n):
            for k, c in enumerate(options[i]):
                for need in c.requires - problem.provided:
                    providers = [x[j, m] for j in range(i) for m, d in enumerate(options[j]) if need in d.provides]
                    model.Add(x[i, k] <= sum(providers)) if providers else model.Add(x[i, k] == 0)
        for cut in problem.forbidden:  # no-good cut: not exactly this combination again
            inside = [x[i, k] for i in range(n) for k, c in enumerate(options[i]) if (i, c.option_id) in cut]
            outside = [x[i, k] for i in range(n) for k, c in enumerate(options[i]) if (i, c.option_id) not in cut]
            if len(inside) == len(cut):
                model.Add(sum(inside) - sum(outside) <= len(cut) - 1)
        value = sum(round(c.value * scale) * x[i, k] for i in range(n) for k, c in enumerate(options[i]))
        return model, x, value

    def run(model) -> tuple:
        solver = cp_model.CpSolver()
        solver.parameters.num_workers = 1        # the same answer every time
        solver.parameters.random_seed = 0
        solver.parameters.max_time_in_seconds = seconds
        status = solver.Solve(model)
        if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            raise RuntimeError("CP-SAT found no solution")
        return solver, status

    model, x, value = build()
    model.Maximize(value)
    solver, status = run(model)
    optimal = status == cp_model.OPTIMAL
    best = round(solver.ObjectiveValue())
    # Second pass: keep that value, then prefer, need by need, the option earliest in the coach's list.
    model, x, value = build()
    model.Add(value >= best)
    base = max((len(o) for o in options), default=0) + 2
    penalty = sum(base ** (n - 1 - i) * ((k + 1) * x[i, k]) for i in range(n) for k in range(len(options[i])))
    nothing = sum(base ** (n - 1 - i) * (len(options[i]) + 1) * (1 - sum(x[i, k] for k in range(len(options[i]))))
                  for i in range(n))
    model.Minimize(penalty + nothing)
    solver, status = run(model)
    picks = [next((c for k, c in enumerate(options[i]) if solver.Value(x[i, k])), None) for i in range(n)]
    return Solution(picks, round(sum(c.value for c in picks if c), 6), nodes=int(solver.NumBranches()),
                    proven_optimal=optimal and status == cp_model.OPTIMAL, method="OR-Tools CP-SAT")


class WhatIf(BaseModel):
    budget: int
    optimal: float
    greedy: float
    chosen: list[str]          # option titles the optimizer would choose
    greedy_chosen: list[str]
    gain_pct: float | None


def what_if(optimization, budget: int) -> WhatIf:
    """The same candidates under a different budget: what the optimizer and greedy would choose.
    For exploring the trade-off only; the plan always uses today's real budget.
    """
    order: list[str] = []
    for o in optimization.options:
        if o.need_id not in order:
            order.append(o.need_id)
    needs = [[Candidate(need=i, option_id=o.option_id, rank=k, load=o.load, value=o.total, requires=frozenset(o.requires),
                        provides=frozenset(o.provides))
              for k, o in enumerate(x for x in optimization.options if x.need_id == need)] for i, need in enumerate(order)]
    problem = Problem(needs=needs, budget=max(0, budget), provided=frozenset(optimization.provided))
    best, base = solve(problem), greedy(problem)
    titles = {(o.need_id, o.option_id): o.title for o in optimization.options}
    names = lambda s: [titles[(order[c.need], c.option_id)] for c in s.picks if c]  # noqa: E731
    gain = round((best.objective - base.objective) / abs(base.objective) * 100, 1) if base.objective else None
    return WhatIf(budget=budget, optimal=round(best.objective, 2), greedy=round(base.objective, 2), chosen=names(best),
                  greedy_chosen=names(base), gain_pct=gain)


def cpsat_available() -> bool:
    try:
        import ortools.sat.python.cp_model  # noqa: F401
        return True
    except ImportError:
        return False


def total(picks: Iterable[Candidate | None]) -> float:
    return round(sum(c.value for c in picks if c), 6)
