"""Final check on a finished plan, by code that took no part in making it.

It recomputes the limits from the readings and policy (the plan's own assessment can only tighten them) and
checks the plan against them. It repairs nothing: a plan with any problem is replaced with rest and a request
for a person to look. The time rules are duplicated here on purpose, not imported from the coordinator.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta
from typing import Iterable

from .models import Action, Check, Limit, Plan, Review, Snapshot, Validation
from .policy import CoachSpec, OptionSpec, Policy
from .profile import GAME_LENGTH

EFFORT = {"training", "activation", "skill_low", "jump", "sprint", "cut", "high_intensity"}
STOP_ALL = sorted(EFFORT | {"physical"})
DAY_STARTS, DAY_ENDS = time(7), time(21, 30)   # training sessions stay inside the athlete's day
GAMES_AHEAD = timedelta(hours=12)              # the plan covers games starting within this window
BEFORE_GAME = timedelta(hours=3)               # a game-day action belongs to the hours just before or after its game
AFTER_GAME = timedelta(hours=3)
CLOCK_REACH = timedelta(hours=12)
FURTHEST = timedelta(hours=36)                 # nothing in a daily plan ends later than this
WEEK = timedelta(days=7)

Finished = tuple[str, datetime]  # option id, when it was done


def validate(plan: Plan, snapshot: Snapshot, policy: Policy, coaches: Iterable[CoachSpec], completed: Iterable,
             recent: Iterable[Finished] = ()) -> Validation:
    options = {(c.id, n.id, o.id): o for c in coaches for n in c.needs for o in n.options}
    chosen = [(a, options.get((a.coach_id, a.need_id, a.option_id))) for a in plan.actions]
    known = [(a, o) for a, o in chosen if o]
    finished = list(completed)
    fired = _fired(snapshot, policy)
    return Validation(checks=[
        Check(id="approved", title="Every action is one the coaches are approved to give", problems=_approved(chosen)),
        Check(id="limits", title="No action breaks a limit set by today's readings", problems=_limits(plan, chosen, fired)),
        Check(id="human", title="Nothing that needs a person's decision was left out", problems=_human(plan, chosen, snapshot, fired)),
        Check(id="budget", title="Training load and effort fit the shared budget", problems=_budget(plan, snapshot, policy, fired, finished)),
        Check(id="order", title="Each action comes after what it depends on", problems=_order(plan, known, options, finished)),
        Check(id="time", title="Every action is inside its time window, and nothing overlaps",
              problems=_time(plan, snapshot, known) + _frequency(plan, known, list(recent))),
    ])


def rest_instead(plan: Plan, problems: list[str]) -> Plan:
    """The safe answer when a plan cannot be trusted. It depends on nothing that could have failed."""
    a = plan.assessment
    reason = "Today's plan did not pass its final safety check, so it was withdrawn."
    return plan.model_copy(update={
        "actions": [], "load_used": plan.load_used - sum(x.load for x in plan.actions),
        "summary": f"{reason} Rest, eat and sleep as normal, and talk to your coach before any training.",
        "decisions": [d.model_copy(update={"chosen": None, "chosen_title": None, "notes": [*d.notes, "Withdrawn by the final check"]})
                      for d in plan.decisions],
        "priorities": [p.model_copy(update={"today": "Not trained today. The plan was withdrawn", "trained": False}) for p in plan.priorities],
        "validation": plan.validation.model_copy(update={"fallback": True}),
        "assessment": a.model_copy(update={
            "max_load": 0, "needs_human": True, "blocked_tags": sorted(set(STOP_ALL) | set(a.blocked_tags)),
            "limits": [*a.limits, Limit(source="final_check", evidence="The final safety check failed", block_tags=STOP_ALL, max_load=0)],
            "reviews": [*a.reviews, Review(audience="Team coach", reason=reason, evidence=problems[0])]}),
    })


def _fired(snapshot: Snapshot, policy: Policy):
    values = snapshot.values()
    last_known = {n: r.value for n, r in snapshot.expired.items()} | values
    return [s for s in policy.signals if s.when.holds(values) or (s.hold and s.when.holds(last_known))]


def _band(snapshot: Snapshot, policy: Policy, fired) -> tuple[int, int]:
    """The readiness caps, worked out from the policy and the readings alone."""
    counts = {level: sum(s.severity == level for s in fired) for level in ("high", "moderate")}
    band = next(b for b in policy.bands if b.matches(counts))
    if policy.evidence and any(g.importance == "critical" and sum(m in snapshot.readings for m in g.metrics) < g.enough
                               for g in policy.evidence.groups):
        unconfirmed = policy.evidence.unconfirmed
        return min(band.max_load, unconfirmed.max_load), min(band.max_rpe, unconfirmed.max_rpe)
    return band.max_load, band.max_rpe


def _marks(action: Action, option: OptionSpec | None) -> set[str]:
    """Judged by the approved option where there is one, so an action cannot talk its way past a limit."""
    return option.marks if option else {*action.tags, action.activity}


def _physical(action: Action, option: OptionSpec | None) -> bool:
    return bool(action.load or EFFORT & set(action.tags) or "physical" in _marks(action, option))


def _approved(chosen: list[tuple[Action, OptionSpec | None]]) -> list[str]:
    found = []
    for a, o in chosen:
        if o is None:
            found.append(f"{a.title}: not in the approved list")
        elif o.paused:
            found.append(f"{o.title}: {o.paused}")
        elif (a.title, a.detail, a.rpe, a.load, sorted(a.tags), a.activity) != (o.title, o.detail, o.rpe, o.load, sorted(o.tags), o.activity):
            found.append(f"{o.title}: changed from its approved form")
    return found


def _limits(plan: Plan, chosen: list[tuple[Action, OptionSpec | None]], fired) -> list[str]:
    blocked = {t for s in fired for t in s.block_tags} | set(plan.assessment.blocked_tags)
    return [f"{a.title}: breaks a limit on {', '.join(sorted(hit))}" for a, o in chosen if (hit := blocked & _marks(a, o))]


def _human(plan: Plan, chosen: list[tuple[Action, OptionSpec | None]], snapshot: Snapshot, fired) -> list[str]:
    found = [f"Missing from the plan: {s.review.reason}" for s in fired
             if s.review and not any((r.audience, r.reason) == (s.review.audience, s.review.reason) for r in plan.assessment.reviews)]
    if snapshot.values().get("pain_report") == "reported":  # written here too, so no policy file can switch it off
        found += [f"{a.title}: physical activity planned while pain is unresolved" for a, o in chosen if _physical(a, o)]
    return found


def _budget(plan: Plan, snapshot: Snapshot, policy: Policy, fired, finished: list) -> list[str]:
    band_load, band_rpe = _band(snapshot, policy, fired)
    load_limit = min([band_load, plan.assessment.max_load, *(s.max_load for s in fired if s.max_load is not None)])
    effort_limit = min([band_rpe, plan.assessment.max_rpe, *(s.max_rpe for s in fired if s.max_rpe is not None)])
    new = sum(a.load for a in plan.actions)
    before = sum(c.action.load for c in finished)
    found = []
    if new and new + before > load_limit:  # limits can tighten after work is finished, so finished work alone is no fault
        found.append(f"Load {new + before} is over the limit of {load_limit}")
    if plan.load_used != new + before:
        found.append(f"Load is reported as {plan.load_used} but adds up to {new + before}")
    return found + [f"{a.title}: effort {a.rpe}/10 is over the limit of {effort_limit}/10" for a in plan.actions if a.load and a.rpe > effort_limit]


def _order(plan: Plan, known: list[tuple[Action, OptionSpec]], options: dict, finished: list) -> list[str]:
    ready: dict[str, list[datetime]] = {}
    for action, option in known:
        for capability in option.provides:
            ready.setdefault(capability, []).append(action.end or plan.as_of)
    for item in finished:
        option = options.get((item.action.coach_id, item.action.need_id, item.action.option_id))
        for capability in option.provides if option else ():
            ready.setdefault(capability, []).append(item.at)
    found = []
    for action, option in known:
        gap = timedelta(minutes=option.gap_after_required_min)
        for capability in option.requires:
            if not any(t + gap <= (action.start or plan.as_of) for t in ready.get(capability, [])):
                found.append(f"{action.title}: planned before the athlete is {capability}")
    return found


def _window(action: Action, option: OptionSpec, plan: Plan, games: list[datetime]) -> str | None:
    """Why the action is outside the window its anchor allows, or None."""
    now, start, end = plan.as_of, action.start, action.end
    at = option.anchor.at
    if at == "all_day":
        return None
    if end - now > FURTHEST:
        return f"ends more than {FURTHEST.total_seconds() / 3600:.0f} hours after the plan was made"
    if at == "session":
        day = now.date()
        opens, closes = (datetime.combine(day, t, now.tzinfo) for t in (DAY_STARTS, DAY_ENDS))
        if start.astimezone(now.tzinfo).date() != day or start < opens or end > closes:
            return f"a session has to be today, between {DAY_STARTS:%H:%M} and {DAY_ENDS:%H:%M}"
    elif at == "clock":
        wanted = datetime.combine(now.date(), time.fromisoformat(option.anchor.time), now.tzinfo)
        if not wanted <= start <= max(wanted, now) + CLOCK_REACH:
            return f"belongs at {option.anchor.time} today or soon after"
    elif at == "game":
        if not any(g - BEFORE_GAME <= start and end <= g for g in games):
            return "is not in the hours just before a game in this plan"
    elif at == "after_game":
        if not any(g + GAME_LENGTH <= start <= g + GAME_LENGTH + AFTER_GAME for g in games):
            return "is not in the hours just after a game in this plan"
    return None


def _time(plan: Plan, snapshot: Snapshot, known: list[tuple[Action, OptionSpec]]) -> list[str]:
    found = [f"{a.title}: the time does not match its length" for a, o in known
             if (a.start is None) != (o.anchor.at == "all_day") or (a.start and a.end - a.start != timedelta(minutes=o.minutes))]
    found += [f"{a.title}: starts in the past" for a in plan.actions if a.start and a.start < plan.as_of]
    games = [g for g in snapshot.games if g - plan.as_of <= GAMES_AHEAD]
    found += [f"{a.title}: {why}" for a, o in known if a.start and a.end - a.start == timedelta(minutes=o.minutes)
              and (why := _window(a, o, plan, games))]
    busy = sorted([(a.start, a.end, a.title) for a in plan.actions if a.start]
                  + [(g, g + GAME_LENGTH, "a game") for g in snapshot.games], key=lambda x: (x[0], x[1]))
    latest = None
    for slot in busy:
        if latest and slot[0] < latest[1] and not (slot[2] == latest[2] == "a game"):  # overlapping games are the schedule's problem
            found.append(f"{slot[2]}: overlaps {latest[2]}")
        latest = max(latest, slot, key=lambda x: x[1]) if latest else slot
    return found


def _frequency(plan: Plan, known: list[tuple[Action, OptionSpec]], recent: list[Finished]) -> list[str]:
    """How often a session may come round, counting what was finished in the days before."""
    found = []
    for action, option in known:
        if option.per_week is None and option.min_hours_between is None:
            continue
        when = action.start or plan.as_of
        before = [t for o, t in recent if o == option.id and when - WEEK < t <= when]
        planned = sum(a.option_id == option.id for a, _ in known)
        if option.per_week is not None and len(before) + planned > option.per_week:
            found.append(f"{action.title}: more than {option.per_week} in 7 days")
        if option.min_hours_between is not None and before and when - max(before) < timedelta(hours=option.min_hours_between):
            found.append(f"{action.title}: less than {option.min_hours_between} hours after the last one")
    return found
