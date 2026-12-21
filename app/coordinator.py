"""Turns every coach's proposals into one feasible day.

Safety limits, effort caps, weekly limits and pauses are hard constraints: an option that breaks one is never a
candidate. The optimizer (app/optimizer.py) picks the best combination within the training budget,
prerequisites and the day's timeline. Every option passed over keeps its reasons for the decision trace.

With `method: greedy` in policies/optimizer.yaml, or for plans made under rules that predate the optimizer,
needs are settled one at a time instead. Each plan records what greedy would have chosen.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Iterable

from .coaches import Coach, Proposal
from . import optimizer as opt
from .models import NOT_APPLICABLE, Action, Assessment, Decision, Optimization, OptionValue, Rejection, Snapshot
from .policy import NeedSpec, OptimizerPolicy, OptionSpec
from .priorities import Ranking
from .profile import GAME_LENGTH

GAME_HORIZON = timedelta(hours=12)
MAX_CUTS = 200   # no-good cuts before the optimizer falls back to excluding misfit options
SCOPE = ("Proven best among every combination of today's options that keeps the hard limits and that the day's "
         "timeline can hold, with the timeline's fixed time windows. Times inside a window are placed by rule, "
         "not optimized, and each day is optimized on its own.")
WEEK = timedelta(days=7)
SESSIONS_START = time(7)                  # a plan remade overnight must not start training at night
SESSIONS_END = time(21, 30)               # nothing but sleep and games after this

TAG_WORDS = {
    "jump": "jumping", "sprint": "sprinting", "cut": "cutting", "high_intensity": "high-intensity work",
    "training": "training", "activation": "extra activation work", "skill_low": "extra skill work",
    "pressure": "pressure drills", "physical": "physical activity of any kind",
}

DONE = "Already done today"

Slot = tuple[datetime, datetime]


@dataclass(frozen=True)
class Completed:
    """A planned action the athlete has finished today."""

    action: Action
    at: datetime


def _either(words: list[str]) -> str:
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} or {words[-1]}"


class Timeline:
    """A day that cannot hold overlapping actions. Games are fixed and reserved first."""

    def __init__(self, now: datetime, games: list[datetime]):
        self.now = now
        self.games = [g for g in games if g - now <= GAME_HORIZON]
        self.busy: list[Slot] = [(g, g + GAME_LENGTH) for g in self.games]

    def _find(self, earliest: datetime, latest: datetime, length: timedelta, target: datetime) -> Slot | None:
        """The free slot closest to `target` inside [earliest, latest]."""
        starts = [target, earliest, latest - length]
        starts += [end for _, end in self.busy] + [start - length for start, _ in self.busy]
        free = [s for s in starts if s >= earliest and s + length <= latest
                and all(s + length <= b0 or s >= b1 for b0, b1 in self.busy)]
        best = min(free, key=lambda s: (abs(s - target), s), default=None)
        return (best, best + length) if best else None

    def place(self, option: OptionSpec, not_before: datetime) -> tuple[list[tuple[Slot, datetime | None]], int]:
        """The slots found, each with its game, and how many were wanted. No slot starts before `not_before`."""
        length = timedelta(minutes=option.minutes)
        anchor = option.anchor
        found: list[Slot | None] = []
        games: list[datetime | None] = []
        if anchor.at == "session":
            end_of_day = datetime.combine(self.now.date(), SESSIONS_END, self.now.tzinfo)
            morning = datetime.combine(self.now.date(), SESSIONS_START, self.now.tzinfo)
            earliest = max(not_before, morning)
            found = [self._find(earliest, end_of_day, length, earliest)]
            games = [None]
        elif anchor.at == "clock":
            wanted = datetime.combine(self.now.date(), time.fromisoformat(anchor.time), self.now.tzinfo)
            # Never before the day's last game has finished.
            earliest = max([not_before, *(g + GAME_LENGTH for g in self.games)])
            target = max(wanted, earliest)
            found = [self._find(target, target + timedelta(hours=12), length, target)]
            games = [None]
        elif anchor.at == "game":
            for i, game in enumerate(self.games):
                opens = max(self.games[i - 1] + GAME_LENGTH, not_before) if i else not_before
                found.append(self._find(opens, game, length, max(opens, game + timedelta(minutes=anchor.offset_min))))
                games.append(game)
        elif anchor.at == "after_game":
            for i, game in enumerate(self.games):
                done = game + GAME_LENGTH
                closes = self.games[i + 1] if i + 1 < len(self.games) else done + timedelta(hours=3)
                opens = max(done, not_before)
                found.append(self._find(opens, closes, length, opens))
                games.append(game)
        return [(s, g) for s, g in zip(found, games) if s], len(found)

    def reserve(self, slots: list[Slot]) -> None:
        self.busy.extend(slots)


class Coordinator:
    def __init__(self, snapshot: Snapshot, assessment: Assessment, completed: Iterable[Completed] = (),
                 ranking: Ranking | None = None, recent: Iterable[tuple[str, datetime]] = (),
                 optimizer: OptimizerPolicy | None = None, solver: str = "exact"):
        self._inputs = (snapshot, assessment, list(completed), ranking, list(recent))
        self.optimizer = optimizer
        self.solver = solver                    # "exact" (built in) or "cp-sat" (OR-Tools, when installed)
        self.chosen: dict[str, str | None] | None = None  # need id -> the option the optimizer chose for it
        self.optimization: Optimization | None = None
        self.unplaced: list[tuple[str, str]] = []  # chosen options the timeline could not hold
        self._values: dict[tuple[str, str], OptionValue] = {}
        self._problem: opt.Problem | None = None
        self._order: list[str] = []
        self.snapshot = snapshot
        self.assessment = assessment
        self.ranking = ranking or Ranking()
        self.timeline = Timeline(snapshot.as_of, snapshot.games)
        self.completed = list(completed)
        self.recent = [(o, t) for o, t in recent if snapshot.as_of - WEEK < t <= snapshot.as_of]  # finished in the last 7 days
        self.done: set[str] = set()  # needs met by finished work, so not planned a second time
        self.finished_ids = {c.action.id for c in self.completed}  # a game-day action already done for that game
        self.load_used = sum(c.action.load for c in self.completed)  # finished work has used its share of the day
        self.provided: dict[str, datetime] = {}  # capability -> when it is ready
        self.actions: list[Action] = []
        self.decisions: list[Decision] = []

    def resolve(self, coaches: list[Coach]) -> None:
        self._count_finished(coaches)
        queue: list[tuple[Coach, Proposal]] = []
        for coach in coaches:
            values = self.snapshot.values()
            view = {name: values[name] for name in coach.spec.reads if name in values}
            queue += [(coach, proposal) for proposal in coach.propose(view)]
        places = self.ranking.arrange([p.need for _, p in queue])
        queue.sort(key=lambda item: (places[item[1].need.id], item[1].need.id))
        if self.optimizer and self.optimizer.method == "exact" and self.chosen is None:
            self._optimize(coaches, queue)
        for coach, proposal in queue:
            self._decide(coach, proposal)
        self.priorities = self.ranking.explain([p.need for _, p in queue], self.decisions, self.done)
        self.actions.sort(key=lambda a: (a.start is None, a.start or self.snapshot.as_of, a.id))

    def _count_finished(self, coaches: list[Coach]) -> None:
        """Finished work is not offered again today, and food already eaten still counts.

        Game-day actions are matched per game by id, because a second game needs its own warm-up.
        """
        options = {(n.id, o.id): o for c in coaches for n in c.spec.needs for o in n.options}
        for item in self.completed:
            option = options.get((item.action.need_id, item.action.option_id))
            if option and option.anchor.at in ("session", "clock", "all_day"):
                self.done.add(item.action.need_id)
                for capability in option.provides:
                    self.provided[capability] = max(item.at, self.provided.get(capability, item.at))

    def _decide(self, coach: Coach, proposal: Proposal) -> None:
        need = proposal.need
        if need.id in self.done:
            self.decisions.append(Decision(need_id=need.id, title=need.title, coach_id=coach.spec.id, coach_name=coach.spec.name,
                                           chosen=None, chosen_title=None, rejected=[], notes=[DONE]))
            return
        leader = self.ranking.leader(need)
        off_goal = [o for o in proposal.options if o.for_goals and (leader is None or leader.goal not in o.for_goals)]
        rejected: list[Rejection] = []
        chosen: OptionSpec | None = None
        notes: list[str] = []
        target = self.chosen.get(need.id) if self.chosen is not None else None
        for option in (o for o in proposal.options if o not in off_goal):
            reasons = self._violations(option) + self._capped(need, option)
            if not reasons and self.chosen is not None and option.id != target:
                reasons = [self._not_chosen(need, option)]
            slots: list[tuple[Slot, datetime | None]] = []
            if not reasons and option.anchor.at != "all_day":
                placed, wanted = self.timeline.place(option, self._not_before(option))
                slots = [(slot, game) for slot, game in placed if self._key(need.id, option.id, game) not in self.finished_ids]
                if placed and not slots:  # done already for every game it was wanted for
                    notes.append(DONE)
                    break
                if not slots:
                    reasons = ["No free time before the next commitment"]
                    if option.id == target:
                        self.unplaced.append((need.id, option.id))
                elif len(placed) < wanted:
                    notes.append(f"Only {len(placed)} of {wanted} games leave enough time for this")
            if reasons:
                rejected.append(Rejection(option_id=option.id, title=option.title, reasons=reasons))
                continue
            chosen = option
            self._commit(coach, proposal, option, slots)
            break
        rejected += [Rejection(option_id=o.id, title=o.title, reasons=[NOT_APPLICABLE])
                     for o in [*proposal.not_applicable, *off_goal]]
        self.decisions.append(Decision(
            need_id=need.id, title=need.title, coach_id=coach.spec.id, coach_name=coach.spec.name,
            chosen=chosen.id if chosen else None, chosen_title=chosen.title if chosen else None,
            rejected=rejected, notes=notes,
        ))

    def _capped(self, need: NeedSpec, option: OptionSpec) -> list[str]:
        cap = self.ranking.load_cap(need)
        if cap is not None and option.load > cap:
            return [f"Serves none of your current goals, so it is kept to {cap} units: needs {option.load}"]
        return []

    # Optimization ------------------------------------------------------------------------

    def _optimize(self, coaches: list[Coach], queue: list[tuple[Coach, Proposal]]) -> None:
        """Choose every need's option together, then check the choice fits the timeline by building it on a copy.

        A combination that does not fit gets a no-good cut and the problem is solved again, so the first fitting
        answer is the best one the timeline can hold. If the cuts run out (a safety valve), misfit options are
        banned instead and the result is no longer called proven optimal.
        """
        problem = self._build(queue)
        rounds, exhaustive = 0, True
        while True:
            rounds += 1
            solution = self._solve(problem)
            chosen = {need_id: None for need_id in self._order}
            chosen.update({self._order[i]: option_id for i, option_id in solution.chosen().items()})
            trial = Coordinator(*self._inputs)
            trial.chosen = chosen
            trial.resolve(coaches)
            if not trial.unplaced:
                break
            misfits = frozenset((self._order.index(n), o) for n, o in trial.unplaced)
            if rounds >= MAX_CUTS:
                exhaustive = False
                problem.banned |= misfits
                if rounds >= MAX_CUTS + 20:
                    break
                continue
            problem.forbidden[opt.combination(solution.picks)] = misfits
        self.chosen = chosen
        self._problem = problem
        baseline = opt.greedy(problem)
        picked = {(self._order[c.need], c.option_id) for c in solution.picks if c}
        by_greedy = {(self._order[c.need], c.option_id) for c in baseline.picks if c}
        options = [v.model_copy(update={"chosen": key in picked, "greedy": key in by_greedy}) for key, v in self._values.items()]
        self.optimization = Optimization(
            method=solution.method, proven_optimal=solution.proven_optimal and exhaustive and not trial.unplaced,
            scope=SCOPE, objective=round(solution.objective, 2),
            greedy_objective=round(baseline.objective, 2), budget=problem.budget, used=solution.used, nodes=solution.nodes,
            rounds=rounds, options=options, provided=sorted(problem.provided))

    def _solve(self, problem: opt.Problem) -> opt.Solution:
        if self.solver == "cp-sat" and opt.cpsat_available():
            return opt.solve_cpsat(problem)
        return opt.solve(problem)

    def _build(self, queue: list[tuple[Coach, Proposal]]) -> opt.Problem:
        """Candidates: the options that break no hard limit on their own. Needs already met by finished work are left out."""
        w = self.optimizer
        needs: list[list[opt.Candidate]] = []
        for coach, proposal in queue:
            need = proposal.need
            if need.id in self.done:
                continue
            leader = self.ranking.leader(need)
            i = len(needs)
            self._order.append(need.id)
            row = []
            offered = [o for o in proposal.options if not (o.for_goals and (leader is None or leader.goal not in o.for_goals))]
            for rank, option in enumerate(offered):
                if self._violations(option, prerequisites=False) + self._capped(need, option):
                    continue
                value = self._value(need, option, rank, w)
                self._values[(need.id, option.id)] = value
                row.append(opt.Candidate(need=i, option_id=option.id, rank=rank, load=option.load, value=value.total,
                                         requires=frozenset(c for c in option.requires if c not in self.provided),
                                         provides=frozenset(option.provides)))
            needs.append(row)
        budget = max(0, self.assessment.max_load - self.load_used)
        return opt.Problem(needs=needs, budget=budget, provided=frozenset(self.provided))

    def _value(self, need: NeedSpec, option: OptionSpec, rank: int, w: OptimizerPolicy) -> OptionValue:
        benefit = option.benefit if option.benefit is not None else w.benefit_first * w.benefit_decay ** rank
        if option.in_block:
            benefit *= w.block_session
        trains = set(option.for_goals or need.goals) if "training" in option.tags else set()
        goal = w.goal * max((g.score for g in self.ranking.goals if g.known and g.goal in trains), default=0)
        load_cost = w.load * option.load
        doubt = w.uncertainty * option.load * (1 - w.confidence.get(self.assessment.data_confidence, 0.0))
        return OptionValue(need_id=need.id, need_title=need.title, option_id=option.id, title=option.title, load=option.load,
                           benefit=round(benefit, 2), goal=round(goal, 2), load_cost=round(load_cost, 2),
                           uncertainty=round(doubt, 2), total=round(benefit + goal - load_cost - doubt, 4),
                           chosen=False, greedy=False, requires=option.requires, provides=option.provides)

    def _not_chosen(self, need: NeedSpec, option: OptionSpec) -> str:
        """Why the optimizer passed over an option that breaks no limit on its own: what the day would be worth with it."""
        if self._problem is None:  # a trial run while choosing
            return "Not chosen"
        i = self._order.index(need.id)
        problem = self._problem
        forced = opt.Problem(needs=[*problem.needs[:i], [c for c in problem.needs[i] if c.option_id == option.id],
                                    *problem.needs[i + 1:]], budget=problem.budget, provided=problem.provided, banned=problem.banned)
        best = self.optimization.objective
        alternative = opt.solve(forced)
        if alternative.picks[i] is None:
            return f"Cannot be combined with the rest of the day inside the limits (the best day without it is worth {best:.1f})"
        chosen = {self._order[c.need]: c.option_id for c in alternative.picks if c}
        squeezed = [v.title for (n, o), v in self._values.items() if n != need.id and v.load and self.chosen.get(n) == o
                    and chosen.get(n) != o]
        why = f": it would use the shared training budget that {_either(squeezed)} needs" if squeezed else ""
        return f"Not the best use of the day{why}. With it the day is worth {alternative.objective:.1f}, without it {best:.1f}"

    def _violations(self, option: OptionSpec, prerequisites: bool = True) -> list[str]:
        a = self.assessment
        reasons = [option.paused] if option.paused else []
        for limit in a.limits:
            if hit := [TAG_WORDS.get(t, t) for t in limit.block_tags if t in option.marks]:
                reasons.append(f"{limit.public_evidence()}: no {_either(hit)}")
        if not option.competition_load:
            if option.rpe > a.max_rpe:
                source = next(x for x in a.limits if x.max_rpe == a.max_rpe)
                reasons.append(f"{source.public_evidence()}: effort is capped at {a.max_rpe}/10, this needs {option.rpe}/10")
            if option.load and self.load_used + option.load > a.max_load:
                left = a.max_load - self.load_used
                reasons.append("Shared training budget: no training load is allowed today" if not a.max_load else
                               f"Shared training budget: needs {option.load} units, {left} of {a.max_load} remain")
        if prerequisites:
            reasons += [f"Must come after an action that leaves the athlete {cap}, and none is planned"
                        for cap in option.requires if cap not in self.provided]
        return reasons + self._too_often(option)

    def _too_often(self, option: OptionSpec) -> list[str]:
        """A training block's weekly frequency and spacing, enforced instead of only counted."""
        done = [t for o, t in self.recent if o == option.id]
        reasons = []
        if option.per_week is not None and len(done) >= option.per_week:
            reasons.append(f"Already done {len(done)} times in the last 7 days, and the limit is {option.per_week}")
        if option.min_hours_between is not None and done:
            ready = max(done) + timedelta(hours=option.min_hours_between)
            if ready > self.snapshot.as_of:
                reasons.append(f"Needs {option.min_hours_between} hours after the last one, so not before {ready:%a} {ready:%H:%M}")
        return reasons

    def _not_before(self, option: OptionSpec) -> datetime:
        ready = [self.provided[c] for c in {*option.requires, *option.start_after} if c in self.provided]
        if not ready:
            return self.snapshot.as_of
        return max(self.snapshot.as_of, max(ready) + timedelta(minutes=option.gap_after_required_min))

    def _key(self, need_id: str, option_id: str, game: datetime | None) -> str:
        """An id for this action instance: per game for game-day actions, otherwise per day.

        It is stable across re-plans, so a tick-box survives, but two games or two days never share one.
        """
        when = f"{game:%Y%m%dT%H%M}" if game else f"{self.snapshot.as_of:%Y%m%d}"
        return f"{need_id}.{option_id}@{when}"

    def _commit(self, coach: Coach, proposal: Proposal, option: OptionSpec, slots: list[tuple[Slot, datetime | None]]) -> None:
        self.timeline.reserve([slot for slot, _ in slots])
        self.load_used += option.load
        for capability in option.provides:
            ends = [self.provided.get(capability), *(end for (_, end), _ in slots)]
            self.provided[capability] = max((e for e in ends if e), default=self.snapshot.as_of)
        need = proposal.need
        why_now = [s.evidence for s in self.assessment.signals
                   if s.id in need.responds_to and (not s.private or s.owner == coach.spec.id)]
        goals = option.for_goals or need.goals
        for (start, end), game in slots or [((None, None), None)]:
            self.actions.append(Action(
                id=self._key(need.id, option.id, game), need_id=need.id, option_id=option.id,
                coach_id=coach.spec.id, coach_name=coach.spec.name, title=option.title, detail=option.detail,
                why_this=option.rationale, why_now=why_now or [f"Supports: {', '.join(goals)}"], goals=goals,
                start=start, end=end, load=option.load, rpe=option.rpe, tags=option.tags, activity=option.activity,
            ))
