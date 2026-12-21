"""Source adapters. The only code that knows what a vendor payload looks like.

Adding a device means writing one function that returns canonical observations.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Callable

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictFloat, StrictInt, StrictStr, ValidationError

from .models import Observation, SourceEvent
from .policy import Policy
from .profile import GAME_LENGTH

MIN_SIGNAL_QUALITY = 0.7  # illustrative
MAX_GAMES = 100
SCHEDULE_REACH = timedelta(days=400)


class InvalidPayload(ValueError):
    pass


Emitted = list[dict[str, Any]]
ADAPTERS: dict[str, Callable[[SourceEvent], Emitted]] = {}


def adapter(source: str):
    def register(fn: Callable[[SourceEvent], Emitted]):
        ADAPTERS[source] = fn
        return fn
    return register


def _fields(event: SourceEvent, mapping: dict[str, str], **extra: Any) -> Emitted:
    """Map payload fields to metrics. A partial payload is fine; an empty one is not."""
    found = [{"metric": metric, "value": event.payload[key], **extra} for key, metric in mapping.items() if key in event.payload]
    if not found:
        raise InvalidPayload(f"expected at least one of: {', '.join(mapping)}")
    return found


def _quality(score: Any, problem: str = "", calibrated: bool | None = None) -> dict[str, Any]:
    """The score and calibration are kept with each reading, so sensor fusion can weigh it later."""
    if not isinstance(score, (int, float)) or isinstance(score, bool) or not 0 <= score <= 1:
        raise InvalidPayload("quality score must be between 0 and 1")
    kept = {"signal_quality": float(score), "calibrated": calibrated}
    if problem or score < MIN_SIGNAL_QUALITY:
        return {**kept, "quality": "low", "quality_note": problem or f"signal quality {score:.2f} is below {MIN_SIGNAL_QUALITY:.2f}"}
    return kept


TESTS = {
    "vertical_jump": {"inches": "vertical_jump_in"},
    "sprint_10yd": {"seconds": "sprint_10yd_s"},
    "shuttle_5_10_5": {"seconds": "shuttle_5_10_5_s"},
}


@adapter("performance_test")
def performance_test(event: SourceEvent) -> Emitted:
    test = event.payload.get("test")
    if not isinstance(test, str) or test not in TESTS:
        raise InvalidPayload("unsupported test")
    baseline = event.payload.get("baseline") is True
    if baseline and event.device.get("submitted_by"):  # a lower baseline would hide a decline
        raise InvalidPayload("a baseline has to come from a test administrator")
    return _fields(event, TESTS[test], baseline=baseline)


@adapter("camera_biomechanics")
def camera_biomechanics(event: SourceEvent) -> Emitted:
    return _fields(event, {"first_step_accel_change_pct": "first_step_accel_change_pct",
                           "left_right_asymmetry_pct": "camera_asymmetry_pct"},
                   **_quality(event.payload.get("tracking_confidence", 0), calibrated=event.payload.get("calibrated")))


@adapter("pressure_wearable")
def pressure_wearable(event: SourceEvent) -> Emitted:
    problem = "" if event.payload.get("calibrated") is True else "sensor was not calibrated"
    return _fields(event, {"left_right_asymmetry_pct": "loading_asymmetry_pct", "ground_contact_time": "ground_contact_time"},
                   **_quality(event.payload.get("signal_quality", 0), problem, event.payload.get("calibrated") is True))


@adapter("daily_checkin")
def daily_checkin(event: SourceEvent) -> Emitted:
    return _fields(event, {"sleep_hours": "sleep_hours", "fatigue_1_to_10": "fatigue", "pain": "pain_report", "legs_feel": "legs_feel"})


@adapter("training_log")
def training_log(event: SourceEvent) -> Emitted:
    return _fields(event, {"lower_body_load": "lower_body_load"})


@adapter("skill_tracking")
def skill_tracking(event: SourceEvent) -> Emitted:
    return _fields(event, {"shooting_under_fatigue": "shooting_under_fatigue"})


@adapter("nutrition_log")
def nutrition_log(event: SourceEvent) -> Emitted:
    return _fields(event, {"breakfast": "breakfast", "hydration": "hydration"})


@adapter("mental_checkin")
def mental_checkin(event: SourceEvent) -> Emitted:
    return _fields(event, {"recruiting_stress": "recruiting_stress"})


@adapter("training_plan")
def training_plan(event: SourceEvent) -> Emitted:
    parts = event.payload.get("components")
    if not isinstance(parts, list) or not all(isinstance(p, str) for p in parts):
        raise InvalidPayload("components must be a list of names")
    return [{"metric": "planned_session", "value": parts}]


class SchedulePayload(BaseModel):
    """What a schedule message may hold. Anything else, or anything of the wrong type, is refused whole."""

    model_config = ConfigDict(extra="forbid", strict=True)

    games: list[StrictStr] | None = Field(default=None, max_length=MAX_GAMES)
    games_in_hours: list[StrictFloat | StrictInt] | None = Field(default=None, max_length=MAX_GAMES)
    all_cancelled: StrictBool = False  # the only way to say "no games": an empty list alone could be a broken feed
    reason: StrictStr | None = Field(default=None, max_length=200)


@adapter("schedule")
def schedule(event: SourceEvent) -> Emitted:
    """The full list of upcoming games. A newer message replaces the older list.

    A malformed or partial message changes nothing, because reading it as "no games" would lift the limits
    around a game that is still on. Cancelling every game must be explicit.
    """
    try:
        body = SchedulePayload.model_validate(event.payload)
    except ValidationError as exc:
        where = ", ".join(".".join(map(str, e["loc"])) or "payload" for e in exc.errors()[:3])
        raise InvalidPayload(f"schedule not understood ({where}); the existing schedule is unchanged") from None
    if body.games is None and body.games_in_hours is None:
        raise InvalidPayload("expected at least one of: games, games_in_hours")
    try:
        games = [datetime.fromisoformat(g) for g in body.games or []]
        games += [event.observed_at + timedelta(hours=h) for h in body.games_in_hours or []]
    except (TypeError, ValueError, OverflowError) as exc:
        raise InvalidPayload("games must be ISO 8601 times") from exc
    if not games and not body.all_cancelled:
        raise InvalidPayload("an empty schedule needs all_cancelled: true; the existing schedule is unchanged")
    if games and body.all_cancelled:
        raise InvalidPayload("all_cancelled cannot come with games")
    if any(g.tzinfo is None for g in games):
        raise InvalidPayload("game times need a UTC offset")
    if len(games) > MAX_GAMES or any(abs(g - event.observed_at) > SCHEDULE_REACH for g in games):
        raise InvalidPayload(f"expected at most {MAX_GAMES} games, each within {SCHEDULE_REACH.days} days")
    games = sorted(set(games))  # the same moment listed twice is one game
    clash = any(b - a < GAME_LENGTH for a, b in zip(games, games[1:]))
    # Kept, because a game must not be dropped in silence. Counting both only makes the plan more careful.
    return [{"metric": "games", "value": [g.isoformat() for g in games],
             "quality_note": "two games overlap, so check the schedule" if clash else ""}]


def normalize(event: SourceEvent, policy: Policy) -> list[Observation]:
    if event.source not in ADAPTERS:
        raise InvalidPayload(f"unknown source '{event.source}'")
    emitted = ADAPTERS[event.source](event)
    for item in emitted:
        _check_value(item["metric"], item["value"], policy)
    return [Observation(source=event.source, event_id=event.event_id, observed_at=event.observed_at, device=event.device, **item)
            for item in emitted]


def _check_value(metric: str, value: Any, policy: Policy) -> None:
    spec = policy.metrics[metric]
    if spec.choices and value not in spec.choices:
        raise InvalidPayload(f"{metric} must be one of: {', '.join(spec.choices)}")
    if spec.min is not None:
        if not isinstance(value, (int, float)) or isinstance(value, bool) or not spec.min <= value <= spec.max:
            raise InvalidPayload(f"{metric} must be a number from {spec.min:g} to {spec.max:g}")
