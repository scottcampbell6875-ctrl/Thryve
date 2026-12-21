"""What an open training block prescribes, how often it may run, and the rules that stop it.

While a block is open the daily engine runs its session with the block's exercises, effort and length, no
more often than the block allows, and pauses it while any stop rule holds.

ILLUSTRATIVE: exercises, doses, frequencies and stop rules must be written and approved by qualified coaches.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import datetime, timedelta

from pydantic import model_validator

from .models import Assessment, Exercise, Record, Strict


class StopRule(Strict):
    """Exactly one kind of condition. All of them are evaluated by the engine on every plan."""
    label: str
    signal: str | None = None   # this readiness signal is active now
    needs_human: bool = False   # a qualified person has been asked to look at the athlete
    band: str | None = None     # readiness is in this band now...
    days_in_row: int = 1        # ...and was at this time of day on each of the days before

    @model_validator(mode="after")
    def _one_kind(self) -> StopRule:
        if sum([self.signal is not None, self.needs_human, self.band is not None]) != 1:
            raise ValueError(f"stop rule {self.label!r} needs exactly one of signal, needs_human or band")
        if self.days_in_row < 1 or (self.days_in_row > 1 and self.band is None):
            raise ValueError(f"stop rule {self.label!r}: days_in_row counts readiness bands only")
        return self


class Session(Strict):
    """What the daily engine applies to the session slot of the open block."""
    block_id: str
    block_title: str
    option_id: str
    minutes: int
    rpe: int
    per_week: int
    min_hours_between: int
    exercises: list[Exercise]
    stopped: list[str]  # labels of the stop rules that hold now; any one pauses the session


def open_block(records: Iterable[Record], now: datetime) -> Record | None:
    """The newest block that was started and not yet closed with a decision. A block past its planned end
    stays open, with its limits, until it is reviewed.
    """
    started = [r for r in records if r.kind == "block" and r.at <= now and r.body.get("spec_id")]
    closed = {r.body["block_id"] for r in records if r.kind == "learning" and r.at <= now}
    still_open = [r for r in started if r.body["block_id"] not in closed]
    return max(still_open, key=lambda r: r.at) if still_open else None


def stops(rules: Iterable[StopRule], assessment: Assessment, band_before: Callable[[int], str]) -> list[str]:
    """Which stop rules hold. `band_before(n)` is the readiness band n days earlier at the same time of day."""
    held = []
    active = {s.id for s in assessment.signals}
    for rule in rules:
        if rule.signal is not None:
            hit = rule.signal in active
        elif rule.needs_human:
            hit = assessment.needs_human
        else:
            hit = assessment.band == rule.band and all(band_before(n) == rule.band for n in range(1, rule.days_in_row))
        if hit:
            held.append(rule.label)
    return held


def weeks_between(start: datetime, end: datetime) -> float:
    return (end - start) / timedelta(days=7)
